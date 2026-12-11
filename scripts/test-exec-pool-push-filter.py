#!/usr/bin/env python3
"""pkgs/exec-pool-push-filter with real git pushes: git -> Caddy (a slot site's receive-pack route, X-Pool-Slot set)
-> the filter -> Caddy's push socket -> git http-backend on a bare repository. A slot pushes its task's
`pool/<id>` and `refs/pool-wip/<id>` (a large push too, chunked), and nothing else: another branch, another task's,
a tag, a mixed push, a push with no manifest, an unknown slot and an unreadable body leave the remote as it was.
A pull request it opens (`POST /repos/o/r/pulls`, the slot site's route to the filter too) reaches the API only from
`pool/<id>`; another branch, another task's, a fork's or a body it cannot read is refused, and other API calls pass.
Its GraphQL (`POST /graphql`, routed to the filter too) passes one markPullRequestReadyForReview of the task's own pull
request, its head read with the filter's own query; another task's, branch's, fork's or unlisted repository's, and any
body with more or other than that mutation, is refused.
An edit of a pull request (`PATCH /repos/o/r/pulls/<n>`, routed to the filter too) passes only for the task's own, its
head read with the filter's own query by repository and number; any other, or any it cannot read, is refused.
An issue edit (`PATCH .../issues/<n>`, whatever it sets, `{}` too) reads with the filter's own query whether the
number is an issue or a pull request: an issue passes, a pull request only when it is the task's own.
An issue it opens, edits or labels (`POST /repos/o/r/issues`, `PATCH .../issues/<n>`, `POST .../issues/<n>/labels`, the
slot site's route to the filter too) reaches the API only when no label it names is `approved` or `needs-live`, in any
of GitHub's label shapes and any case; other labels pass alike.
A comment, an assignment or a label addition (`POST .../issues/<n>/comments`, `.../assignees`, `.../labels`, routed to
the filter too) reads the number as an edit does and passes for a plain issue or the task's own pull request, whatever
its body says.
A push into a repository not on the slot's own list (another slot's, none, or a look-alike) is refused before its
body is read, whatever the other slots' lists hold.
Its textfile counts each passed and refused request by slot, the first refusal included.
Usage: test-exec-pool-push-filter.py FILTER   (caddy and git on PATH)"""

import http.client
import http.server
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from gate_probe import check, finish

FILTER = os.path.abspath(sys.argv[1])
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True)


class Backend(http.server.BaseHTTPRequestHandler):
    """git http-backend as CGI over ROOT, the upstream GitHub stands for, and its REST API under /repos/, which records
    each call it gets."""
    protocol_version = "HTTP/1.1"
    root = ""
    api = []
    # GraphQL's pull requests by node id: (head, the repository it is from, the repository it is on)
    nodes = {"PR_own": ("pool/t-1", "o/r", "o/r"), "PR_other_task": ("pool/t-2", "o/r", "o/r"),
             "PR_main": ("main", "o/r", "o/r"), "PR_fork": ("pool/t-1", "f/r", "o/r"),
             "PR_unlisted": ("pool/t-1", "x/pub", "x/pub"), "PR_gone_fork": ("pool/t-1", None, "o/r")}
    numbers = {1: nodes["PR_own"], 2: nodes["PR_other_task"], 3: nodes["PR_main"], 4: nodes["PR_fork"],
               5: nodes["PR_gone_fork"], 6: ("pool/t-1", "o/s", "o/s"), 7: nodes["PR_unlisted"]}
    plain = {7, 8}
    errored = {8}
    reads = []
    patched = []
    received = []

    def log_message(self, *_):
        pass

    def body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            out = b""
            while (n := int(self.rfile.readline().split(b";")[0], 16)) > 0:
                out += self.rfile.read(n)
                self.rfile.readline()
            self.rfile.readline()
            return out
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    def cgi(self, method):
        path, _, query = self.path.partition("?")
        env = {"PATH": os.environ["PATH"], "GIT_PROJECT_ROOT": self.root, "GIT_HTTP_EXPORT_ALL": "1",
               "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "REMOTE_ADDR": "127.0.0.1",
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null"}
        if gp := self.headers.get("Git-Protocol"):
            env["GIT_PROTOCOL"] = gp
        data = self.body() if method == "POST" else b""
        if method == "POST":
            Backend.received.append(path)
        env["CONTENT_LENGTH"] = str(len(data))
        out = subprocess.run(["git", "http-backend"], input=data, env=env, capture_output=True).stdout
        head, _, rest = out.partition(b"\r\n\r\n")
        status, headers = 200, []
        for line in head.decode().split("\r\n"):
            k, _, v = line.partition(": ")
            if k.lower() == "status":
                status = int(v.split()[0])
            elif k:
                headers.append((k, v))
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(rest)))
        self.end_headers()
        self.wfile.write(rest)

    def do_GET(self):
        self.cgi("GET")

    def json(self, out):
        out = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_PATCH(self):
        Backend.api.append((self.path, self.body()))
        Backend.patched.append(self.path)
        self.json({"number": 1})

    def do_POST(self):
        if self.path == "/graphql":
            req = json.loads(self.body())
            if req["query"].startswith(("query($id: ID!) { node(id: $id)", "query($owner: String!")):
                Backend.reads.append(req)
                n = Backend.nodes.get(req["variables"].get("id")) or Backend.numbers.get(req["variables"].get("number"))
                pr = n and {"headRefName": n[0], "headRepository": n[1] and {"nameWithOwner": n[1]},
                            "repository": {"nameWithOwner": n[2]}}
                if "issueOrPullRequest" in req["query"]:
                    pr = ({"__typename": "Issue"} if req["variables"]["number"] in Backend.plain
                          else pr and {"__typename": "PullRequest", **pr})
                    self.json({"data": {"repository": {"issueOrPullRequest": pr}},
                               **({"errors": [{"message": "x"}]} if req["variables"]["number"] in Backend.errored else {})})
                    return
                self.json({"data": {"node": pr} if "id" in req["variables"] else {"repository": {"pullRequest": pr}}})
            else:
                Backend.api.append((self.path, json.dumps(req).encode()))
                self.json({"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}})
            return
        if self.path.startswith("/repos/"):
            Backend.api.append((self.path, self.body()))
            out = b'{"number": 1}'
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.cgi("POST")


def wait_for(probe, what, proc=None):
    deadline = time.monotonic() + 30
    while True:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"{what} exited {proc.returncode}: {proc.stderr.read()[-400:]}")
        try:
            probe()
            return
        except OSError:
            if time.monotonic() > deadline:
                raise SystemExit(f"{what} did not listen within 30 s") from None
            time.sleep(0.1)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def raw(sock, slot, body, headers=None, path="/o/r.git/git-receive-pack", method="POST"):
    """A request straight to the filter's socket, the way Caddy would send it."""
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    h = {"Content-Type": "application/x-git-receive-pack-request", **(headers or {})}
    if slot is not None:
        h["X-Pool-Slot"] = slot
    conn.request(method, path, body=body, headers=h)
    status = conn.getresponse().status
    conn.close()
    return status


def main():
    if shutil.which("caddy") is None or shutil.which("git") is None:
        raise SystemExit("caddy and git must be on PATH")
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        (d / "git" / "o").mkdir(parents=True)
        bare = d / "git" / "o" / "r.git"
        git("init", "--bare", "-q", str(bare))
        git("config", "http.receivepack", "true", cwd=bare)
        Backend.root = str(d / "git")
        backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        threading.Thread(target=backend.serve_forever, daemon=True).start()

        manifest = d / "manifest.json"
        manifest.write_text(json.dumps({"task": {"id": "t-1"}}))
        (d / "slots.json").write_text(json.dumps({"pool1": {"manifest": str(manifest), "repos": ["O/R", "o/s"]}}))
        fsock, push, down = str(d / "filter.sock"), str(d / "push.sock"), str(d / "down.sock")
        csock, cprom = str(d / "comments.sock"), d / "comments.prom"
        lsock, lprom = str(d / "labels.sock"), d / "labels.prom"
        port, cport, lport = free_port(), free_port(), free_port()
        (d / "Caddyfile").write_text(f"""{{
  admin off
  auto_https off
}}
http://127.0.0.1:{port} {{
  @receive path_regexp (?i)git-receive-pack
  @pulls {{
    path_regexp (?i)^/repos/(?i:o/r)/pulls/?$
    method POST
  }}
  handle @receive {{
    reverse_proxy unix/{fsock} {{
      header_up X-Pool-Slot pool1
      flush_interval -1
    }}
  }}
  handle @pulls {{
    reverse_proxy unix/{fsock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  @pullEdit {{
    path_regexp (?i)^/repos/(?i:o/r)/pulls/[0-9]+/?$
    method PATCH
  }}
  handle @pullEdit {{
    reverse_proxy unix/{fsock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  @issues {{
    path_regexp (?i)^/repos/(?i:o/r)/issues(/[0-9]+(/(labels|comments|assignees))?)?/?$
    method POST PATCH
  }}
  handle @issues {{
    reverse_proxy unix/{fsock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  @graphql {{
    path /graphql
    method POST
  }}
  handle @graphql {{
    reverse_proxy unix/{fsock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  handle {{
    reverse_proxy 127.0.0.1:{backend.server_port}
  }}
}}
http://127.0.0.1:{cport} {{
  @issues {{
    path_regexp (?i)^/repos/(?i:o/r)/issues(/[0-9]+(/(labels|comments|assignees))?)?/?$
    method POST PATCH
  }}
  handle @issues {{
    reverse_proxy unix/{csock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  handle {{
    reverse_proxy 127.0.0.1:{backend.server_port}
  }}
}}
http://127.0.0.1:{lport} {{
  @issues {{
    path_regexp (?i)^/repos/(?i:o/r)/issues(/[0-9]+(/(labels|comments|assignees))?)?/?$
    method POST PATCH
  }}
  handle @issues {{
    reverse_proxy unix/{lsock} {{
      header_up X-Pool-Slot pool1
    }}
  }}
  handle {{
    reverse_proxy 127.0.0.1:{backend.server_port}
  }}
}}
http:// {{
  bind unix/{down}
  reverse_proxy unix/{d}/nothing.sock
}}
http:// {{
  bind unix/{push}
  reverse_proxy 127.0.0.1:{backend.server_port} {{
    flush_interval -1
  }}
}}
""")
        caddy = subprocess.Popen(["caddy", "run", "--adapter", "caddyfile", "--config", str(d / "Caddyfile")],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        prom = d / "push-filter.prom"
        filt = subprocess.Popen([FILTER, fsock, push, str(d / "slots.json"), str(prom)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        broken = [(what, str(d / f"{n}.sock"), d / f"{n}.prom", subprocess.Popen(
                      [FILTER, str(d / f"{n}.sock"), up, str(d / "slots.json"), str(d / f"{n}.prom")],
                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True))
                  for n, (what, up) in enumerate([("a 502 upstream", down), ("no upstream", str(d / "nothing.sock"))])]
        ssock, sprom = str(d / "states.sock"), d / "states.prom"
        states = subprocess.Popen([FILTER, ssock, push, str(d / "slots.json"), str(sprom)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        notes = subprocess.Popen([FILTER, csock, push, str(d / "slots.json"), str(cprom)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        tags = subprocess.Popen([FILTER, lsock, push, str(d / "slots.json"), str(lprom)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        manifest2 = d / "manifest2.json"
        manifest2.write_text(json.dumps({"task": {"id": "t-9"}}))
        (d / "slots2.json").write_text(json.dumps({"pool1": {"manifest": str(manifest), "repos": ["O/R", "o/s"]},
                                                   "pool2": {"manifest": str(manifest2), "repos": ["o/t"]}}))
        rsock, rprom = str(d / "repos.sock"), d / "repos.prom"
        two = subprocess.Popen([FILTER, rsock, push, str(d / "slots2.json"), str(rprom)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            wait_for(lambda: socket.create_connection(("127.0.0.1", port), 0.2).close(), "caddy", caddy)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(push), "caddy's push socket", caddy)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(fsock), "the filter", filt)
            run(d, f"http://127.0.0.1:{port}/o/r.git", bare, fsock, manifest, prom)
            pulls(port, fsock, manifest, prom)
            issues(port, fsock, prom)
            edits(port, fsock, manifest, prom)
            graphql(port, fsock, prom)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(ssock), "the state filter", states)
            closes(ssock, manifest, sprom)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(csock), "the comment filter", notes)
            comments(csock, cport, manifest, cprom)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(lsock), "the label filter", tags)
            labels(lsock, lport, manifest, lprom)
            for what, sock, bprom, proc in broken:
                wait_for(lambda sock=sock: socket.socket(socket.AF_UNIX).connect(sock), what, proc)
                retry(what, sock, bprom)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(rsock), "the two-slot filter", two)
            repos(rsock, rprom)
        finally:
            for *_, proc in [*broken, (states,), (notes,), (tags,), (two,)]:
                proc.terminate()
                proc.wait(5)
            filt.terminate()
            caddy.terminate()
            filt.wait(5)
            caddy.wait(5)
            backend.shutdown()
        log = filt.stderr.read() if filt.stderr else ""
        check("refused (" in log and "passed ['refs/heads/pool/t-1']" in log,
              f"the filter logs what it refused and passed ({log[-300:]!r})")
        check("passed []" in log, "the large push came as git's empty probe, then chunked")
    listed = subprocess.run([FILTER, "--list"], capture_output=True, text=True).stdout.split()
    check(listed == [PUSHES, PULLS, ISSUES], f"--list names the textfile's metrics ({listed})")
    finish()


PUSHES, PULLS, ISSUES = ("exec_pool_push_filter_pushes_total", "exec_pool_push_filter_pulls_total",
                         "exec_pool_push_filter_issues_total")


def counts(prom, metric=PUSHES):
    """The textfile's series of metric as {(slot, result): value}."""
    out = {}
    for line in prom.read_text().splitlines():
        if line.startswith(metric + "{"):
            labels, value = line.split("{", 1)[1].split("} ")
            kv = dict(p.split("=", 1) for p in labels.split(","))
            out[(kv["slot"].strip('"'), kv["result"].strip('"'))] = int(value)
    return out


def run(d, url, bare, fsock, manifest, prom):
    zero = {(s, r): 0 for s in ("pool1", "unknown") for r in ("passed", "refused")}
    check(counts(prom) == zero and counts(prom, PULLS) == zero and counts(prom, ISSUES) == zero and oct(prom.stat().st_mode & 0o777) == "0o644",
          f"at start the textfile holds every series at 0, readable by node-exporter ({counts(prom)})")
    work = d / "work"
    git("init", "-q", str(work))
    (work / "f").write_text("one\n")
    git("add", "f", cwd=work)
    git("commit", "-qm", "one", cwd=work)

    def refs():
        return git("for-each-ref", "--format=%(refname)", cwd=bare).stdout.split()

    def push(*spec):
        return git("push", "--quiet", url, *spec, cwd=work)

    ok = push("HEAD:refs/heads/pool/t-1")
    check(ok.returncode == 0 and refs() == ["refs/heads/pool/t-1"], f"the task's own branch is pushed ({ok.stderr.strip()})")
    ok = push("+HEAD:refs/pool-wip/t-1")
    check(ok.returncode == 0 and "refs/pool-wip/t-1" in refs(), f"its snapshot ref is pushed ({ok.stderr.strip()})")
    ok = push(":refs/pool-wip/t-1")
    check(ok.returncode == 0 and "refs/pool-wip/t-1" not in refs(), f"and removed ({ok.stderr.strip()})")

    before = refs()
    bad = push("HEAD:refs/heads/main")
    c = counts(prom)
    check(bad.returncode != 0 and refs() == before and c[("pool1", "refused")] == 1 and c[("pool1", "passed")] == 3,
          f"one refused push to main counts 1 refused beside the 3 passed ({c})")
    for what, spec in [
        ("main", ["HEAD:refs/heads/main"]),
        ("another task's branch", ["HEAD:refs/heads/pool/t-2"]),
        ("another task's snapshot", ["HEAD:refs/pool-wip/t-2"]),
        ("a branch under the task's", ["HEAD:refs/heads/pool/t-1/x"]),
        ("a tag", ["HEAD:refs/tags/v1"]),
        ("its branch beside main", ["HEAD:refs/heads/pool/t-1", "HEAD:refs/heads/main"]),
        ("main deleted", [":refs/heads/pool/t-1", ":refs/heads/main"]),
    ]:
        if what == "its branch beside main":
            (work / "f").write_text("two\n")
            git("commit", "-qam", "two", cwd=work)
        bad = push(*spec)
        check(bad.returncode != 0 and refs() == before, f"{what} is refused and the remote is untouched ({refs()})")

    # past http.postBuffer: git probes, then sends the pack chunked
    (work / "big").write_bytes(os.urandom(3 << 20))
    git("add", "big", cwd=work)
    git("commit", "-qm", "big", cwd=work)
    ok = push("HEAD:refs/heads/pool/t-1")
    head = git("rev-parse", "HEAD", cwd=work).stdout.strip()
    landed = git("rev-parse", "refs/heads/pool/t-1", cwd=bare).stdout.strip()
    check(ok.returncode == 0 and landed == head, f"a large push to the task's branch lands ({ok.stderr.strip()[-200:]})")

    manifest.rename(manifest.with_suffix(".gone"))
    (work / "f").write_text("three\n")
    git("commit", "-qam", "three", cwd=work)
    bad = push("HEAD:refs/heads/pool/t-1")
    check(bad.returncode != 0 and git("rev-parse", "refs/heads/pool/t-1", cwd=bare).stdout.strip() == head,
          "with no manifest (no task in the slot) nothing is pushed")
    manifest.with_suffix(".gone").rename(manifest)

    upd = b"%s %s refs/heads/pool/t-1\x00 report-status\n" % (b"0" * 40, b"1" * 40)
    pkt = b"%04x%s0000" % (len(upd) + 4, upd)
    shallow = b"shallow %s\n" % (b"2" * 40)
    check(raw(fsock, "pool1", b"%04x%s" % (len(shallow) + 4, shallow) + pkt) != 403,
          "a shallow clone's push, its capabilities after the shallow line, passes the filter")
    check(raw(fsock, None, pkt) == 403 and raw(fsock, "pool9", pkt) == 403,
          "a request with no slot, or a slot the filter does not know, is refused")
    check(raw(fsock, "pool1", b"zzzz") == 403 and raw(fsock, "pool1", pkt[:10]) == 403
          and raw(fsock, "pool1", pkt, {"Content-Encoding": "gzip"}) == 403,
          "a body that is no pkt-line, a cut one and a compressed one are refused")
    c = counts(prom)
    check(c[("unknown", "refused")] == 2 and c[("pool1", "refused")] == 12 and "pool9" not in str(c),
          f"a request with no slot or an unknown one counts as unknown, not as its header's name ({c})")


def api(port, path, body, headers=None, chunked=False, method="POST"):
    """A REST call as gh api sends it through the slot's site: its status and the JSON it got back."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    conn.request(method, path, body=iter([data]) if chunked else data, encode_chunked=chunked,
                 headers={"Content-Type": "application/json; charset=utf-8", "X-GitHub-Api-Version": "2022-11-28",
                          **(headers or {})})
    resp = conn.getresponse()
    out = resp.read()
    conn.close()
    try:
        return resp.status, json.loads(out or b"{}")
    except ValueError:
        return resp.status, {"text": out.decode(errors="replace")}


def pulls(port, fsock, manifest, prom):
    pr = {"head": "pool/t-1", "base": "main", "title": "t", "body": "b"}
    pushes = counts(prom)
    status, got = api(port, "/repos/o/r/pulls", pr)
    check(status == 201 and Backend.api == [("/repos/o/r/pulls", json.dumps(pr).encode())],
          f"a pull request from the task's own branch reaches the API as sent ({status} {got} {Backend.api})")
    status, _ = api(port, "/repos/O/r/pulls/", {**pr, "head": "o:pool/t-1", "head_repo": "r"})
    check(status == 201 and len(Backend.api) == 2, f"and named with the repository's own owner ({status})")
    status, _ = api(port, "/repos/o/r/pulls", {**pr, "head_repo": "o/r"}, chunked=True)
    check(status == 201 and len(Backend.api) == 3 and json.loads(Backend.api[-1][1])["head_repo"] == "o/r",
          f"and sent chunked, its repository named in full ({status})")
    for what, body in [
        ("main", {**pr, "head": "main"}),
        ("another task's branch", {**pr, "head": "pool/t-2"}),
        ("a branch under the task's", {**pr, "head": "pool/t-1/x"}),
        ("a fork's branch of that name", {**pr, "head": "other:pool/t-1"}),
        ("another repository's branch", {**pr, "head_repo": "elsewhere"}),
        ("no head", {"base": "main", "title": "t"}),
        ("a head given twice", b'{"head": "pool/t-1", "head": "main", "base": "main"}'),
        ("a body that is no JSON object", b'["pool/t-1"]'),
        ("a body that is no JSON", b"head=pool/t-1"),
        ("a head given twice, one escaped", b'{"head": "pool/t-1", "h\\u0065ad": "main"}'),
        ("an issue turned into one", {**pr, "issue": 7}),
        ("a body over 1 MiB", {**pr, "body": "x" * (1 << 20)}),
        ("another repository's branch named in full", {**pr, "head_repo": "o/elsewhere"}),
        ("a form body", (b"head=pool/t-1", {"Content-Type": "application/x-www-form-urlencoded"})),
        ("a compressed body", (json.dumps(pr).encode(), {"Content-Encoding": "gzip"})),
    ]:
        body, headers = body if isinstance(body, tuple) else (body, {})
        status, got = api(port, "/repos/o/r/pulls", body, headers)
        check(status == 403 and len(Backend.api) == 3 and "refused by the pool's filter" in got.get("message", ""),
              f"a pull request from {what} is refused with a message, and never reaches the API ({status} {got})")
    manifest.rename(manifest.with_suffix(".gone"))
    status, _ = api(port, "/repos/o/r/pulls", pr)
    check(status == 403 and len(Backend.api) == 3, "with no manifest (no task in the slot) no pull request is opened")
    manifest.with_suffix(".gone").rename(manifest)
    js = {"Content-Type": "application/json"}
    check(raw(fsock, "pool9", json.dumps(pr).encode(), js, "/repos/o/r/pulls") == 403
          and raw(fsock, "pool1", json.dumps(pr).encode(), js, "/repos/o/r/pulls?x=1") == 403 and len(Backend.api) == 3,
          "a pull request from a slot the filter does not know, or with a query, is refused")
    reads = len(Backend.reads)
    status, got = api(port, "/repos/o/r/issues/1/comments", {"body": 1})
    check(status == 403 and len(Backend.api) == 3 and len(Backend.reads) == reads
          and "not a JSON object with a string body" in got.get("message", ""),
          f"a comment through the site goes to the filter, one with no string body refused unread ({status} {got})")
    c = counts(prom, PULLS)
    check(c[("pool1", "passed")] == 3 and c[("pool1", "refused")] == 17 and c[("unknown", "refused")] == 1
          and counts(prom) == pushes and counts(prom, ISSUES)[("pool1", "refused")] == 1,
          f"pull requests count apart from pushes, the comment in neither but as an issue write ({c})")


def issues(port, fsock, prom):
    """Every route that adds a label to an issue, through the slot's site: an authorizing one never reaches the API. A
    label addition that passes reads its number, so labels() sends those to a filter with reads to spare."""
    Backend.api.clear()
    pulls_before, pushes_before, issues_before = counts(prom, PULLS), counts(prom), counts(prom, ISSUES)
    routes = [("POST", "/repos/o/r/issues", lambda labels: {"title": "t", "body": "b", "labels": labels}),
              ("PATCH", "/repos/o/r/issues/7", lambda labels: {"labels": labels}),
              ("POST", "/repos/o/r/issues/7/labels", lambda labels: {"labels": labels}),
              ("POST", "/repos/o/r/issues/7/labels", lambda labels: labels)]
    passed = 0
    for method, path, body in routes[:1]:
        for labels in (["bug"], [{"name": "pool"}], []):
            status, got = api(port, path, body(labels), method=method)
            passed += 1
            check(status in (200, 201) and Backend.api[-1] == (path, json.dumps(body(labels)).encode()),
                  f"{method} {path} with labels {labels} reaches the API as sent ({status} {got})")
    for what, method, path, body in [
        ("an issue without labels", "POST", "/repos/O/R/issues/", {"title": "t", "body": "labels: approved"}),
        ("an issue closed", "PATCH", "/repos/o/r/issues/7", {"state": "closed"}),
    ]:
        status, got = api(port, path, body, method=method)
        passed += 1
        check(status in (200, 201) and Backend.api[-1][0] == path,
              f"{what} reaches the API ({status} {got})")
    sent = len(Backend.api)
    refused = 0
    for label in ("approved", "needs-live"):
        for shape, labels in [("by name", [label]), ("as an object", [{"name": label}]), ("in other case", [label.upper()]),
                              ("padded", [f" {label} "]), ("beside another", ["bug", label]),
                              ("with a zero-width space", [label[:3] + "\u200b" + label[3:]]),
                              ("in fullwidth letters", ["".join(chr(ord(ch) + 0xfee0) for ch in label)]),
                              ("with a combining mark", [label + "\u0301"])]:
            for method, path, body in routes:
                status, got = api(port, path, body(labels), method=method)
                refused += 1
                check(status == 403 and len(Backend.api) == sent and "issue refused by the pool's filter" in got.get("message", ""),
                      f"{method} {path} adding {label} {shape} is refused with a message, and never reaches the API ({status} {got})")
        status, got = api(port, "/repos/o/r/issues/7/labels", label)
        refused += 1
        check(status == 403 and len(Backend.api) == sent, f"{label} as a bare string body is refused ({status} {got})")
    for what, method, path, body in [
        ("a label by id", "POST", "/repos/o/r/issues/7/labels", {"labels": [{"id": 1}]}),
        ("a label object with more than a name", "PATCH", "/repos/o/r/issues/7", {"labels": [{"name": "bug", "id": 1}]}),
        ("labels that are no list", "POST", "/repos/o/r/issues", {"title": "t", "labels": {"name": "approved"}}),
        ("labels null", "PATCH", "/repos/o/r/issues/7", {"labels": None}),
        ("a label that is a number", "POST", "/repos/o/r/issues/7/labels", [1]),
        ("a key given twice", "PATCH", "/repos/o/r/issues/7", b'{"labels": [], "labels": ["approved"]}'),
        ("a key given twice, one escaped", "PATCH", "/repos/o/r/issues/7", b'{"labels": [], "l\\u0061bels": ["approved"]}'),
        ("a labels object with more keys", "POST", "/repos/o/r/issues/7/labels", {"labels": ["bug"], "x": ["approved"]}),
        ("a body that is no JSON object", "POST", "/repos/o/r/issues", ["approved"]),
        ("a body that is no JSON", "POST", "/repos/o/r/issues", b"labels=approved"),
        ("an edit by POST", "POST", "/repos/o/r/issues/7", {"labels": ["bug"]}),
        ("a creation by PATCH", "PATCH", "/repos/o/r/issues", {"title": "t"}),
        ("labels added by PATCH", "PATCH", "/repos/o/r/issues/7/labels", ["bug"]),
        ("a form body", "POST", "/repos/o/r/issues", (b"title=t&labels[]=approved",
                                                     {"Content-Type": "application/x-www-form-urlencoded"})),
        ("a compressed body", "PATCH", "/repos/o/r/issues/7", (json.dumps({"labels": ["approved"]}).encode(),
                                                               {"Content-Encoding": "gzip"})),
        ("a body over 1 MiB", "POST", "/repos/o/r/issues", {"title": "t", "body": "x" * (1 << 20)}),
    ]:
        body, headers = body if isinstance(body, tuple) else (body, {})
        status, got = api(port, path, body, headers, method=method)
        refused += 1
        check(status == 403 and len(Backend.api) == sent and "issue refused by the pool's filter" in got.get("message", ""),
              f"an issue write with {what} is refused and never reaches the API ({status} {got})")
    js = {"Content-Type": "application/json"}
    check(raw(fsock, "pool9", json.dumps(["bug"]).encode(), js, "/repos/o/r/issues/7/labels") == 403
          and raw(fsock, "pool1", json.dumps(["bug"]).encode(), js, "/repos/o/r/issues/7/labels?x=1") == 403
          and raw(fsock, "pool1", json.dumps({"name": "approved"}).encode(), js, "/repos/o/r/labels") == 403
          and len(Backend.api) == sent,
          "an issue write from a slot the filter does not know, with a query, or the repository's labels, is refused")
    status, _ = api(port, "/repos/o/r/pulls", {"head": "pool/t-1", "base": "main", "title": "t"})
    check(status == 201 and Backend.api[-1][0] == "/repos/o/r/pulls", f"a pull request still passes ({status})")
    c = counts(prom, ISSUES)
    check(c[("pool1", "passed")] - issues_before[("pool1", "passed")] == passed
          and c[("pool1", "refused")] - issues_before[("pool1", "refused")] == refused + 1
          and c[("unknown", "refused")] == 1
          and counts(prom, PULLS)[("pool1", "passed")] == pulls_before[("pool1", "passed")] + 1
          and counts(prom) == {**pushes_before, ("pool1", "refused"): pushes_before[("pool1", "refused")] + 1},
          f"issue writes count apart from pull requests and pushes, the repository's labels as no issue ({c})")


def edits(port, fsock, manifest, prom):
    """An edit of a pull request: the filter reads its head by repository and number, and passes only the task's own."""
    Backend.api.clear()
    before, pushes, reads = counts(prom, PULLS), counts(prom), len(Backend.reads)
    edit = {"title": "t2", "body": "b2", "state": "closed"}
    status, got = api(port, "/repos/o/r/pulls/1", edit, method="PATCH")
    check(status == 200 and Backend.api == [("/repos/o/r/pulls/1", json.dumps(edit).encode())]
          and Backend.patched[-1] == "/repos/o/r/pulls/1" and Backend.reads[-1] == {
              "query": EDIT_READ, "variables": {"owner": "o", "name": "r", "number": 1}},
          f"an edit of the task's own pull request reaches the API as a PATCH, as sent, its head read by the filter's own "
          f"query with the repository and number as variables ({status} {got} {Backend.reads[-1]})")
    status, _ = api(port, "/REPOS/O/R/PULLS/1/", edit, method="PATCH")
    check(status == 200 and len(Backend.api) == 2 and Backend.patched[-1] == "/REPOS/O/R/PULLS/1/",
          f"and spelled in upper case with a trailing slash ({status})")
    sent = len(Backend.api)
    for what, n in [("another task's", 2), ("main's", 3), ("a fork's, from a branch of the task's name,", 4),
                    ("a gone fork's", 5), ("another listed repository's, answered for this path,", 6),
                    ("an unlisted repository's", 7), ("an unknown number's", 99)]:
        status, got = api(port, f"/repos/o/r/pulls/{n}", edit, method="PATCH")
        check(status == 403 and len(Backend.api) == sent
              and got.get("message") == "pull request refused by the pool's filter: not a pull request of this slot's task",
              f"an edit of {what} pull request is refused with the fixed text, and never reaches the API ({status} {got})")
    looked = len(Backend.reads)
    js, body = {"Content-Type": "application/json"}, json.dumps(edit).encode()
    for what, args in [("a POST", ("pool1", body, js, "/repos/o/r/pulls/1", "POST")),
                       ("a PUT", ("pool1", body, js, "/repos/o/r/pulls/1", "PUT")),
                       ("a DELETE", ("pool1", body, js, "/repos/o/r/pulls/1", "DELETE")),
                       ("a query", ("pool1", body, js, "/repos/o/r/pulls/1?x=1", "PATCH")),
                       ("a form body", ("pool1", b"title=t", {"Content-Type": "application/x-www-form-urlencoded"},
                                        "/repos/o/r/pulls/1", "PATCH")),
                       ("an unknown slot", ("pool9", body, js, "/repos/o/r/pulls/1", "PATCH")),
                       ("number 0", ("pool1", body, js, "/repos/o/r/pulls/0", "PATCH")),
                       ("a number past a GraphQL Int", ("pool1", body, js, "/repos/o/r/pulls/9999999999", "PATCH"))]:
        status = raw(fsock, *args)
        check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == looked,
              f"an edit of a pull request by {what} is refused, nothing read or sent upstream ({status})")
    manifest.rename(manifest.with_suffix(".gone"))
    status, _ = api(port, "/repos/o/r/pulls/1", edit, method="PATCH")
    check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == looked,
          f"with no manifest (no task in the slot) no edit passes and no pull request is read ({status})")
    manifest.with_suffix(".gone").rename(manifest)
    c = counts(prom, PULLS)
    check(c[("pool1", "passed")] - before[("pool1", "passed")] == 2
          and c[("pool1", "refused")] - before[("pool1", "refused")] == 15
          and c[("unknown", "refused")] - before[("unknown", "refused")] == 1 and len(Backend.reads) - reads == 9
          and counts(prom) == pushes,
          f"edits count with the slot's pull requests, a number no pull request has (pulls/0) too, one read each that "
          f"reached the lookup ({c})")


READY = "mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { isDraft } } }"


def graphql(port, fsock, prom):
    Backend.api.clear()
    before = counts(prom, PULLS)
    status, got = api(port, "/graphql", {"query": READY, "variables": {"id": "PR_own"}})
    check(status == 200 and len(Backend.api) == 1 and Backend.reads[-1] == {
        "query": "query($id: ID!) { node(id: $id) { ... on PullRequest { headRefName headRepository { nameWithOwner } "
                 "repository { nameWithOwner } } } }", "variables": {"id": "PR_own"}},
          f"the ready mark of the task's own pull request reaches GraphQL, its head read with the filter's query ({status} {got})")
    for what, body in [
        ("inline", {"query": 'mutation Ready { markPullRequestReadyForReview(input: {pullRequestId: "PR_own"}) '
                             "{ clientMutationId pullRequest { id url } } }", "operationName": "Ready"}),
        ("its whole input a variable, and commas", {
            "query": "mutation($in: MarkPullRequestReadyForReviewInput!) {\n"
                     "  markPullRequestReadyForReview(input: $in) { __typename, }\n}",
            "variables": {"in": {"pullRequestId": "PR_own"}}}),
    ]:
        status, _ = api(port, "/graphql", body)
        check(status == 200 and json.loads(Backend.api[-1][1]) == body, f"and written {what} ({status})")
    sent = len(Backend.api)
    for what, body in [
        ("another task's pull request", {"query": READY, "variables": {"id": "PR_other_task"}}),
        ("main's pull request", {"query": READY, "variables": {"id": "PR_main"}}),
        ("a fork's pull request from a branch of the task's name", {"query": READY, "variables": {"id": "PR_fork"}}),
        ("a pull request whose fork is gone", {"query": READY, "variables": {"id": "PR_gone_fork"}}),
        ("an unlisted repository's pull request", {"query": READY, "variables": {"id": "PR_unlisted"}}),
        ("a node that is no pull request", {"query": READY, "variables": {"id": "MDQ6VXNlcjE="}}),
        ("a second operation", {"query": READY + " query { viewer { login } }", "variables": {"id": "PR_own"}}),
        ("a second field", {"query": READY.replace("} } }", "} } viewer { login } }"), "variables": {"id": "PR_own"}}),
        ("an alias", {"query": READY.replace("{ markPull", "{ m: markPull"), "variables": {"id": "PR_own"}}),
        ("an aliased read back", {"query": READY.replace("{ isDraft }", "{ d: isDraft }"), "variables": {"id": "PR_own"}}),
        ("a read back of more than the pull request's own fields",
         {"query": READY.replace("{ isDraft }", "{ repository { name } }"), "variables": {"id": "PR_own"}}),
        ("a fragment", {"query": READY.replace("{ isDraft }", "{ ...F }") + " fragment F on PullRequest { isDraft }",
                        "variables": {"id": "PR_own"}}),
        ("a directive", {"query": READY.replace("isDraft", "isDraft @include(if: true)"), "variables": {"id": "PR_own"}}),
        ("a query", {"query": "query($id: ID!) { node(id: $id) { id } }", "variables": {"id": "PR_own"}}),
        ("the shorthand query", {"query": "{ viewer { login } }"}),
        ("a mutation by another name", {"query": READY.replace("markPullRequestReadyForReview", "mergePullRequest"),
                                        "variables": {"id": "PR_own"}}),
        ("the draft mark", {"query": READY.replace("markPullRequestReadyForReview", "convertPullRequestToDraft"),
                            "variables": {"id": "PR_own"}}),
        ("a second input field", {"query": READY.replace("$id}", "$id, clientMutationId: \"x\"}"),
                                  "variables": {"id": "PR_own"}}),
        ("a second input field in its variables", {
            "query": "mutation($in: MarkPullRequestReadyForReviewInput!) { markPullRequestReadyForReview(input: $in) "
                     "{ __typename } }", "variables": {"in": {"pullRequestId": "PR_own", "clientMutationId": "x"}}}),
        ("a second variable", {"query": READY, "variables": {"id": "PR_own", "other": "PR_main"}}),
        ("a variable declared and never used", {"query": READY.replace("$id}", '"PR_own"}'), "variables": {"id": "PR_main"}}),
        ("another operation named", {"query": READY, "variables": {"id": "PR_own"}, "operationName": "Other"}),
        ("a batch", [{"query": READY, "variables": {"id": "PR_own"}}]),
        ("a key given twice", b'{"query": "%s", "query": "{ viewer { login } }", "variables": {"id": "PR_own"}}'
         % READY.encode()),
        ("a key no GraphQL request has", {"query": READY, "variables": {"id": "PR_own"}, "extensions": {}}),
        ("a block string", {"query": READY.replace("$id}", '"""PR_own"""}').replace("($id: ID!) ", "")}),
        ("no JSON", b"mutation { markPullRequestReadyForReview }"),
        ("a form body", ({"query": READY}, {"Content-Type": "application/x-www-form-urlencoded"})),
        ("a control character in its id", {"query": READY.replace("$id}", '"PR_own\tx"}').replace("($id: ID!) ", "")}),
        ("a comment", {"query": READY.replace("{ isDraft }", "{ isDraft # x\n }"), "variables": {"id": "PR_own"}}),
        ("a BOM", {"query": "\ufeff" + READY, "variables": {"id": "PR_own"}}),
        ("a vertical tab, no GraphQL whitespace", {"query": READY.replace("mutation", "mutation\v"), "variables": {"id": "PR_own"}}),
        ("the filter's own read", {"query": RESOLVE, "variables": {"id": "PR_own"}}),
    ]:
        body, headers = body if isinstance(body, tuple) else (body, {})
        status, got = api(port, "/graphql", body, headers)
        check(status == 403 and len(Backend.api) == sent and "refused by the pool's filter" in got.get("message", "")
              and not any(w in got["message"] for w in ("x/pub", "f/r", "pool/t-2", "main'")),
              f"a GraphQL body with {what} is refused with a message naming nothing read upstream, and never reaches "
              f"GraphQL ({status} {got})")
    js = {"Content-Type": "application/json"}
    ready = json.dumps({"query": READY, "variables": {"id": "PR_own"}}).encode()
    check(raw(fsock, "pool1", ready, js, "/graphql?x=1") == 403 and raw(fsock, "pool1", ready, js, "/GRAPHQL") == 403
          and raw(fsock, "pool9", ready, js, "/graphql") == 403 and len(Backend.api) == sent,
          "a ready mark with a query, another spelling of the path, or from a slot the filter does not know, is refused")
    c = counts(prom, PULLS)
    check(c[("pool1", "passed")] - before[("pool1", "passed")] == 3
          and c[("pool1", "refused")] - before[("pool1", "refused")] == 35,
          f"ready marks count with the slot's pull requests ({c})")
    first = len(Backend.reads)
    for _ in range(21):
        status, got = api(port, "/graphql", {"query": READY, "variables": {"id": "PR_main"}})
        if "over 20 pull request reads" in got.get("message", ""):
            break
    reads = len(Backend.reads)
    status, again = api(port, "/graphql", {"query": READY, "variables": {"id": "PR_own"}})
    check(0 < reads - first <= 20 and status == 403 and len(Backend.reads) == reads and "try again later" in again["message"],
          f"a slot reads at most 20 pull requests upstream in 10 minutes, then is refused before reading, told to "
          f"retry ({got} {again})")
    status, again = api(port, "/repos/o/r/pulls/1", {"title": "t"}, method="PATCH")
    check(status == 403 and len(Backend.reads) == reads and "try again later" in again["message"],
          f"the edit of its own pull request shares that limit, refused before reading ({status} {again})")
    sent = len(Backend.api)
    status, again = api(port, "/repos/o/r/issues/1", {"state": "closed"}, method="PATCH")
    check(status == 403 and len(Backend.reads) == reads and len(Backend.api) == sent and "try again later" in again["message"],
          f"and so does closing its own pull request through the issues API ({status} {again})")
    status, again = api(port, "/repos/o/r/issues/1/comments", {"body": "b"})
    check(status == 403 and len(Backend.reads) == reads and len(Backend.api) == sent and "try again later" in again["message"],
          f"and a comment on its own pull request through the site ({status} {again})")


def send(sock, method, path, body, headers=None):
    """A request straight to a filter's socket as pool1: its status and the message it got back."""
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request(method, path, body=body if isinstance(body, bytes) else json.dumps(body).encode(),
                 headers={"Content-Type": "application/json", "X-Pool-Slot": "pool1", **(headers or {})})
    resp = conn.getresponse()
    got = resp.read().decode(errors="replace")
    conn.close()
    try:
        return resp.status, json.loads(got or "{}").get("message", "")
    except (ValueError, AttributeError):
        return resp.status, got


def closes(sock, manifest, prom):
    """An issue edit, a state set or any other, on a filter of its own (its own read budget): the filter reads whether
    the number is an issue or a pull request, and a pull request is edited only when it is the task's own."""
    Backend.api.clear()
    reads = len(Backend.reads)
    close = {"state": "closed"}
    status, _ = send(sock, "PATCH", "/repos/o/r/issues/1", close)
    check(status == 200 and Backend.api == [("/repos/o/r/issues/1", json.dumps(close).encode())]
          and Backend.patched[-1] == "/repos/o/r/issues/1" and len(Backend.reads) == reads + 1
          and Backend.reads[-1] == {"query": STATE_READ, "variables": {"owner": "o", "name": "r", "number": 1}},
          f"closing the task's own pull request through the issues API reaches the API as a PATCH, as sent, after one "
          f"read with the filter's own query ({status} {Backend.reads[-1]})")
    check(counts(prom, ISSUES)[("pool1", "passed")] == 1 and counts(prom, PULLS)[("pool1", "passed")] == 0,
          f"and counts as an issue write passed ({counts(prom, ISSUES)})")
    refused = 0
    for what, n, body in [("another task's pull request", 2, close), ("main's pull request", 3, close),
                          ("a fork's pull request from a branch of the task's name", 4, close),
                          ("another task's pull request, its state_reason alone", 2, {"state_reason": "not_planned"}),
                          ("another task's pull request, its state null", 2, {"state": None}),
                          ("another task's pull request, its state in other case", 2, {"State": "closed"}),
                          ("a plain issue in an answer that carries errors", 8, close),
                          ("an unknown number", 99, close)]:
        reads, sent = len(Backend.reads), len(Backend.api)
        status, msg = send(sock, "PATCH", f"/repos/o/r/issues/{n}", body)
        refused += 1
        check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == reads + 1
              and msg == "issue refused by the pool's filter: not a pull request of this slot's task",
              f"a state set on {what} through the issues API is refused with the fixed text after one read, and never "
              f"reaches the API ({status} {msg})")
    check(counts(prom, ISSUES)[("pool1", "refused")] == refused, f"and counts as an issue write refused ({counts(prom, ISSUES)})")
    reads = len(Backend.reads)
    status, _ = send(sock, "PATCH", "/repos/o/r/issues/7", close)
    check(status == 200 and Backend.api[-1] == ("/repos/o/r/issues/7", json.dumps(close).encode())
          and len(Backend.reads) == reads + 1, f"closing a plain issue passes after one read ({status})")
    for body in ({"title": "t2"}, {"labels": ["bug"]}):
        reads = len(Backend.reads)
        status, _ = send(sock, "PATCH", "/repos/o/r/issues/7", body)
        check(status == 200 and Backend.api[-1] == ("/repos/o/r/issues/7", json.dumps(body).encode())
              and len(Backend.reads) == reads + 1, f"an issue edit setting no state ({body}) passes after one read ({status})")
    for what, n, body in [("another task's pull request retitled", 2, {"title": "t"}),
                          ("another task's pull request rewritten", 2, {"body": "b"}),
                          ("another task's pull request labelled", 2, {"labels": ["bug"]}),
                          ("another task's pull request, nothing set", 2, {}),
                          ("main's pull request retitled", 3, {"title": "t"}),
                          ("a fork's pull request retitled", 4, {"title": "t"}),
                          ("an unknown number retitled", 99, {"title": "t"})]:
        reads, sent = len(Backend.reads), len(Backend.api)
        status, msg = send(sock, "PATCH", f"/repos/o/r/issues/{n}", body)
        refused += 1
        check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == reads + 1 and msg == HIDDEN,
              f"an issue edit of {what} is refused with the fixed text after one read, and never reaches the API "
              f"({status} {msg})")
    reads = len(Backend.reads)
    status, _ = send(sock, "PATCH", "/repos/o/r/issues/1", {"title": "t"})
    check(status == 200 and Backend.api[-1] == ("/repos/o/r/issues/1", json.dumps({"title": "t"}).encode())
          and len(Backend.reads) == reads + 1,
          f"retitling the task's own pull request through the issues API passes after one read, as sent ({status})")
    reads, sent = len(Backend.reads), len(Backend.api)
    status, msg = send(sock, "PATCH", "/repos/o/r/issues/2", {"labels": ["approved"]})
    refused += 1
    check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == reads and "only the owner applies" in msg,
          f"an authorizing label on another task's pull request is refused by the label check, nothing read ({status} {msg})")
    for what, path, body in [("number 0", "/repos/o/r/issues/0", close),
                             ("a number past a GraphQL Int", "/repos/o/r/issues/9999999999", close),
                             ("an authorizing label beside it", "/repos/o/r/issues/1", {**close, "labels": ["approved"]}),
                             ("a repository off the slot's list", "/repos/x/pub/issues/7", close)]:
        status, msg = send(sock, "PATCH", path, body)
        refused += 1
        check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == reads
              and ("labels" not in body or "only the owner applies" in msg),
              f"a state set with {what} is refused, nothing read or sent upstream ({status} {msg})")
    manifest.rename(manifest.with_suffix(".gone"))
    status, msg = send(sock, "PATCH", "/repos/o/r/issues/1", close)
    refused += 1
    check(status == 403 and len(Backend.api) == sent and len(Backend.reads) == reads,
          f"with no manifest (no task in the slot) no state is set and nothing is read ({status} {msg})")
    manifest.with_suffix(".gone").rename(manifest)
    c = counts(prom, ISSUES)
    check(c[("pool1", "passed")] == 5 and c[("pool1", "refused")] == refused
          and not any(counts(prom, PULLS).values()) and not any(counts(prom).values()),
          f"every state set and edit counts as an issue write, none as a pull request or push ({c})")
    for _ in range(21):
        status, msg = send(sock, "PATCH", "/repos/o/r/issues/2", close)
        if "over 20 pull request reads" in msg:
            break
    reads = len(Backend.reads)
    status, again = send(sock, "PATCH", "/repos/o/r/issues/1", close)
    check(status == 403 and len(Backend.reads) == reads and len(Backend.api) == sent and "try again later" in again,
          f"state sets share the slot's read limit: past it, closing its own pull request is refused before reading, "
          f"told to retry ({msg} {again})")


HIDDEN = "issue refused by the pool's filter: not a pull request of this slot's task"


def comments(sock, port, manifest, prom):
    """A comment, an assignment and an issue edit, on a filter of its own (its own read budget) behind a second site:
    the number is read, a plain issue passes and a pull request only when it is the task's own, whatever the body says."""
    Backend.api.clear()
    passed = refused = 0
    for labels in (["bug"], [{"name": "pool"}], []):
        reads, body = len(Backend.reads), {"labels": labels}
        status, got = api(port, "/repos/o/r/issues/7", body, method="PATCH")
        passed += 1
        check(status == 200 and Backend.api[-1] == ("/repos/o/r/issues/7", json.dumps(body).encode())
              and Backend.patched[-1] == "/repos/o/r/issues/7" and len(Backend.reads) == reads + 1,
              f"PATCH /repos/o/r/issues/7 with labels {labels} through the slot's site reaches the API as a PATCH, as "
              f"sent, after one read ({status} {got})")
    reads, body = len(Backend.reads), {"body": "b"}
    status, got = api(port, "/repos/o/r/issues/1/comments", body)
    passed += 1
    check(status == 201 and Backend.api[-1] == ("/repos/o/r/issues/1/comments", json.dumps(body).encode())
          and len(Backend.reads) == reads + 1,
          f"a comment on the task's own pull request through the slot's site passes after one read, as sent ({status} {got})")
    for sub, body in [("comments", {"body": "labels: [approved]"}), ("assignees", {"assignees": ["o"]})]:
        path, reads, patched = f"/repos/o/r/issues/1/{sub}", len(Backend.reads), len(Backend.patched)
        status, msg = send(sock, "POST", path, body)
        passed += 1
        check(status == 201 and Backend.api[-1] == (path, json.dumps(body).encode()) and len(Backend.patched) == patched
              and len(Backend.reads) == reads + 1
              and Backend.reads[-1] == {"query": STATE_READ, "variables": {"owner": "o", "name": "r", "number": 1}},
              f"POST {sub} on the task's own pull request reaches the API as a POST of that path, as sent, after one "
              f"read with the filter's own query ({status} {msg})")
        foreign = [("another task's pull request", 2), ("main's pull request", 3),
                   ("a fork's pull request from a branch of the task's name", 4), ("an unknown number", 99),
                   ("a plain issue in an answer that carries errors", 8)]
        for what, n in foreign if sub == "comments" else foreign[:1]:
            reads, sent = len(Backend.reads), len(Backend.api)
            status, msg = send(sock, "POST", f"/repos/o/r/issues/{n}/{sub}", body)
            refused += 1
            check(status == 403 and msg == HIDDEN and len(Backend.reads) == reads + 1 and len(Backend.api) == sent,
                  f"POST {sub} on {what} is refused with the fixed text after one read, and never reaches the API "
                  f"({status} {msg})")
        reads = len(Backend.reads)
        status, _ = send(sock, "POST", f"/repos/o/r/issues/7/{sub}", body)
        passed += 1
        check(status == 201 and Backend.api[-1][0] == f"/repos/o/r/issues/7/{sub}" and len(Backend.reads) == reads + 1,
              f"POST {sub} on a plain issue passes after one read ({status})")
    for body in [{"body": "Grade: 9/10 (head 0123" + "a" * 36 + ")"}, {"body": "head: main"}]:
        reads = len(Backend.reads)
        status, msg = send(sock, "POST", "/repos/o/r/issues/1/comments", body)
        passed += 1
        check(status == 201 and Backend.api[-1] == ("/repos/o/r/issues/1/comments", json.dumps(body).encode())
              and len(Backend.reads) == reads + 1,
              f"a comment on the task's own pull request passes after one read whatever its body ({body} {status} {msg})")
    reads, sent = len(Backend.reads), len(Backend.api)
    for what, method, path, body in [
        ("a comment edited by PATCH", "PATCH", "/repos/o/r/issues/1/comments", {"body": "b"}),
        ("an assignment by PATCH", "PATCH", "/repos/o/r/issues/1/assignees", {"assignees": ["o"]}),
        ("number 0", "POST", "/repos/o/r/issues/0/comments", {"body": "b"}),
        ("a number past a GraphQL Int", "POST", "/repos/o/r/issues/9999999999/comments", {"body": "b"}),
        ("a repository off the slot's list", "POST", "/repos/x/pub/issues/7/comments", {"body": "b"}),
        ("a body that is no object", "POST", "/repos/o/r/issues/1/comments", ["b"]),
        ("a body that is no string", "POST", "/repos/o/r/issues/1/comments", {"body": 1}),
        ("no body", "POST", "/repos/o/r/issues/1/comments", {}),
    ]:
        status, msg = send(sock, method, path, body)
        refused += 1
        check(status == 403 and (len(Backend.reads), len(Backend.api)) == (reads, sent),
              f"a comment or assignment with {what} is refused, nothing read or sent upstream ({status} {msg})")
    manifest.rename(manifest.with_suffix(".gone"))
    status, msg = send(sock, "POST", "/repos/o/r/issues/1/comments", {"body": "b"})
    refused += 1
    check(status == 403 and (len(Backend.reads), len(Backend.api)) == (reads, sent),
          f"with no manifest (no task in the slot) no comment passes and nothing is read ({status} {msg})")
    manifest.with_suffix(".gone").rename(manifest)
    c = counts(prom, ISSUES)
    check(c[("pool1", "passed")] == passed and c[("pool1", "refused")] == refused and not any(counts(prom, PULLS).values()),
          f"comments and assignments count as issue writes, none as a pull request ({c})")
    for _ in range(21):
        status, msg = send(sock, "PATCH", "/repos/o/r/pulls/2", {"title": "t"})
        if "over 20 pull request reads" in msg:
            break
    reads = len(Backend.reads)
    for sub, body in [("comments", {"body": "b"}), ("assignees", {"assignees": ["o"]})]:
        status, again = send(sock, "POST", f"/repos/o/r/issues/1/{sub}", body)
        check(status == 403 and len(Backend.reads) == reads and len(Backend.api) == sent and "try again later" in again,
              f"{sub} share the slot's read limit with pull request edits: past it, one on its own pull request is "
              f"refused before reading, told to retry ({msg} {again})")


def labels(sock, port, manifest, prom):
    """A label addition, on a filter of its own (its own read budget) behind a third site: the number is read, a plain
    issue passes and a pull request only when it is the task's own; an authorizing label is refused before any read."""
    Backend.api.clear()
    passed = refused = 0
    shapes = [lambda names: {"labels": names}, lambda names: names]
    path = "/repos/o/r/issues/7/labels"
    for body in [shape(names) for shape in shapes for names in (["bug"], [{"name": "pool"}], [])] + ["bug"]:
        reads = len(Backend.reads)
        status, got = api(port, path, body)
        passed += 1
        check(status == 201 and Backend.api[-1] == (path, json.dumps(body).encode()) and len(Backend.reads) == reads + 1,
              f"POST {path} with {body!r} through the slot's site reaches the API as sent after one read ({status} {got})")
    for body in ({"labels": ["bug"]}, ["bug"]):
        own = "/repos/o/r/issues/1/labels"
        reads = len(Backend.reads)
        status, msg = send(sock, "POST", own, body)
        passed += 1
        check(status == 201 and Backend.api[-1] == (own, json.dumps(body).encode()) and len(Backend.reads) == reads + 1
              and Backend.reads[-1] == {"query": STATE_READ, "variables": {"owner": "o", "name": "r", "number": 1}},
              f"a label {body!r} on the task's own pull request reaches the API as sent, after one read with the "
              f"filter's own query ({status} {msg})")
        foreign = [("another task's pull request", 2), ("main's pull request", 3),
                   ("a fork's pull request from a branch of the task's name", 4), ("an unknown number", 99),
                   ("a plain issue in an answer that carries errors", 8)]
        for what, n in foreign if isinstance(body, dict) else foreign[:1]:
            reads, sent = len(Backend.reads), len(Backend.api)
            status, msg = send(sock, "POST", f"/repos/o/r/issues/{n}/labels", body)
            refused += 1
            check(status == 403 and msg == HIDDEN and len(Backend.reads) == reads + 1 and len(Backend.api) == sent,
                  f"a label {body!r} on {what} is refused with the fixed text after one read, and never reaches the "
                  f"API ({status} {msg})")
    reads, sent = len(Backend.reads), len(Backend.api)
    for what, path, body in [("an authorizing label on another task's pull request", "/repos/o/r/issues/2/labels",
                              ["approved"]),
                             ("number 0", "/repos/o/r/issues/0/labels", ["bug"]),
                             ("a number past a GraphQL Int", "/repos/o/r/issues/9999999999/labels", ["bug"]),
                             ("a repository off the slot's list", "/repos/x/pub/issues/7/labels", ["bug"])]:
        status, msg = send(sock, "POST", path, body)
        refused += 1
        check(status == 403 and (len(Backend.reads), len(Backend.api)) == (reads, sent)
              and ("approved" not in body or "only the owner applies" in msg),
              f"a label addition with {what} is refused, nothing read or sent upstream ({status} {msg})")
    manifest.rename(manifest.with_suffix(".gone"))
    status, msg = send(sock, "POST", "/repos/o/r/issues/1/labels", ["bug"])
    refused += 1
    check(status == 403 and (len(Backend.reads), len(Backend.api)) == (reads, sent),
          f"with no manifest (no task in the slot) no label is added and nothing is read ({status} {msg})")
    manifest.with_suffix(".gone").rename(manifest)
    c = counts(prom, ISSUES)
    check(c[("pool1", "passed")] == passed and c[("pool1", "refused")] == refused and not any(counts(prom, PULLS).values()),
          f"label additions count as issue writes, none as a pull request ({c})")
    for _ in range(21):
        status, msg = send(sock, "PATCH", "/repos/o/r/pulls/2", {"title": "t"})
        if "over 20 pull request reads" in msg:
            break
    reads = len(Backend.reads)
    status, again = send(sock, "POST", "/repos/o/r/issues/1/labels", ["bug"])
    check(status == 403 and len(Backend.reads) == reads and len(Backend.api) == sent and "try again later" in again,
          f"label additions share the slot's read limit: past it, one on its own pull request is refused before "
          f"reading, told to retry ({msg} {again})")


def receive(sock, slot, path, body):
    """A receive-pack request straight to a filter's socket: its status, content type and text."""
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request("POST", path, body=body, headers={"Content-Type": "application/x-git-receive-pack-request",
                                                   "X-Pool-Slot": slot})
    resp = conn.getresponse()
    out = resp.status, resp.getheader("Content-Type", ""), resp.read().decode(errors="replace")
    conn.close()
    return out


def repos(sock, prom):
    """A filter of its own whose slots file holds pool1 (o/r, o/s) and pool2 (o/t): a slot pushes only into a
    repository on its own list, another slot's list no help, refused before its body is read."""
    def pkt(task):
        upd = b"%s %s refs/heads/pool/%s\x00 report-status\n" % (b"0" * 40, b"1" * 40, task.encode())
        return b"%04x%s0000" % (len(upd) + 4, upd)

    zero = {(s, r): 0 for s in ("pool1", "pool2", "unknown") for r in ("passed", "refused")}
    for path in ["/o/r.git/git-receive-pack", "/o/r/git-receive-pack", "/O/R.git/git-receive-pack",
                 "/o/S/git-receive-pack"]:
        status, _, text = receive(sock, "pool1", path, pkt("t-1"))
        check(status != 403 and "not on this slot's list" not in text and Backend.received[-1] == path,
              f"pool1 pushing its own branch to its listed {path} passes to the push site ({status} {text!r})")
    check(counts(prom) == {**zero, ("pool1", "passed"): 4}, f"and counts 4 passed ({counts(prom)})")
    refused = {"pool1": 0, "pool2": 0}
    for slot, path, repo in [("pool1", "/o/t.git/git-receive-pack", "o/t"),
                             ("pool1", "/x/pub.git/git-receive-pack", "x/pub"),
                             ("pool2", "/o/r.git/git-receive-pack", "o/r"),
                             ("pool1", "/o/r.git.git/git-receive-pack", "o/r.git"),
                             ("pool1", "/o/rr.git/git-receive-pack", "o/rr"),
                             ("pool1", "/oo/r/git-receive-pack", "oo/r")]:
        for body in (b"", pkt("t-1" if slot == "pool1" else "t-9")):
            received = len(Backend.received)
            status, ctype, text = receive(sock, slot, path, body)
            refused[slot] += 1
            check(status == 403 and ctype == "text/plain" and len(Backend.received) == received
                  and text == f"push refused by the pool's ref filter: {repo}: a repository not on this slot's list\n",
                  f"{slot} pushing to {path} (body {len(body)} bytes), not on its list, is refused unforwarded "
                  f"({status} {ctype} {text!r})")
            c = counts(prom)
            check(c[(slot, "refused")] == refused[slot], f"and counts one more refused push for {slot} ({c})")
    status, _, text = receive(sock, "pool2", "/o/t.git/git-receive-pack", pkt("t-9"))
    check(status != 403 and Backend.received[-1] == "/o/t.git/git-receive-pack",
          f"pool2 pushing its own branch to its listed o/t passes to the push site ({status} {text!r})")
    status, _, text = receive(sock, "pool2", "/o/t.git/git-receive-pack", pkt("t-1"))
    check(status == 403 and "not on this slot's list" not in text and "refs/heads/pool/t-1" in text,
          f"and another task's branch there is refused for its ref, not its repository ({status} {text!r})")
    check(counts(prom) == {**zero, ("pool1", "passed"): 4, ("pool1", "refused"): 10, ("pool2", "passed"): 1,
                           ("pool2", "refused"): 3}
          and counts(prom, PULLS) == zero and counts(prom, ISSUES) == zero,
          f"every refusal counts as a refused push of its slot, none as a pull request or issue write ({counts(prom)})")


def retry(what, sock, prom):
    sent, reads = len(Backend.api), len(Backend.reads)
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request("POST", "/graphql", body=json.dumps({"query": READY, "variables": {"id": "PR_own"}}).encode(),
                 headers={"Content-Type": "application/json", "X-Pool-Slot": "pool1"})
    resp = conn.getresponse()
    got = resp.read().decode(errors="replace")
    conn.close()
    c = counts(prom, PULLS)
    check(resp.status == 403 and "try again later" in got and (len(Backend.api), len(Backend.reads)) == (sent, reads)
          and c[("pool1", "refused")] == 1 and c[("pool1", "passed")] == 0,
          f"{what}: pool1's ready mark of its own pull request is refused as a retry, never passed ({resp.status} {got} {c})")
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request("PATCH", "/repos/o/r/pulls/1", body=json.dumps({"title": "t"}).encode(),
                 headers={"Content-Type": "application/json", "X-Pool-Slot": "pool1"})
    resp = conn.getresponse()
    got = resp.read().decode(errors="replace")
    conn.close()
    c = counts(prom, PULLS)
    check(resp.status == 403 and "try again later" in got and (len(Backend.api), len(Backend.reads)) == (sent, reads)
          and c[("pool1", "refused")] == 2 and c[("pool1", "passed")] == 0,
          f"{what}: pool1's edit of its own pull request is refused as a retry, never passed ({resp.status} {got} {c})")
    for n, which in [(1, "its own pull request"), (7, "a plain issue")]:
        status, got = send(sock, "PATCH", f"/repos/o/r/issues/{n}", {"state": "closed"})
        check(status == 403 and "try again later" in got and (len(Backend.api), len(Backend.reads)) == (sent, reads),
              f"{what}: pool1's close of {which} through the issues API is refused as a retry, never passed ({status} {got})")
    for n, which in [(1, "its own pull request"), (7, "a plain issue")]:
        status, got = send(sock, "POST", f"/repos/o/r/issues/{n}/comments", {"body": "b"})
        check(status == 403 and "try again later" in got and (len(Backend.api), len(Backend.reads)) == (sent, reads),
              f"{what}: pool1's comment on {which} is refused as a retry, never passed ({status} {got})")
    c = counts(prom, ISSUES)
    check(c[("pool1", "refused")] == 4 and c[("pool1", "passed")] == 0,
          f"{what}: each counts as an issue write refused ({c})")


EDIT_READ = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { "
             "pullRequest(number: $number) { headRefName headRepository { nameWithOwner } repository { nameWithOwner } } } }")
STATE_READ = ("query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { "
              "issueOrPullRequest(number: $number) { __typename ... on PullRequest { headRefName "
              "headRepository { nameWithOwner } repository { nameWithOwner } } } } }")
RESOLVE = ("query($id: ID!) { node(id: $id) { ... on PullRequest { headRefName "
                   "headRepository { nameWithOwner } repository { nameWithOwner } } } }")


if __name__ == "__main__":
    main()
