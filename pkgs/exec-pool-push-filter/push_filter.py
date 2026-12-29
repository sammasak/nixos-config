#!/usr/bin/env python3
"""A slot's GitHub writes, held to its branch namespaces (docs/records/execution-pool-credentials.md).

The filter listens on one socket per slot, LISTEN/<slot id>.sock, and a slot's Caddy site sends its git-receive-pack,
pull request and issue writes to that socket alone: the socket is the slot, no header names it.
A push into a repository not on that slot's `repos` is refused unread; otherwise every ref update must create or move
a branch under `refs/heads/<one of the slot's branches>/` that git's ref-name rules accept, never delete one. A pull
request is opened only from such a branch of the same repository. No issue or pull request write may name an
AUTHORIZING label (nixos-config#1224), nor an agent:* or stage:* label (docs/adr/0104-staged-review.md): every
agent writes as the owner's one account, so the label is all that tells the owner's or the host picker's decision
apart. For the same reason the filter signs what a
slot writes as text: a new issue's and a comment's body gets the last line `-- <slot id>`, the full slot id
`<host>-<instance>` (acer-swift-dev1, or acer-swift-host for the host's own site), and a body holding a line break
other than "\n", a line shaped like that signature (an instance in any script; `host` in any case or as four letters
not all ASCII, when it ends the one word that follows the dashes and a space, or follows this host's name or a name
not all ASCII; combining marks, format characters and leading `*`, `_` and backticks ignored), or a line starting
with a marker only the host writes (Slot:, Freed:, Stuck:, Held:, Unparsed:, Live:,
Timeout:: the picker reads these from any author) is refused; such refusals are also counted apart, as markers.
A push is read only as git sends it, `Content-Type: application/x-git-receive-pack-request`: a web page cannot set
that type without a preflight, which nothing here answers.
A pull request edit sets only its title and body. A slot never edits an issue: only the host's picker swaps agent:*
labels or closes one. Every JSON body passed is forwarded as the filter re-serializes it. GraphQL, which Caddy
refuses first, and anything else or unreadable, is a 403 before a byte reaches GitHub; a broken upstream is a 502,
never retried.

With TEXTFILE, passed and refused requests are counted per slot for node-exporter.

SLOTS is a JSON object of slot id: {"repos": ["owner/repo", ...], "branches": ["pool", ...]}.

Usage: exec-pool-push-filter LISTEN UPSTREAM SLOTS [TEXTFILE]
       exec-pool-push-filter --list   (the metric names it writes)"""

import http.client
import io
import http.server
import json
import os
import re
import socket
import socketserver
import sys
import threading
import unicodedata
from collections.abc import Iterator
from typing import Any

OWNER_REPO = r"(?P<owner>(?!\.)[A-Za-z0-9_.-]+)/(?P<repo>(?!\.)[A-Za-z0-9_.-]+?)"
PUSH = re.compile(rf"/{OWNER_REPO}(?:\.git)?/git-receive-pack")
PULLS = re.compile(rf"/repos/{OWNER_REPO}/pulls(?P<number>/[1-9][0-9]{{0,8}})?/?", re.I)
ISSUES = re.compile(rf"/repos/{OWNER_REPO}/issues"
                    r"(?P<number>/[1-9][0-9]{0,8}(?P<sub>/labels|/comments|/assignees)?)?/?", re.I)
ISSUE_WRITES = {("POST", ""), ("POST", "/labels"), ("POST", "/comments"), ("POST", "/assignees")}
AUTHORIZING = frozenset({"approved", "needs-live"})
HOST_MARKER = re.compile(r"\s*(?:Slot|Freed|Stuck|Held|Unparsed|Live|Timeout):[ \t]")
SIGNATURE = re.compile(r"[*_`]*(?:[-\u2010-\u2015\u2212\ufe58\ufe63\uff0d]{2,}|[\u2012-\u2015\u2212\ufe58])"
                       r"(?P<name>[\w.-]*)-(?:[^\W\d_]+[0-9]+|(?P<host>(?i:host)|(?![a-zA-Z]{4})[^\W\d_]{4}))[\W_]*")
RECEIVE_PACK = "application/x-git-receive-pack-request"
OID = "(?:[0-9a-f]{40}|[0-9a-f]{64})"
UPDATE = re.compile(rf"(?:shallow {OID}|{OID} (?P<new>{OID}) (?P<ref>refs/heads/(?P<top>[a-z0-9-]+)/[A-Za-z0-9_./-]+))")
MAX_COMMANDS, MAX_JSON, CHUNK = 64, 1 << 20, 65536
PASSED = ("Content-Type", "Accept", "Accept-Encoding", "Git-Protocol", "User-Agent", "Host", "X-GitHub-Api-Version")
RETURNED = ("Content-Type", "Content-Encoding", "Cache-Control", "Location")
METRICS = {"push": "exec_pool_push_filter_pushes_total", "pull": "exec_pool_push_filter_pulls_total",
           "issue": "exec_pool_push_filter_issues_total", "marker": "exec_pool_push_filter_markers_total"}


class Refused(Exception):
    pass


class Marker(Refused):
    pass


class Counts:
    def __init__(self, path: str | None, slots: list[str]) -> None:
        self.path, self.lock = path, threading.Lock()
        self.n = {(k, s, r): 0 for k in METRICS for s in slots for r in ("passed", "refused")}
        self.write()

    def bump(self, kind: str, slot: str, result: str) -> None:
        with self.lock:
            self.n[(kind, slot, result)] += 1
            self.write()

    def write(self) -> None:
        if self.path is not None:
            lines = [line for k, m in METRICS.items() for line in [f"# TYPE {m} counter"] + [
                f'{m}{{slot="{s}",result="{r}"}} {v}' for (kk, s, r), v in sorted(self.n.items()) if kk == k]]
            try:
                with open(f"{self.path}.tmp", "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                # node-exporter is another user, and the socket's umask would keep it out
                os.chmod(f"{self.path}.tmp", 0o644)
                os.replace(f"{self.path}.tmp", self.path)
            except OSError as e:
                print(f"textfile not written: {e}", file=sys.stderr, flush=True)


class Body:
    """The request body as sent, decoded from Content-Length or chunked transfer coding."""

    def __init__(self, rfile: io.BufferedIOBase, length: int | None) -> None:
        self.rfile, self.left, self.chunked, self.done = rfile, length, length is None, length == 0

    def read(self, n: int) -> bytes:
        out = b""
        while len(out) < n and not self.done:
            if self.chunked and not self.left:
                size = self.rfile.readline(1024).split(b";", 1)[0].strip()
                if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size):
                    raise Refused("a malformed chunk")
                if (left := int(size, 16)) == 0:
                    while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                        pass
                    self.done = True
                    break
                self.left = left
            got = self.rfile.read(min(n - len(out), self.left or 0))
            if not got:
                raise Refused("the body ended early")
            out, self.left = out + got, (self.left or 0) - len(got)
            if self.left == 0:
                self.done = not self.chunked or self.done
                if self.chunked:
                    self.rfile.readline(1024)
        return out


def pkt_refs(body: Body, branches: frozenset[str]) -> tuple[bytes, list[str]]:
    """The command pkt-lines up to the first flush, refused unless each creates or moves a branch under branches."""
    head, refs = b"", list[str]()
    while (size := exact(body, 4)) != b"0000":
        if not re.fullmatch(rb"[0-9a-f]{4}", size) or int(size, 16) < 5 or len(refs) >= MAX_COMMANDS:
            raise Refused(f"no ref update pkt-line: {size!r}")
        line = exact(body, int(size, 16) - 4)
        head += size + line
        # the capabilities ride on the first update, after a shallow clone's shallow lines
        m = UPDATE.fullmatch(line.split(b"\x00", 1)[0].rstrip(b"\n").decode("utf-8", "replace"))
        if m is None or m["new"] and set(m["new"]) == {"0"} or m["ref"] and (m["top"] not in branches or any(
                c[:1] in ("", ".") or c.endswith((".", ".lock")) or ".." in c for c in m["ref"].split("/"))):
            raise Refused(f"{line[:100]!r}: this slot creates or moves only "
                          f"{', '.join(f'refs/heads/{b}/' for b in sorted(branches))} branches")
        refs += [m["ref"]] if m["ref"] else []
    return head + size, refs


def exact(body: Body, n: int) -> bytes:
    if len(got := body.read(n)) != n:
        raise Refused("the body ended inside a pkt-line")
    return got


def parse(body: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        if len({k for k, _ in pairs}) != len(pairs):
            raise Refused("a key given twice")
        return dict(pairs)
    try:
        return json.loads(body, object_pairs_hook=unique)
    except (ValueError, RecursionError) as e:
        raise Refused(f"not a JSON body: {e}") from e


def label_names(labels: Any) -> set[str]:
    labels = [labels] if isinstance(labels, str) else labels
    if not isinstance(labels, list):
        raise Refused("labels that are no list")
    names = [lb["name"] if isinstance(lb, dict) and set(lb) == {"name"} else lb for lb in labels]
    if not all(isinstance(n, str) and n.isascii() and n.isprintable() for n in names):
        raise Refused("a label that is no printable ASCII name")
    return {n.strip().casefold() for n in names}


def forges(line: str, slot: str) -> bool:
    shown = "".join(c for c in line if (c.isprintable() or c.isspace()) and unicodedata.category(c)[0] != "M"
                    and unicodedata.category(c) != "Cf")
    return (m := SIGNATURE.fullmatch("".join(shown.split()))) is not None and (
        m["host"] is None or not m["name"].isascii() or "".join(shown.split(None, 1)[1:]).startswith(m["name"] + "-")
        or re.sub(r"[\W_]", "", m["name"]).casefold() == re.sub(r"[\W_]", "", slot.rpartition("-")[0]).casefold())


def check_json(kind: str, method: str, m: re.Match[str], req: Any, slot: str, branches: frozenset[str]) -> Any:
    if kind == "pull":
        if (method, m["number"] is None) not in (("POST", True), ("PATCH", False)) or not isinstance(req, dict) or (
                m["number"] and not (req and set(req) <= {"title", "body"}
                                     and all(isinstance(v, str) for v in req.values()))):
            raise Refused(f"{method} of {m.group()}: a slot opens a pull request, or edits only its title and body, "
                          "by a JSON object")
        head = req.get("head")
        # `<owner>:<branch>` names a fork's branch: only the repository's own owner is the same repository
        who, colon, ref = head.rpartition(":") if isinstance(head, str) else ("", "", "")
        repo = req.get("head_repo")
        if m["number"] is None and (
                "/" not in ref or ref.split("/")[0] not in branches or colon and who.lower() != m["owner"].lower()
                or "issue" in req or repo is not None and str(repo).lower() not in (
                    m["repo"].lower(), f"{m['owner']}/{m['repo']}".lower())):
            raise Refused(f"head {head!r}: this slot opens a pull request only from a branch of {m.group('repo')} "
                          f"under {', '.join(sorted(branches))}")
        labels = req.get("labels", [])
    else:
        sub = "" if m["number"] is None else (m["sub"] or "n").lower()
        if (method, sub) not in ISSUE_WRITES:
            raise Refused(f"{method} of {m.group()}: a slot opens, labels, comments on or assigns an issue")
        if sub == "/labels":
            labels = req["labels"] if isinstance(req, dict) and set(req) == {"labels"} else req
        elif not isinstance(req, dict) or sub in ("", "/comments") and not isinstance(
                req.setdefault("body", None) if sub == "" else req.get("body"), str | None if sub == "" else str):
            raise Refused("not a JSON object with a string body" if sub in ("", "/comments") else "not a JSON object")
        elif sub in ("", "/comments") and (
                "".join((text := req["body"] or "").splitlines()) != text.replace("\n", "") or any(
                HOST_MARKER.match(line) or forges(line, slot) for line in text.split("\n"))):
            raise Marker("a line break other than \\n, a line starting with a marker only the host writes, or a line "
                         "shaped like the filter's signature `-- <slot>`")
        else:
            labels = req.get("labels", [])
    if held := sorted(n for n in label_names(labels) if n in AUTHORIZING or n.startswith(("agent:", "stage:"))):
        raise Refused(f"label {', '.join(held)}: only the owner or the host's picker applies these")
    return (req | {"body": f"{text.rstrip(chr(10))}\n\n-- {slot}".lstrip("\n")}
            if kind == "issue" and sub in ("", "/comments") else req)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version, upstream, counts = "HTTP/1.1", "", Counts(None, [])
    slots: dict[str, tuple[frozenset[str], frozenset[str]]] = {}

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        slot, path = os.path.basename(str(self.server.server_address)).removesuffix(".sock"), self.path
        kind = "issue" if re.match(r"/repos/[^/]+/[^/]+/issues", path, re.I) else "pull" if re.match(
            r"/repos/[^/]+/[^/]+/pulls|/graphql", path, re.I) else "push"
        try:
            m = PUSH.fullmatch(path) or ISSUES.fullmatch(path) or PULLS.fullmatch(path)
            if m is None:
                raise Refused(f"{self.command} of {path}: not filtered")
            if f"{m['owner']}/{m['repo']}".lower() not in self.slots[slot][0]:
                raise Refused(f"{m['owner']}/{m['repo']}: a repository not on this slot's list")
            body, what = self.body(), kind
            if kind == "push":
                if self.command != "POST" or self.headers.get("Content-Type", "").strip().lower() != RECEIVE_PACK:
                    raise Refused(f"{self.command} of a push, or a body that is not {RECEIVE_PACK}")
                head, refs = pkt_refs(body, self.slots[slot][1]) if not body.done else (b"", [])
                what = f"{refs}"
            else:
                if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                    raise Refused("not an application/json body")
                if len(head := body.read(MAX_JSON + 1)) > MAX_JSON:
                    raise Refused(f"a body over {MAX_JSON} bytes")
                head = json.dumps(check_json(kind, self.command, m, parse(head), slot, self.slots[slot][1])).encode()
        except Refused as e:
            print(f"refused ({e}) slot={slot!r} path={path!r}", file=sys.stderr, flush=True)
            self.counts.bump(kind, slot, "refused")
            if isinstance(e, Marker):
                self.counts.bump("marker", slot, "refused")
            if kind == "push":
                return self.answer(403, "text/plain", f"push refused by the pool's ref filter: {e}\n".encode())
            what = "issue" if kind == "issue" else "pull request"
            msg = {"message": f"{what} refused by the pool's filter: {e}"}
            return self.answer(403, "application/json", json.dumps(msg).encode())
        print(f"passed {what} slot={slot!r} path={path!r}", file=sys.stderr, flush=True)
        self.counts.bump(kind, slot, "passed")
        self.forward(head, body)

    do_PATCH = do_PUT = do_DELETE = do_GET = do_POST

    def answer(self, status: int, ctype: str, msg: bytes) -> None:
        self.close_connection = True
        self.send_response(status)
        for h, v in [("Content-Type", ctype), ("Content-Length", str(len(msg))), ("Connection", "close")]:
            self.send_header(h, v)
        self.end_headers()
        self.wfile.write(msg)

    def body(self) -> Body:
        te, cl = self.headers.get("Transfer-Encoding", "").strip().lower(), self.headers.get("Content-Length")
        if self.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
            raise Refused("a compressed body")
        if te not in ("", "chunked") or (te == "chunked") == (cl is not None) or cl is not None and not cl.isdigit():
            raise Refused("an unknown framing")
        return Body(self.rfile, None if te else int(cl or "0"))

    def forward(self, head: bytes, body: Body) -> None:
        """head, then the rest of body chunked."""
        def rest() -> Iterator[bytes]:
            yield head
            while chunk := body.read(CHUNK):
                yield chunk
        conn = http.client.HTTPConnection("localhost", timeout=600)
        try:
            conn.sock = socket.socket(socket.AF_UNIX)
            conn.sock.connect(self.upstream)
            conn.request(self.command, self.path, body=rest(), encode_chunked=True,
                         headers={h: v for h in PASSED if (v := self.headers.get(h)) is not None})
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException, Refused) as e:
            print(f"upstream failed ({e})", file=sys.stderr, flush=True)
            conn.close()
            return self.answer(502, "text/plain", b"")
        try:
            self.send_response(resp.status, resp.reason)
            for h in RETURNED:
                if (v := resp.getheader(h)) is not None:
                    self.send_header(h, v)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while chunk := resp.read(CHUNK):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            self.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException) as e:
            # the status is sent: a cut body is what the client sees, and it decides
            print(f"upstream cut ({e})", file=sys.stderr, flush=True)
            self.close_connection = True
        finally:
            conn.close()


def main(argv: list[str]) -> int:
    if argv[1:] == ["--list"]:
        print("\n".join(METRICS.values()))
        return 0
    if len(argv) not in (4, 5):
        print(__doc__, file=sys.stderr)
        return 2
    listen, Handler.upstream = argv[1], argv[2]
    with open(argv[3], encoding="utf-8") as f:
        Handler.slots = {n: (frozenset(r.lower() for r in v["repos"]), frozenset(v["branches"]))
                         for n, v in json.load(f).items()}
    Handler.counts = Counts(argv[4] if len(argv) == 5 else None, list(Handler.slots))
    # Caddy runs as this user: no other reaches the sockets
    os.umask(0o077)
    socketserver.ThreadingUnixStreamServer.daemon_threads = True
    servers = [socketserver.ThreadingUnixStreamServer(os.path.join(listen, f"{slot}.sock"), Handler)
               for slot in Handler.slots]
    for server in servers[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    servers[0].serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
