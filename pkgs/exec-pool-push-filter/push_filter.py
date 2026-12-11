#!/usr/bin/env python3
"""A pool slot's git pushes, held to its own task's refs (docs/records/execution-pool-credentials.md, slice 3).

The slot's Caddy site sends every git-receive-pack request here with X-Pool-Slot set to the slot's name, overriding any
the guest sent. A push to `/<owner>/<repo>` (or `<repo>.git`) not on that slot's own `repos` is refused unread: the
push site behind the filter holds every slot's list. The filter reads the ref updates at the head of the body
(pkt-lines, up to the first flush) and passes the request on unchanged, to the host's push site (UPSTREAM, a Caddy
socket that signs it), only when every update is to `refs/heads/pool/<id>` or `refs/pool-wip/<id>`, `<id>` being the
task id in that slot's manifest (SLOTS maps each slot to its file, the runner's). Anything else, or anything it cannot
read, is a 403 before a byte reaches GitHub.

A slot's `POST /repos/<owner>/<repo>/pulls` comes here too: the pull request it opens is passed on only when its JSON
body's `head` is `pool/<id>` (or `<owner>:pool/<id>`) in that same repository; which repositories a slot opens one on is
its site's own list, not the filter's. Passed means passed the filter: GitHub may still refuse it.

A slot's `POST /graphql` comes here as well, GraphQL naming no repository in its path: it is passed on only when its
body is one `markPullRequestReadyForReview` mutation of one `pullRequestId`, nothing else (no other field, alias,
fragment, directive or operation), and that pull request, read upstream with a query of the filter's own, is
`pool/<id>` of a repository in the slot's `repos`, from that repository. A refusal after that read tells the slot a
fixed text, never what the owner's token read, and each slot reads at most MAX_LOOKUPS pull requests in LOOKUP_WINDOW;
a failed read is a "try again later". A slot's `PATCH /repos/<owner>/<repo>/pulls/<n>` comes here too, that pull
request read the same way, within the same limit: passed on only when it is `pool/<id>` of that same listed repository.

A slot's `POST /repos/<owner>/<repo>/issues`, `PATCH .../issues/<n>` and `POST .../issues/<n>/labels`, `comments` and
`assignees` come here too: passed on only when no label the body names is one that authorizes the coordinator
(AUTHORIZING: an owner-approved task or deploy, nixos-config#1224), its labels read only as GitHub's documented shapes
and printable ASCII names, anything else refused. Every agent writes to GitHub as the owner's one account, so a label
is all that tells the owner's decision apart. A comment, an assignment, a label addition and any issue edit, whatever it
sets (GitHub's issues API edits, labels, closes and reopens a pull request by its number too), read the number the same
way, within the same limit, and are passed on when it is an issue, or a pull request the edit above would pass; only an
opening is not read.

GitHub's own answer is passed back as it comes, so the client sees whether the push landed. A broken upstream is a 502
and nothing is tried again: the push may or may not have landed, and only the client (the park checks with ls-remote)
decides what to do.

With TEXTFILE, each slot's receive-pack requests passed and refused (a large push is two: git's empty probe first) are
counted there for node-exporter, as exec_pool_push_filter_pushes_total{slot,result}, its pull request creations, edits
and ready marks as exec_pool_push_filter_pulls_total{slot,result}, and its issue writes as
exec_pool_push_filter_issues_total{slot,result}; a request naming no known slot counts as slot "unknown".

SLOTS is a JSON object: each slot's {"manifest": the runner's file, "repos": ["owner/repo", ...]}.

Usage: exec-pool-push-filter LISTEN UPSTREAM SLOTS [TEXTFILE]
       exec-pool-push-filter --list   (the metric names it writes)"""

import http.client
import http.server
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple
import io

REPO_PATH = re.compile(r"/((?!\.)[A-Za-z0-9_.-]+)/((?!\.)[A-Za-z0-9_.-]+?)(?:\.git)?/git-receive-pack")
PULLS_PATH = re.compile(r"/repos/((?!\.)[A-Za-z0-9_.-]+)/((?!\.)[A-Za-z0-9_.-]+)/pulls/?", re.IGNORECASE)
PULL_PATH = re.compile(r"/repos/((?!\.)[A-Za-z0-9_.-]+)/((?!\.)[A-Za-z0-9_.-]+)/pulls/([1-9][0-9]{0,8})/?",
                       re.IGNORECASE)
ISSUES_PATH = re.compile(r"/repos/(?P<owner>(?!\.)[A-Za-z0-9_.-]+)/(?P<repo>(?!\.)[A-Za-z0-9_.-]+)"
                         r"/issues(/(?P<number>[0-9]+)(/(?P<sub>labels|comments|assignees))?)?/?", re.IGNORECASE)
AUTHORIZING = frozenset({"approved", "needs-live"})
# agent::branch in pkgs/exec-pool/src/agent.rs
TASK_ID = re.compile(r"(?!-)[A-Za-z0-9_-]{1,100}")
OID = "(?:[0-9a-f]{40}|[0-9a-f]{64})"
UPDATE = re.compile(rf"{OID} {OID} (refs/[^\x00 ]+)")
SHALLOW = re.compile(rf"shallow {OID}")
# the commands of one push, never its pack: a push of more refs than this is no task's
MAX_COMMANDS = 64
# a pull request's title and description, never more
MAX_PULL_BODY = 1 << 20
GRAPHQL_PATH = "/graphql"
# one ready mark is a few hundred bytes
MAX_GRAPHQL_BODY = 1 << 14
# a GraphQL global id, PR_kwDO... or the older base64 form
NODE_ID = re.compile(r"[A-Za-z0-9_=+/-]{1,200}")
# the read the filter composes itself: a request's own query is never sent to find a head
RESOLVE = ("query($id: ID!) { node(id: $id) { ... on PullRequest { headRefName "
           "headRepository { nameWithOwner } repository { nameWithOwner } } } }")
EDIT_READ = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { "
             "pullRequest(number: $number) { headRefName headRepository { nameWithOwner } "
             "repository { nameWithOwner } } } }")
STATE_READ = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { "
              "issueOrPullRequest(number: $number) { __typename ... on PullRequest { headRefName "
              "headRepository { nameWithOwner } repository { nameWithOwner } } } } }")
# the GraphQL tokens a ready mark needs: a name, a plain string, `$ ! : ( ) { }`; anything else (`...`, `@`, `=`,
# `[`, a number, a block string, a comment, a BOM: where another parser could end it apart) is no ready mark
TOKEN = re.compile(r'[ \t\n\r,]+|(?P<name>[_A-Za-z][_0-9A-Za-z]*)'
                   r'|(?P<str>"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4}))*")(?!")|(?P<punct>[$!:(){}])')
# what a ready mark may read back of its own result, nothing a query could use
PAYLOAD = {"__typename", "clientMutationId"}
PULL_FIELDS = {"__typename", "id", "number", "isDraft", "url"}
CHUNK = 65536
PASSED = ("Content-Type", "Accept", "Accept-Encoding", "Accept-Language", "Git-Protocol", "User-Agent", "Host",
          "X-GitHub-Api-Version")
RETURNED = ("Content-Type", "Content-Encoding", "Cache-Control", "Expires", "Pragma", "Location")
METRICS = {"push": ("exec_pool_push_filter_pushes_total",
                    "git-receive-pack requests from a pool slot the ref filter passed or refused."),
           "pull": ("exec_pool_push_filter_pulls_total",
                    "Pull request creations, edits and ready marks from a pool slot the filter passed or refused."),
           "issue": ("exec_pool_push_filter_issues_total",
                     "Issue creations, edits, labels, comments and assignments from a pool slot the filter passed or "
                     "refused.")}
RESULTS = ("passed", "refused")
MAX_RESOLVE = 1 << 16
# reads upstream with the owner's token, per slot: a few ready marks, never a scan of the owner's pull requests
MAX_LOOKUPS, LOOKUP_WINDOW = 20, 600.0
# what the filter's refusals say
REFUSED_PULL = "pull request refused by the pool's filter: "
REFUSED_ISSUE = "issue refused by the pool's filter: "


class Slot(NamedTuple):
    manifest: str
    repos: frozenset[str]


class Counts:
    """Pushes and pull requests by slot and result, rewritten whole to the textfile on every change."""

    def __init__(self, path: str | None, slots: list[str]) -> None:
        self.path = path
        self.lock = threading.Lock()
        # every series from the start, so the first refusal is an increase from 0
        self.n = {(k, s, r): 0 for k in METRICS for s in [*slots, "unknown"] for r in RESULTS}
        self.write()

    def bump(self, kind: str, slot: str, result: str) -> None:
        with self.lock:
            key = (kind, slot if (kind, slot, result) in self.n else "unknown", result)
            self.n[key] += 1
            self.write()

    def write(self) -> None:
        if self.path is None:
            return
        lines = []
        for kind, (metric, text) in METRICS.items():
            lines += [f"# HELP {metric} {text}", f"# TYPE {metric} counter"]
            lines += [f'{metric}{{slot="{s}",result="{r}"}} {v}'
                      for (k, s, r), v in sorted(self.n.items()) if k == kind]
        tmp = f"{self.path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            # node-exporter is another user, and the socket's umask would keep it out
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.path)
        except OSError as e:
            # a lost count must not refuse a push: the metric goes stale and says so
            print(f"textfile not written: {e}", file=sys.stderr, flush=True)


class Refused(Exception):
    @property
    def public(self) -> str:
        return str(self)


class Hidden(Refused):
    """A refusal that names what the owner's token read upstream: the journal gets it, the slot a fixed text."""

    @property
    def public(self) -> str:
        return "not a pull request of this slot's task"


class Body:
    """The request body as sent, decoded from Content-Length or chunked transfer coding."""

    def __init__(self, rfile: io.BufferedIOBase, length: int | None) -> None:
        self.rfile = rfile
        self.left = length
        self.chunked = length is None
        self.done = length == 0

    def read(self, n: int) -> bytes:
        """At most n bytes, fewer only at the end."""
        out = b""
        while len(out) < n and not self.done:
            if self.chunked and not self.left:
                size = self.rfile.readline(1024).split(b";", 1)[0].strip()
                if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size):
                    raise Refused("a malformed chunk")
                self.left = int(size, 16)
                if self.left == 0:
                    while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                        pass
                    self.done = True
                    break
            want = min(n - len(out), self.left or 0)
            got = self.rfile.read(want)
            if not got:
                raise Refused("the body ended early")
            out += got
            self.left = (self.left or 0) - len(got)
            if self.left == 0:
                if self.chunked:
                    self.rfile.readline(1024)
                else:
                    self.done = True
        return out

    def exact(self, n: int) -> bytes:
        got = self.read(n)
        if len(got) != n:
            raise Refused("the body ended inside a pkt-line")
        return got


def updates(body: Body) -> tuple[list[str], bytes]:
    """The refs the push updates, and the bytes read to find them."""
    head = b""
    refs: list[str] = []
    first = True
    while True:
        size = body.exact(4)
        head += size
        if not re.fullmatch(rb"[0-9a-f]{4}", size):
            raise Refused(f"no pkt-line length: {size!r}")
        n = int(size, 16)
        if n == 0:
            return refs, head
        if n < 5:
            raise Refused(f"pkt-line length {n} in the commands")
        line = body.exact(n - 4)
        head += line
        cmd = line.rstrip(b"\n").decode("utf-8", "replace")
        if SHALLOW.fullmatch(cmd):
            continue
        # the capabilities ride on the first update, after a shallow clone's shallow lines
        if first:
            cmd = cmd.split("\x00", 1)[0]
        first = False
        m = UPDATE.fullmatch(cmd)
        if m is None:
            raise Refused(f"not a ref update: {cmd[:80]!r}")
        refs.append(m.group(1))
        if len(refs) > MAX_COMMANDS:
            raise Refused("too many ref updates")


def task_id(manifest: str) -> str:
    try:
        with open(manifest, encoding="utf-8") as f:
            task_id = json.load(f)["task"]["id"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"no task in {manifest}: {e}") from e
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise Refused(f"task id {task_id!r}")
    return task_id


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # GitHub and this filter could each read a different one of two `head`s
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise Refused("a key given twice")
    return dict(pairs)


def parse(body: bytes) -> Any:
    try:
        return json.loads(body, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as e:
        raise Refused(f"not a JSON body: {e}") from e


def check_pull(body: bytes, owner: str, repo: str, task: str) -> None:
    """Refused unless the pull request's head is the task's branch in the repository it is opened on."""
    pr = parse(body)
    if not isinstance(pr, dict):
        raise Refused("not a JSON object")
    if "issue" in pr:
        raise Refused("an issue turned into a pull request: it may be anyone's")
    head, branch = pr.get("head"), f"pool/{task}"
    # `<owner>:<branch>` names a fork's branch: only the repository's own owner is the same repository
    who, colon, ref = head.rpartition(":") if isinstance(head, str) else ("", "", "")
    if ref != branch or colon and who.lower() != owner.lower():
        raise Refused(f"head {head!r}: a slot opens a pull request only from {branch}")
    head_repo = pr.get("head_repo")
    if head_repo is not None and (not isinstance(head_repo, str) or head_repo.lower() not in (
            repo.lower(), f"{owner}/{repo}".lower())):
        raise Refused(f"head_repo {head_repo!r}: a slot opens a pull request only from {owner}/{repo}")


def label_names(labels: object) -> list[str]:
    """The names a labels value gives, as GitHub reads it: names, or objects of one name; anything else refused."""
    if isinstance(labels, str):
        labels = [labels]
    if not isinstance(labels, list):
        raise Refused("labels that are no list")
    names = []
    for label in labels:
        if isinstance(label, dict) and set(label) == {"name"}:
            label = label["name"]
        if not isinstance(label, str):
            raise Refused("a label that is no name")
        if not (label.isascii() and label.isprintable()):
            raise Refused(f"label {label!r}: a slot names only printable ASCII labels, which no other reading matches")
        names.append(label)
    return names


def check_issue(body: bytes, method: str, path: re.Match[str]) -> bool:
    """Refused unless it is an issue's creation, edit or label addition naming no authorizing label, or a comment or
    assignment; whether the issue is read first: every write to an existing number, a comment, an assignment, a label
    addition or any edit, whatever it sets, the issues API writing to a pull request by its number too."""
    sub = None if path["number"] is None else (path["sub"] or "").lower()
    if (method, sub) not in (("POST", None), ("PATCH", ""), ("POST", "labels"), ("POST", "comments"),
                             ("POST", "assignees")):
        raise Refused(f"{method} of {path.group()}: a slot opens, edits, labels, comments on or assigns an issue, "
                      "nothing else")
    req = parse(body)
    if sub == "labels":
        labels = req.get("labels") if isinstance(req, dict) and set(req) == {"labels"} else req
    elif not isinstance(req, dict) or sub == "comments" and not isinstance(req.get("body"), str):
        raise Refused("not a JSON object with a string body" if sub == "comments" else "not a JSON object")
    else:
        labels = req.get("labels", [])
    names = label_names(labels)
    held = sorted({n for n in names if n.strip().casefold() in AUTHORIZING})
    if held:
        raise Refused(f"label {', '.join(held)}: only the owner applies {' and '.join(sorted(AUTHORIZING))}")
    return sub is not None


def tokens(query: str) -> list[tuple[str, str]]:
    """The query's tokens as (kind, text), its ignored ones dropped; refused at the first it cannot read."""
    out, at = [], 0
    while at < len(query):
        m = TOKEN.match(query, at)
        if m is None:
            raise Refused(f"no GraphQL token a ready mark uses at {query[at:at + 20]!r}")
        if m.lastgroup is not None:
            out.append((m.lastgroup, m.group()))
        at = m.end()
    return out


def ready_mark(body: bytes) -> str:
    """The pull request id of a body that is one markPullRequestReadyForReview mutation and nothing else."""
    req = parse(body)
    # a list is a batch of operations
    if not isinstance(req, dict) or not isinstance(req.get("query"), str) or set(req) - {"query", "variables",
                                                                                       "operationName"}:
        raise Refused("not one GraphQL request of query, variables and operationName")
    toks = tokens(req["query"])
    toks.append(("end", ""))
    at = 0

    def take(kind: str, text: str | None = None) -> str:
        nonlocal at
        k, t = toks[at]
        if k != kind or text is not None and t != text:
            raise Refused(f"{t or 'the end'!r} where a ready mark has {text or kind}")
        at += 1
        return t

    def peek(text: str) -> bool:
        return toks[at][1] == text and toks[at][0] != "str"

    take("name", "mutation")
    name = take("name") if toks[at][0] == "name" else None
    var = vtype = None
    if peek("("):
        take("punct", "(")
        take("punct", "$")
        var = take("name")
        take("punct", ":")
        vtype = take("name")
        if vtype not in ("ID", "MarkPullRequestReadyForReviewInput"):
            raise Refused(f"a variable of type {vtype}")
        if peek("!"):
            take("punct", "!")
        take("punct", ")")
    take("punct", "{")
    take("name", "markPullRequestReadyForReview")
    take("punct", "(")
    take("name", "input")
    take("punct", ":")
    used = pr = utype = None
    if peek("$"):
        take("punct", "$")
        used, utype = take("name"), "MarkPullRequestReadyForReviewInput"
    else:
        take("punct", "{")
        take("name", "pullRequestId")
        take("punct", ":")
        if peek("$"):
            take("punct", "$")
            used, utype = take("name"), "ID"
        else:
            # the token holds no control character: this is JSON's own string
            pr = json.loads(take("str"))
        take("punct", "}")
    take("punct", ")")
    # its result: a few fields of the payload and the pull request, never an alias, argument or fragment
    take("punct", "{")
    while not peek("}"):
        field = take("name")
        if field == "pullRequest" and peek("{"):
            take("punct", "{")
            while not peek("}"):
                if take("name") not in PULL_FIELDS or peek(":") or peek("("):
                    raise Refused(f"a ready mark reads back only {', '.join(sorted(PULL_FIELDS))} of its pull request")
            take("punct", "}")
        elif field not in PAYLOAD or peek(":") or peek("("):
            raise Refused(f"a ready mark reads back only its pullRequest, {', '.join(sorted(PAYLOAD))}")
    take("punct", "}")
    take("punct", "}")
    take("end")
    if req.get("operationName") not in (None, name):
        raise Refused(f"operationName {req.get('operationName')!r} names no operation of the body")
    variables = req.get("variables")
    if used != var or used is not None and utype != vtype:
        raise Refused("a variable declared and used apart")
    if var is None:
        if variables not in (None, {}):
            raise Refused("variables no operation declares")
    else:
        if not isinstance(variables, dict) or set(variables) != {var}:
            raise Refused(f"variables other than ${var}")
        pr = variables[var]
        if vtype != "ID":
            if not isinstance(pr, dict) or set(pr) != {"pullRequestId"}:
                raise Refused("an input other than one pullRequestId")
            pr = pr["pullRequestId"]
    if not isinstance(pr, str) or not NODE_ID.fullmatch(pr):
        raise Refused(f"pull request id {pr!r}")
    return pr


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost", timeout=600)
        self.path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.path)
        self.sock = s


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    upstream = ""
    slots: dict[str, Slot] = {}
    lookups: dict[str, list[float]] = {}
    lookups_lock = threading.Lock()
    counts = Counts(None, [])

    def address_string(self) -> str:
        return "caddy"

    def log_message(self, format: str, *args: object) -> None:
        pass

    def note(self, what: str) -> None:
        print(f"{what} slot={self.headers.get('X-Pool-Slot')!r} path={self.path!r}", file=sys.stderr, flush=True)

    def kind(self) -> str:
        path = self.path.split("?", 1)[0]
        if ISSUES_PATH.fullmatch(path):
            return "issue"
        return "pull" if (PULLS_PATH.fullmatch(path) or re.fullmatch(r"/repos/[^/]+/[^/]+/pulls/[0-9]+/?", path, re.I)
                          or path.lower() == GRAPHQL_PATH) else "push"

    def refuse(self, why: str, public: str | None = None) -> None:
        self.note(f"refused ({why})")
        why = why if public is None else public
        kind = self.kind()
        self.counts.bump(kind, self.headers.get("X-Pool-Slot", ""), "refused")
        if kind != "push":
            # gh prints an API error's message
            msg = json.dumps({"message": (REFUSED_PULL if kind == "pull" else REFUSED_ISSUE) + why}).encode()
            ctype = "application/json"
        else:
            msg = f"push refused by the pool's ref filter: {why}\n".encode()
            ctype = "text/plain"
        self.answer(403, ctype, msg)

    def answer(self, status: int, ctype: str, msg: bytes) -> None:
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(msg)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(msg)

    def do_POST(self) -> None:
        try:
            self.filter()
        except Refused as e:
            self.refuse(str(e), e.public)

    do_PATCH = do_PUT = do_DELETE = do_POST

    def do_GET(self) -> None:
        self.refuse("only a git-receive-pack, pull request, issue or GraphQL write is filtered")

    def filter(self) -> None:
        slot = self.headers.get("X-Pool-Slot", "")
        if slot not in self.slots:
            raise Refused("no such slot")
        if (issues := ISSUES_PATH.fullmatch(self.path)) is not None:
            data = self.json_body(MAX_PULL_BODY)
            if check_issue(data, self.command, issues):
                if not re.fullmatch(r"[1-9][0-9]{0,8}", issues["number"]):
                    raise Refused(f"issue {issues['number']}: no number the filter reads")
                self.own_pull(STATE_READ, {"owner": issues["owner"], "name": issues["repo"],
                                           "number": int(issues["number"])},
                              lambda d: d["repository"]["issueOrPullRequest"],
                              self.slots[slot].repos & {f"{issues['owner']}/{issues['repo']}".lower()})
            self.passed("issue", "an issue write", data)
            return
        if (edit := PULL_PATH.fullmatch(self.path)) is not None and self.command == "PATCH":
            data = self.json_body(MAX_PULL_BODY)
            self.passed("pull", "the edit of " + self.own_pull(
                EDIT_READ, {"owner": edit[1], "name": edit[2], "number": int(edit[3])},
                lambda d: d["repository"]["pullRequest"],
                self.slots[slot].repos & {f"{edit[1]}/{edit[2]}".lower()}), data)
            return
        if self.command != "POST":
            raise Refused(f"{self.command} of {self.path}: only an issue is edited")
        if self.path == GRAPHQL_PATH:
            self.graphql(self.slots[slot], self.json_body(MAX_GRAPHQL_BODY))
            return
        pulls = PULLS_PATH.fullmatch(self.path)
        if pulls is None and ((push := REPO_PATH.fullmatch(self.path)) is None
                              or f"{push[1]}/{push[2]}".lower() not in self.slots[slot].repos):
            raise Refused("not a repository's git-receive-pack" if push is None
                          else f"{push[1]}/{push[2]}: a repository not on this slot's list")
        if pulls is not None:
            data = self.json_body(MAX_PULL_BODY)
            task = task_id(self.slots[slot].manifest)
            check_pull(data, pulls.group(1), pulls.group(2), task)
            self.passed("pull", f"a pull request from pool/{task}", data)
            return
        allowed = {f"refs/heads/pool/{(task := task_id(self.slots[slot].manifest))}", f"refs/pool-wip/{task}"}
        body = self.body()
        refs, head = updates(body)
        wrong = [r for r in refs if r not in allowed]
        if wrong:
            raise Refused(f"{', '.join(wrong)}: a slot pushes only {' and '.join(sorted(allowed))}")
        self.passed("push", f"{refs}", head, body)

    def passed(self, kind: str, what: str, head: bytes, body: Body | None = None) -> None:
        self.note(f"passed {what}")
        self.counts.bump(kind, self.headers.get("X-Pool-Slot", ""), "passed")
        self.forward(head, body)

    def json_body(self, limit: int) -> bytes:
        # what GitHub parses as a form could hold another head than the JSON this reads
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise Refused("not an application/json body")
        data = self.body().read(limit + 1)
        if len(data) > limit:
            raise Refused(f"a body over {limit} bytes")
        return data

    def graphql(self, slot: Slot, data: bytes) -> None:
        own = self.own_pull(RESOLVE, {"id": ready_mark(data)}, lambda d: d["node"], slot.repos)
        self.passed("pull", f"the ready mark of {own}", data)

    def own_pull(self, query: str, variables: dict[str, Any], pick: Callable[[Any], Any], repos: frozenset[str]) -> str:
        """The pull request pick finds in the answer to the filter's own query, read upstream: refused, naming nothing
        to the slot, unless it is the slot's task's branch of one of repos, from that repository, or, asked, an issue.
        No task, no read."""
        slot = self.headers.get("X-Pool-Slot", "")
        task, now = task_id(self.slots[slot].manifest), time.monotonic()
        with self.lookups_lock:
            recent = [t for t in self.lookups.get(slot, []) if now - t < LOOKUP_WINDOW]
            if not repos or len(recent) >= MAX_LOOKUPS:
                raise Refused(f"over {MAX_LOOKUPS} pull request reads in {LOOKUP_WINDOW:.0f} s: try again later"
                              if repos else "a repository not on this slot's list")
            self.lookups[slot] = [*recent, now]
        conn = UnixConnection(self.upstream)
        try:
            conn.request("POST", GRAPHQL_PATH, body=json.dumps({"query": query, "variables": variables}).encode(),
                         headers={"Content-Type": "application/json", "Accept": "application/json",
                                  "User-Agent": "exec-pool-push-filter"})
            resp = conn.getresponse()
            raw = resp.read(MAX_RESOLVE + 1)
        except (OSError, http.client.HTTPException) as e:
            raise Refused(f"the pull request could not be read upstream, try again later: {e}") from e
        finally:
            conn.close()
        if resp.status != 200 or len(raw) > MAX_RESOLVE or resp.getheader("Content-Encoding", "identity") != "identity":
            # a status names nothing the token read: GitHub's failure, or the push site's (a 502)
            raise Refused(f"the pull request could not be read upstream ({resp.status}), try again later")
        try:
            pr: dict[str, Any] = pick(answer["data"] if "errors" not in (answer := json.loads(raw)) else None)
            if isinstance(pr, dict) and pr.get("__typename") == "Issue":
                return "an issue"
            if not (isinstance(pr["headRefName"], str) and isinstance(pr["repository"]["nameWithOwner"], str)
                    and isinstance(pr.get("headRepository") or {}, dict)
                    and pr.get("__typename", "PullRequest") == "PullRequest"):
                raise TypeError("not a pull request's fields")
        except (ValueError, KeyError, TypeError) as e:
            raise Hidden(f"{variables} is no pull request upstream: {e!r}") from e
        repo, head, from_repo = (pr["repository"]["nameWithOwner"], pr["headRefName"],
                                 (pr.get("headRepository") or {}).get("nameWithOwner"))
        if repo.lower() not in repos:
            raise Hidden(f"{repo}'s pull request: not one of {sorted(repos)}")
        if not isinstance(from_repo, str) or from_repo.lower() != repo.lower():
            raise Hidden(f"a pull request from {from_repo!r}, not from {repo}")
        if head != f"pool/{task}":
            raise Hidden(f"head {head!r}: a slot marks ready or edits only its own task's pull request")
        return f"{repo}'s {head}"

    def body(self) -> Body:
        if self.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
            raise Refused("a compressed body")
        te = self.headers.get("Transfer-Encoding", "").strip().lower()
        cl = self.headers.get("Content-Length")
        if te not in ("", "chunked") or (te == "chunked" and cl is not None):
            raise Refused("an unknown framing")
        if te == "" and (cl is None or not cl.isdigit()):
            raise Refused("no length")
        return Body(self.rfile, None if te == "chunked" else int(cl or "0"))

    def forward(self, head: bytes, body: Body | None) -> None:
        """head, then the rest of body chunked; with no body, head alone with its length."""
        def rest() -> Iterator[bytes]:
            yield head
            while body is not None and (chunk := body.read(CHUNK)):
                yield chunk

        headers = {h: v for h in PASSED if (v := self.headers.get(h)) is not None}
        conn = UnixConnection(self.upstream)
        try:
            if body is None:
                conn.request(self.command, self.path, body=head, headers=headers)
            else:
                conn.request("POST", self.path, body=rest(), headers=headers, encode_chunked=True)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException, Refused) as e:
            self.note(f"upstream failed ({e})")
            self.close_connection = True
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            conn.close()
            return
        self.send_response(resp.status, resp.reason)
        for h in RETURNED:
            if (v := resp.getheader(h)) is not None:
                self.send_header(h, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            while chunk := resp.read(CHUNK):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException) as e:
            # the status is sent: a cut body is what the client sees, and it decides
            self.note(f"upstream cut ({e})")
            self.close_connection = True
        finally:
            conn.close()


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        print(f"request failed: {sys.exc_info()[1]!r}", file=sys.stderr, flush=True)


def main(argv: list[str]) -> int:
    if argv[1:] == ["--list"]:
        print("\n".join(m for m, _ in METRICS.values()))
        return 0
    if len(argv) not in (4, 5):
        print(__doc__, file=sys.stderr)
        return 2
    listen, Handler.upstream = argv[1], argv[2]
    with open(argv[3], encoding="utf-8") as f:
        Handler.slots = {n: Slot(v["manifest"], frozenset(r.lower() for r in v["repos"]))
                         for n, v in json.load(f).items()}
    Handler.counts = Counts(argv[4] if len(argv) == 5 else None, list(Handler.slots))
    if os.path.exists(listen):
        os.unlink(listen)
    # Caddy runs as this user: no other reaches the socket
    os.umask(0o077)
    with Server(listen, Handler) as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
