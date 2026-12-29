#!/usr/bin/env python3
"""pkgs/exec-pool-push-filter with real git pushes: git -> Caddy (a slot site's receive-pack route, to the slot's own
socket of the filter) -> the filter -> Caddy's push socket -> git http-backend on a bare repository. A slot creates or
moves any `refs/heads/pool/*` branch (a large push too, chunked) and nothing else: main, a tag, `refs/pool-wip/*`, a
mixed push, any deletion, an unreadable body and a body that is not of git's own content type (what a web page may
post without a preflight) leave the remote as it was. The filter listens on one socket per slot and nowhere else, and
a header naming another slot that lists the same repository changes nothing.
A pull request it opens (`POST /repos/o/r/pulls`) reaches the API only from a `pool/` branch of that repository; an
edit (`PATCH .../pulls/<n>`) sets only its title and body. GraphQL is refused.
An issue write (open, label, comment, assign) and a pull request it opens reach the API only when no label they name
is `approved`, `needs-live`, `agent:*` or `stage:*`, in any of GitHub's label shapes and any case; `stage-1` passes.
An issue edit (`PATCH .../issues/<n>`) is refused: a guest adds labels and never replaces them or closes an issue.
A new issue's and a comment's body reaches the API signed, its last line `-- <slot id>`; one holding a line break other
than "\n", or a line shaped like that signature, is refused and counted as a marker.
A push into a repository not on the slot's own list is refused before its body is read.
A slot whose `branches` are pool, fix, feat, dash and docs (a host's own, acer-swift-host) pushes and opens pull
requests under those five alone; its comments are signed `-- acer-swift-host`, a line no slot may write itself, in any
case, with a letter of another script, with an invisible mark inside or inside markdown emphasis, and so is any
other host's (`-- msi-ms7758-host`); a line that only ends in `-host` (`--target-host`) passes.
Its textfile counts each passed and refused request by slot, the first refusal included.
Usage: test-exec-pool-push-filter.py FILTER   (caddy and git on PATH)"""

import http.client
import http.server
import json
import os
import pathlib
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

from gate_probe import check, finish

FILTER = os.path.abspath(sys.argv[1])
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
PUSHES, PULLS, ISSUES, MARKERS = ("exec_pool_push_filter_pushes_total", "exec_pool_push_filter_pulls_total",
                                  "exec_pool_push_filter_issues_total", "exec_pool_push_filter_markers_total")
JS = {"Content-Type": "application/json"}
SLOT, HOST = "acer-swift-dev1", "acer-swift-host"
HOST_BRANCHES = ["pool", "fix", "feat", "dash", "docs"]


def signed(body, slot=SLOT):
    """body's JSON as the filter forwards it: its text signed with slot."""
    text = (body.get("body") or "").rstrip("\n")
    return json.dumps({**body, "body": f"{text}\n\n-- {slot}" if text else f"-- {slot}"}).encode()


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True)


class Backend(http.server.BaseHTTPRequestHandler):
    """git http-backend as CGI over ROOT, the upstream GitHub stands for, and its REST and GraphQL API, which records
    each call it gets."""
    protocol_version = "HTTP/1.1"
    root = ""
    api = []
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

    def do_PATCH(self):
        self.rest(200)

    def rest(self, status):
        Backend.api.append((self.command, self.path, self.body()))
        out = b'{"number": 1}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        if self.path.startswith("/repos/") or self.path == "/graphql":
            self.rest(201)
        else:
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


def raw(sock, body, headers=None, path="/o/r.git/git-receive-pack", method="POST"):
    """A request straight to a slot's socket of the filter, the way Caddy would send it."""
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    sent = {"Content-Type": "application/x-git-receive-pack-request", **(headers or {})}
    conn.request(method, path, body=body, headers={h: v for h, v in sent.items() if v is not None})
    status = conn.getresponse().status
    conn.close()
    return status



def site(port, sock, backend_port):
    return f"""http://127.0.0.1:{port} {{
  @receive path_regexp (?i)git-receive-pack
  handle @receive {{
    reverse_proxy unix/{sock} {{
      flush_interval -1
    }}
  }}
  @api {{
    path_regexp (?i)^/repos/(?i:o/r)/(pulls|issues)(/[0-9]+(/(labels|comments|assignees))?)?/?$
    method POST PATCH
  }}
  handle @api {{
    reverse_proxy unix/{sock}
  }}
  @graphql {{
    path /graphql
    method POST
  }}
  handle @graphql {{
    reverse_proxy unix/{sock}
  }}
  handle {{
    reverse_proxy 127.0.0.1:{backend_port}
  }}
}}
"""


def start(listen, up, slots, prom):
    """The filter listening in the new directory listen, one socket per slot of slots."""
    listen.mkdir()
    return subprocess.Popen([FILTER, str(listen), up, str(slots), str(prom)], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)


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

        (d / "slots.json").write_text(json.dumps({SLOT: {"repos": ["O/R", "o/s"], "branches": ["pool"]}}))
        (d / "slots2.json").write_text(json.dumps({SLOT: {"repos": ["O/R", "o/s"], "branches": ["pool"]},
                                                   HOST: {"repos": ["o/t", "o/s"], "branches": HOST_BRANCHES}}))
        fsock, push, down = str(d / "filter" / f"{SLOT}.sock"), str(d / "push.sock"), str(d / "down.sock")
        port = free_port()
        (d / "Caddyfile").write_text("{\n  admin off\n  auto_https off\n}\n" + site(port, fsock, backend.server_port) + f"""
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
        filt = start(d / "filter", push, d / "slots.json", prom)
        broken = [(what, str(d / f"b{n}" / f"{SLOT}.sock"), d / f"b{n}.prom", start(d / f"b{n}", up, d / "slots.json",
                                                                                 d / f"b{n}.prom"))
                  for n, (what, up) in enumerate([("a 502 upstream", down), ("no upstream", str(d / "nothing.sock"))])]
        rsocks, rprom = {s: str(d / "two" / f"{s}.sock") for s in (SLOT, HOST)}, d / "repos.prom"
        two = start(d / "two", push, d / "slots2.json", rprom)
        try:
            wait_for(lambda: socket.create_connection(("127.0.0.1", port), 0.2).close(), "caddy", caddy)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(push), "caddy's push socket", caddy)
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(fsock), "the filter", filt)
            run(d, f"http://127.0.0.1:{port}/o/r.git", bare, fsock, prom)
            pulls(port, fsock, prom)
            issues(port, fsock, prom)
            signatures(port, prom)
            graphql(port, prom)
            for what, sock, bprom, proc in broken:
                wait_for(lambda sock=sock: socket.socket(socket.AF_UNIX).connect(sock), what, proc)
                upstream_down(what, sock, bprom)
            for sock in rsocks.values():
                wait_for(lambda sock=sock: socket.socket(socket.AF_UNIX).connect(sock), "the two-slot filter", two)
            listening = {p.name: stat.S_IMODE(p.stat().st_mode) for p in [*(d / "filter").iterdir(), *(d / "two").iterdir()]}
            check(listening == {f"{SLOT}.sock": 0o700, f"{HOST}.sock": 0o700} and len(list((d / "two").iterdir())) == 2,
                  f"the filter listens on one socket per slot, its user's alone, and on nothing else ({listening})")
            repos(rsocks, rprom)
            host(rsocks, rprom)
        finally:
            for *_, proc in [*broken, (two,)]:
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
    check(listed == [PUSHES, PULLS, ISSUES, MARKERS], f"--list names the textfile's metrics ({listed})")
    finish()


def counts(prom, metric=PUSHES):
    """The textfile's series of metric as {(slot, result): value}."""
    out = {}
    for line in prom.read_text().splitlines():
        if line.startswith(metric + "{"):
            labels, value = line.split("{", 1)[1].split("} ")
            kv = dict(p.split("=", 1) for p in labels.split(","))
            out[(kv["slot"].strip('"'), kv["result"].strip('"'))] = int(value)
    return out


def pkt(*updates, zero_new=False):
    lines = b""
    for i, ref in enumerate(updates):
        new = b"0" * 40 if zero_new else b"1" * 40
        upd = b"%s %s %s%s\n" % (b"0" * 40 if not zero_new else b"1" * 40, new, ref.encode(),
                                 b"\x00 report-status" if i == 0 else b"")
        lines += b"%04x%s" % (len(upd) + 4, upd)
    return lines + b"0000"


def run(d, url, bare, fsock, prom):
    zero = {(SLOT, r): 0 for r in ("passed", "refused")}
    check(counts(prom) == zero and counts(prom, PULLS) == zero and counts(prom, ISSUES) == zero
          and oct(prom.stat().st_mode & 0o777) == "0o644",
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
    check(ok.returncode == 0 and refs() == ["refs/heads/pool/t-1"], f"a pool branch is pushed ({ok.stderr.strip()})")
    for ref in ("refs/heads/pool/t-2", "refs/heads/pool/x/y"):
        ok = push(f"HEAD:{ref}")
        check(ok.returncode == 0 and ref in refs(), f"(a) any branch under refs/heads/pool/ is pushed: {ref} ({ok.stderr.strip()})")
    before = refs()
    bad = push("HEAD:refs/heads/main")
    c = counts(prom)
    check(bad.returncode != 0 and refs() == before and c[("acer-swift-dev1", "refused")] == 1 and c[("acer-swift-dev1", "passed")] == 3,
          f"one refused push to main counts 1 refused beside the 3 passed ({c})")
    for what, spec in [
        ("main", ["HEAD:refs/heads/main"]),
        ("a tag", ["HEAD:refs/tags/v1"]),
        ("a snapshot ref outside refs/heads/pool/", ["HEAD:refs/pool-wip/t-1"]),
        ("a branch named like a pool one", ["HEAD:refs/heads/poolx/t-1"]),
        ("a pool branch beside main", ["HEAD:refs/heads/pool/t-3", "HEAD:refs/heads/main"]),
        ("(b) a pool branch deleted", [":refs/heads/pool/t-2"]),
        ("(b) a pool branch deleted beside a pool push", ["HEAD:refs/heads/pool/t-3", ":refs/heads/pool/x/y"]),
    ]:
        if what == "a pool branch beside main":
            (work / "f").write_text("two\n")
            git("commit", "-qam", "two", cwd=work)
        bad = push(*spec)
        check(bad.returncode != 0 and refs() == before, f"{what} is refused and the remote is untouched ({refs()})")
    check(raw(fsock, pkt("refs/heads/pool/t-1", zero_new=True)) == 403,
          "(b) a deletion's ref update, sent straight to the filter, is refused")
    for ref in ("refs/heads/pool/../../tags/v1", "refs/heads/pool/a..b", "refs/heads/pool/.x", "refs/heads/pool/x/.y",
                "refs/heads/pool//x", "refs/heads/pool/x/", "refs/heads/pool/x.lock", "refs/heads/pool/x.",
                "refs/heads/pool/x\x01y", "refs/heads/pool/x\ty"):
        check(raw(fsock, pkt(ref)) == 403, f"a ref name git refuses, {ref!r}, is refused by the filter too")
    check(raw(fsock, pkt("refs/heads/pool/x.y/z-1_2")) != 403, "a dotted, nested pool ref name still passes")

    # past http.postBuffer: git probes, then sends the pack chunked
    (work / "big").write_bytes(os.urandom(3 << 20))
    git("add", "big", cwd=work)
    git("commit", "-qm", "big", cwd=work)
    ok = push("HEAD:refs/heads/pool/t-1")
    head = git("rev-parse", "HEAD", cwd=work).stdout.strip()
    landed = git("rev-parse", "refs/heads/pool/t-1", cwd=bare).stdout.strip()
    check(ok.returncode == 0 and landed == head, f"a large push to a pool branch lands ({ok.stderr.strip()[-200:]})")

    shallow = b"shallow %s\n" % (b"2" * 40)
    check(raw(fsock, b"%04x%s" % (len(shallow) + 4, shallow) + pkt("refs/heads/pool/t-1")) != 403,
          "a shallow clone's push, its capabilities after the shallow line, passes the filter")
    good, received = pkt("refs/heads/pool/t-1"), len(Backend.received)
    types = ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", "application/x-git-upload-pack-request",
             "application/x-git-receive-pack-request; charset=utf-8", None)
    check([raw(fsock, good, {"Content-Type": t}) for t in types] == [403] * len(types) and len(Backend.received) == received,
          "a pool push whose Content-Type is not exactly git's own for a receive-pack, the three a web page may post "
          "without a preflight and none at all among them, is refused unforwarded")
    check(raw(fsock, b"zzzz") == 403 and raw(fsock, good[:10]) == 403
          and raw(fsock, good, {"Content-Encoding": "gzip"}) == 403,
          "a body that is no pkt-line, a cut one and a compressed one are refused")
    c = counts(prom)
    check(c == {(SLOT, "passed"): 7, (SLOT, "refused"): 28}, f"every request counts under its socket's slot ({c})")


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


def pulls(port, fsock, prom):
    Backend.api.clear()
    pr = {"head": "pool/t-1", "base": "main", "title": "t", "body": "b"}
    pushes = counts(prom)
    status, got = api(port, "/repos/o/r/pulls", pr)
    check(status == 201 and Backend.api == [("POST", "/repos/o/r/pulls", json.dumps(pr).encode())],
          f"a pull request from a pool branch reaches the API as sent ({status} {got} {Backend.api})")
    status, _ = api(port, "/repos/O/r/pulls/", {**pr, "head": "o:pool/other", "head_repo": "r"})
    check(status == 201 and len(Backend.api) == 2, f"and from any pool branch, named with the repository's owner ({status})")
    status, _ = api(port, "/repos/o/r/pulls", {**pr, "head_repo": "o/r"}, chunked=True)
    check(status == 201 and len(Backend.api) == 3 and json.loads(Backend.api[-1][2])["head_repo"] == "o/r",
          f"and sent chunked, its repository named in full ({status})")
    for edit in ({"title": "t2", "body": "b2"}, {"body": "x"}):
        status, _ = api(port, "/repos/o/r/pulls/5", edit, method="PATCH")
        check(status == 200 and Backend.api[-1] == ("PATCH", "/repos/o/r/pulls/5", json.dumps(edit).encode()),
              f"an edit of a pull request's {sorted(edit)} passes, as a PATCH, as sent, unsigned ({status})")
    sent = len(Backend.api)
    for edit in ({"state": "closed"}, {"base": "x"}, {"title": "t", "state": "closed"}, {}, {"title": 1}, ["body"]):
        status, got = api(port, "/repos/o/r/pulls/5", edit, method="PATCH")
        check(status == 403 and len(Backend.api) == sent and "edits only its title and body" in got.get("message", ""),
              f"a pull request edit {edit} is refused and never reaches the API ({status} {got})")
    for what, body in [
        ("main", {**pr, "head": "main"}),
        ("a branch named like a pool one", {**pr, "head": "poolx/t-1"}),
        ("a fork's branch of that name", {**pr, "head": "other:pool/t-1"}),
        ("another repository's branch", {**pr, "head_repo": "elsewhere"}),
        ("another repository's branch named in full", {**pr, "head_repo": "o/elsewhere"}),
        ("no head", {"base": "main", "title": "t"}),
        ("a head given twice", b'{"head": "pool/t-1", "head": "main", "base": "main"}'),
        ("a head given twice, one escaped", b'{"head": "pool/t-1", "h\\u0065ad": "main"}'),
        ("a body that is no JSON object", b'["pool/t-1"]'),
        ("a body that is no JSON", b"head=pool/t-1"),
        ("an issue turned into one", {**pr, "issue": 7}),
        ("a body over 1 MiB", {**pr, "body": "x" * (1 << 20)}),
        ("a form body", (b"head=pool/t-1", {"Content-Type": "application/x-www-form-urlencoded"})),
        ("a compressed body", (json.dumps(pr).encode(), {"Content-Encoding": "gzip"})),
    ]:
        body, headers = body if isinstance(body, tuple) else (body, {})
        status, got = api(port, "/repos/o/r/pulls", body, headers)
        check(status == 403 and len(Backend.api) == sent and "refused by the pool's filter" in got.get("message", ""),
              f"a pull request from {what} is refused with a message, and never reaches the API ({status} {got})")
    body = json.dumps(pr).encode()
    for what, args in [("a query", (body, JS, "/repos/o/r/pulls?x=1")),
                       ("a POST to a number", (body, JS, "/repos/o/r/pulls/1")),
                       ("a PATCH of the list", (body, JS, "/repos/o/r/pulls", "PATCH")),
                       ("a merge", (body, JS, "/repos/o/r/pulls/1/merge", "PUT")),
                       ("a DELETE", (body, JS, "/repos/o/r/pulls/1", "DELETE")),
                       ("number 0", (body, JS, "/repos/o/r/pulls/0", "PATCH"))]:
        check(raw(fsock, *args) == 403 and len(Backend.api) == sent, f"a pull request write by {what} is refused")
    c = counts(prom, PULLS)
    check(c == {(SLOT, "passed"): 5, (SLOT, "refused"): 26}
          and counts(prom) == pushes, f"pull requests count apart from pushes ({c} {counts(prom)})")


def issues(port, fsock, prom):
    """(c) Every route that sets a label: an authorizing one never reaches the API, in any shape."""
    Backend.api.clear()
    before = counts(prom, ISSUES)
    routes = [("POST", "/repos/o/r/issues", lambda labels: {"title": "t", "body": "b", "labels": labels}),
              ("POST", "/repos/o/r/issues/7/labels", lambda labels: {"labels": labels}),
              ("POST", "/repos/o/r/issues/7/labels", lambda labels: labels)]
    patch = ("PATCH", "/repos/o/r/issues/7", lambda labels: {"labels": labels})
    passed = 0
    for method, path, body in routes:
        for labels in (["bug"], [{"name": "pool"}], ["stage-1"], []):
            status, got = api(port, path, body(labels), method=method)
            passed += 1
            want = signed(body(labels)) if path == "/repos/o/r/issues" else json.dumps(body(labels)).encode()
            check(status in (200, 201) and Backend.api[-1] == (method, path, want),
                  f"{method} {path} with labels {labels} reaches the API as sent, a new issue signed ({status} {got})")
    for what, method, path, body in [
        ("an issue without labels", "POST", "/repos/O/R/issues/", {"title": "t", "body": "labels: approved"}),
        ("a comment", "POST", "/repos/o/r/issues/7/comments", {"body": "approved"}),
        ("an assignment", "POST", "/repos/o/r/issues/7/assignees", {"assignees": ["o"]}),
    ]:
        status, got = api(port, path, body, method=method)
        passed += 1
        check(status in (200, 201) and Backend.api[-1][1] == path, f"{what} reaches the API unread ({status} {got})")
    sent = len(Backend.api)
    refused = 0
    for label in ("approved", "needs-live", "agent:pi-ready", "agent:pool-running", "stage:1", "stage:2", "stage:4", "stage:9"):
        for shape, labels in [("by name", [label]), ("as an object", [{"name": label}]), ("in other case", [label.upper()]),
                              ("padded", [f" {label} "]), ("beside another", ["bug", label]),
                              ("with a zero-width space", [label[:3] + "\u200b" + label[3:]]),
                              ("in fullwidth letters", ["".join(chr(ord(ch) + 0xfee0) for ch in label)]),
                              ("with a combining mark", [label + "\u0301"])]:
            for method, path, body in [*routes, patch]:
                status, got = api(port, path, body(labels), method=method)
                refused += 1
                check(status == 403 and len(Backend.api) == sent and "issue refused by the pool's filter" in got.get("message", ""),
                      f"(c) {method} {path} adding {label} {shape} is refused with a message, never reaching the API ({status} {got})")
        status, got = api(port, "/repos/o/r/issues/7/labels", label)
        refused += 1
        check(status == 403 and len(Backend.api) == sent, f"(c) {label} as a bare string body is refused ({status} {got})")
        status, got = api(port, "/repos/o/r/pulls/3", {"title": "t", "labels": [label]}, method="PATCH")
        check(status == 403 and len(Backend.api) == sent, f"(c) a pull request edit naming {label} is refused ({status} {got})")
        status, got = api(port, "/repos/o/r/pulls", {"head": "pool/t-1", "base": "main", "title": "t", "labels": [label]})
        check(status == 403 and len(Backend.api) == sent, f"(c) a pull request opened with {label} is refused ({status} {got})")
    for what, method, path, body in [
        ("an issue edit", "PATCH", "/repos/o/r/issues/7", {"title": "t", "body": "b"}),
        ("labels replaced by PATCH", "PATCH", "/repos/o/r/issues/7", {"labels": ["bug"]}),
        ("no labels left by PATCH", "PATCH", "/repos/o/r/issues/7", {"labels": []}),
        ("an issue or pull request closed", "PATCH", "/repos/o/r/issues/7", {"state": "closed"}),
        ("a closed issue reopened", "PATCH", "/repos/o/r/issues/7", {"title": "t", "state": "open"}),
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
        ("a comment with no string body", "POST", "/repos/o/r/issues/7/comments", {"body": 1}),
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
    check(raw(fsock, json.dumps(["bug"]).encode(), JS, "/repos/o/r/issues/7/labels?x=1") == 403
          and len(Backend.api) == sent, "an issue write with a query is refused")
    c = counts(prom, ISSUES)
    check(c[("acer-swift-dev1", "passed")] - before[("acer-swift-dev1", "passed")] == passed
          and c[("acer-swift-dev1", "refused")] - before[("acer-swift-dev1", "refused")] == refused + 1,
          f"issue writes count apart from pull requests and pushes ({c})")


def signatures(port, prom):
    """A new issue's and a comment's body reaches the API signed with the slot; a forged signature never does."""
    Backend.api.clear()
    before, marked = counts(prom, ISSUES), counts(prom, MARKERS)
    path = "/repos/o/r/issues/5/comments"
    sha = "0123456789abcdef0123456789abcdef01234567"
    done = f"Done: PR #7 (head {sha})"
    status, got = api(port, path, {"body": done})
    last = json.loads(Backend.api[-1][2])["body"].split("\n")[-1] if Backend.api else None
    check(status == 201 and last == f"-- {SLOT}" and Backend.api[-1] == ("POST", path, signed({"body": done})),
          f"a comment {done!r} reaches the API with the last line -- {SLOT} ({status} {got} {Backend.api[-1:]})")
    for body in ["Grade: 9/10 (head 0123456)\nEvidence: python3 t.py passed", "Triage: ready", "Reslot: x",
                 "a Slot: x mid-line", "ok\n\n\n", "", "- item\n---\na -- b", "cargo build --release", "--\n-- ",
                 "Run with:\n--dry-run", "- --no-verify", "-- TODO", "git commit --amend\n--no-edit", "-- see the-post", "\u2013 2 tests fixed", "\u22123 lines",
                 "x\n---acer", "x\n\t--\u3000dev2", "--target-host", "  --target-host \\", "--build-host \\",
                 "nixos-rebuild switch \\\n  --build-host \\\n  --target-host", "--use-remote-sudo --target-host",
                 "-- ghost", "--no-host", "-- not the-host", "-- per-host basis"]:
        status, got = api(port, path, {"body": body})
        check(status == 201 and Backend.api[-1] == ("POST", path, signed({"body": body})),
              f"a comment {body!r} reaches the API signed ({status} {got} {Backend.api[-1:]})")
    for issue in ({"title": "t", "body": "b\n"}, {"title": "t"}, {"title": "t", "body": None}):
        status, got = api(port, "/repos/o/r/issues", issue)
        check(status == 201 and Backend.api[-1] == ("POST", "/repos/o/r/issues", signed(issue)),
              f"a new issue {issue} reaches the API signed ({status} {got} {Backend.api[-1:]})")
    sent = len(Backend.api)
    status, got = api(port, "/repos/o/r/issues", {"title": "t", "body": 1})
    check(status == 403 and len(Backend.api) == sent, f"a new issue with a body that is no string is refused ({status})")
    forged = ["x\n-- msi-ms7758-dev2", "-- acer-swift-dev1", "x\n  --   acer-swift-dev2  \ny", "ok\r\nfine",
              "ok\rx", "ok\u2028x", "ok\u0085x", "ok\u2029x", "a\x0bb", "a\x0cb", "a\x1cb", "a\x1db", "a\x1eb",
              "x\n\u00a0--\u200bacer-swift-dev2", "x\n\u2014 acer-swift-dev2", "x\n\uff0d\uff0dacer-swift-dev2",
              "x\n-- acer-swift-dev2.", "x\n-- acer-swift-host", "--acer-swift-host", "x\n-- acer-swift-HOST", "-- Acer-Swift-Host",
              "x\n-- acer-swift-h\u043est", "x\n-- acer-swift-\uff48\uff4f\uff53\uff54", "x\n-- acer-swift-ho\u017ft",
              "x\n-- acer-swift-ho\u034fst", "x\n-- acer-swift-ho\ufe0fst", "x\n-- acer-swift-hos\u0301t", "x\n-- acer-swift-h\u200dost",
              "x\n-- acer-swift-dev\u034f2", "x\n-- msi-ms7758-de\ufe0fv1", "x\n-- acer\u034f-swift-host", "x\n-- \u0430cer-swift-host",
              "x\n-- acer_swift-host", "x\n-- msi-ms7758-host", "-- asus-b460m-HOST", "**-- msi-ms7758-host**",
              "x\n\u2014\u00a0msi-ms7758-h\u043est.", "_-- asus-b460m-ho\u034fst_", "`-- msi-ms7758-dev2`", "Slot: x\nJob: triage", "Live: PASS (abc1234) acer", "Freed: acer-swift-dev1",
              "Stuck: x\nUnit: u", "Held: 2 claims ended with no result", "Unparsed: x", "Timeout: x",
              "Done: PR #7\nSlot: x\nJob: review", "  Slot: x\nJob: fix", "Live:\tPASS (abc1234) acer"]
    for body in forged:
        status, got = api(port, path, {"body": body})
        check(status == 403 and len(Backend.api) == sent and "signature" in got.get("message", ""),
              f"a comment {body!r} is refused with a message and never reaches the API ({status} {got})")
    status, got = api(port, "/repos/o/r/issues", {"title": "t", "body": "x\n-- msi-ms7758-dev2"})
    check(status == 403 and len(Backend.api) == sent and "signature" in got.get("message", ""),
          f"a new issue with a forged signature is refused ({status} {got})")
    c, m = counts(prom, ISSUES), counts(prom, MARKERS)
    check(c[(SLOT, "refused")] - before[(SLOT, "refused")] == len(forged) + 2
          and m[(SLOT, "refused")] - marked.get((SLOT, "refused"), 0) == len(forged) + 1
          and m[(SLOT, "passed")] == 0, f"refused forged signatures are counted as markers too ({m})")


def graphql(port, prom):
    Backend.api.clear()
    before = counts(prom, PULLS)
    ready = "mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { isDraft } } }"
    for body in ({"query": ready, "variables": {"id": "PR_own"}}, {"query": "mutation { mergePullRequest }"}):
        status, got = api(port, "/graphql", body)
        check(status == 403 and Backend.api == [] and "pull request refused by the pool's filter" in got.get("message", ""),
              f"GraphQL is refused and never reaches the API ({status} {got})")
    c = counts(prom, PULLS)
    check(c[("acer-swift-dev1", "refused")] - before[("acer-swift-dev1", "refused")] == 2, f"and counts as a refused pull request write ({c})")


def send(sock, method, path, body):
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request(method, path, body=json.dumps(body).encode(), headers=JS)
    resp = conn.getresponse()
    out = resp.status, resp.read().decode(errors="replace")
    conn.close()
    return out


def upstream_down(what, sock, prom):
    sent = len(Backend.api)
    for method, path, body in [("POST", "/repos/o/r/issues/7/comments", {"body": "b"}),
                               ("PATCH", "/repos/o/r/pulls/1", {"title": "t"})]:
        status, got = send(sock, method, path, body)
        check(status == 502 and len(Backend.api) == sent, f"{what}: {method} {path} is a 502, nothing sent ({status} {got})")
    check(raw(sock, pkt("refs/heads/pool/t-1")) == 502, f"{what}: a pool push is a 502")
    check(counts(prom, ISSUES)[("acer-swift-dev1", "passed")] == 1 and counts(prom, PULLS)[("acer-swift-dev1", "passed")] == 1,
          f"{what}: each counts as passed the filter ({counts(prom, ISSUES)})")


def receive(sock, path, body):
    """A receive-pack request straight to a slot's socket of a filter: its status, content type and text."""
    conn = http.client.HTTPConnection("localhost", timeout=10)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(sock)
    conn.request("POST", path, body=body, headers={"Content-Type": "application/x-git-receive-pack-request"})
    resp = conn.getresponse()
    out = resp.status, resp.getheader("Content-Type", ""), resp.read().decode(errors="replace")
    conn.close()
    return out


def repos(socks, prom):
    """A filter of its own whose slots file holds acer-swift-dev1 (o/r, o/s) and acer-swift-host (o/t, o/s): a slot pushes
    only into a repository on its own list, another slot's list no help, refused before its body is read."""
    zero = {(s, r): 0 for s in socks for r in ("passed", "refused")}
    for path in ["/o/r.git/git-receive-pack", "/o/r/git-receive-pack", "/O/R.git/git-receive-pack",
                 "/o/S/git-receive-pack"]:
        status, _, text = receive(socks[SLOT], path, pkt("refs/heads/pool/t-1"))
        check(status != 403 and "not on this slot's list" not in text and Backend.received[-1] == path,
              f"{SLOT} pushing a pool branch to its listed {path} passes to the push site ({status} {text!r})")
    check(counts(prom) == {**zero, (SLOT, "passed"): 4}, f"and counts 4 passed ({counts(prom)})")
    refused = dict.fromkeys(socks, 0)
    for slot, path, repo in [(SLOT, "/o/t.git/git-receive-pack", "o/t"),
                             (SLOT, "/x/pub.git/git-receive-pack", "x/pub"),
                             (HOST, "/o/r.git/git-receive-pack", "o/r"),
                             (SLOT, "/o/r.git.git/git-receive-pack", "o/r.git"),
                             (SLOT, "/o/rr.git/git-receive-pack", "o/rr"),
                             (SLOT, "/oo/r/git-receive-pack", "oo/r")]:
        for body in (b"", pkt("refs/heads/pool/t-1")):
            received = len(Backend.received)
            status, ctype, text = receive(socks[slot], path, body)
            refused[slot] += 1
            check(status == 403 and ctype == "text/plain" and len(Backend.received) == received
                  and text == f"push refused by the pool's ref filter: {repo}: a repository not on this slot's list\n",
                  f"{slot} pushing to {path} (body {len(body)} bytes), not on its list, is refused unforwarded "
                  f"({status} {ctype} {text!r})")
            c = counts(prom)
            check(c[(slot, "refused")] == refused[slot], f"and counts one more refused push for {slot} ({c})")
    status, _, text = receive(socks[HOST], "/o/t.git/git-receive-pack", pkt("refs/heads/pool/t-1"))
    check(status != 403 and Backend.received[-1] == "/o/t.git/git-receive-pack",
          f"{HOST} pushing any pool branch to its listed o/t passes to the push site ({status} {text!r})")
    status, _, text = receive(socks[HOST], "/o/t.git/git-receive-pack", pkt("refs/heads/main"))
    check(status == 403 and "not on this slot's list" not in text and "refs/heads/main" in text,
          f"and main there is refused for its ref, not its repository ({status} {text!r})")
    check(counts(prom) == {**zero, (SLOT, "passed"): 4, (SLOT, "refused"): 10, (HOST, "passed"): 1, (HOST, "refused"): 3}
          and counts(prom, PULLS) == zero and counts(prom, ISSUES) == zero,
          f"every refusal counts as a refused push of its slot, none as a pull request or issue write ({counts(prom)})")


def host(socks, prom):
    """acer-swift-host, whose branches are pool, fix, feat, dash and docs, beside acer-swift-dev1, whose are pool: each
    pushes and opens pull requests under its own prefixes alone."""
    push, pulls = "/o/t.git/git-receive-pack", "/repos/o/t/pulls"
    for top in HOST_BRANCHES:
        status, _, text = receive(socks[HOST], push, pkt(f"refs/heads/{top}/x-1"))
        check(status != 403 and Backend.received[-1] == push, f"{HOST} pushes refs/heads/{top}/x-1 ({status} {text!r})")
    both = "/o/s.git/git-receive-pack"
    status, _, text = receive(socks[HOST], both, pkt("refs/heads/feat/x-1"))
    check(status != 403 and Backend.received[-1] == both, f"{HOST} pushes refs/heads/feat/x-1 to o/s, which both slots list ({status} {text!r})")
    received = len(Backend.received)
    status = raw(socks[SLOT], pkt("refs/heads/feat/x-1"), {"X-Pool-Slot": HOST}, both)
    check(status == 403 and len(Backend.received) == received,
          f"the same push on {SLOT}'s socket, with a header naming {HOST}, is refused unforwarded: the socket is the slot ({status})")
    for what, body in [("main", pkt("refs/heads/main")), ("a tag", pkt("refs/tags/v1")), ("a tag named like a branch", pkt("refs/tags/feat/x")),
                       ("a prefix off its list", pkt("refs/heads/feature/x")), ("a prefix with no branch under it", pkt("refs/heads/feat")),
                       ("a prefix in other case", pkt("refs/heads/Feat/x")), ("a branch of its list beside main", pkt("refs/heads/feat/x", "refs/heads/main")),
                       ("a deletion under its list", pkt("refs/heads/feat/x", zero_new=True)), ("a dot segment under its list", pkt("refs/heads/docs/../main"))]:
        status, _, text = receive(socks[HOST], push, body)
        check(status == 403 and len(Backend.received) == received, f"{HOST} pushing {what} is refused unforwarded ({status} {text!r})")
    for top in HOST_BRANCHES[1:]:
        status, _, text = receive(socks[SLOT], "/o/r.git/git-receive-pack", pkt(f"refs/heads/{top}/x-1"))
        check(status == 403 and len(Backend.received) == received and f"refs/heads/{top}/x" in text,
              f"{SLOT}, a pool slot, pushing refs/heads/{top}/x-1 is refused ({status} {text!r})")
    sent = len(Backend.api)
    pr = {"base": "main", "title": "t", "draft": True}
    for top in HOST_BRANCHES:
        status = raw(socks[HOST], json.dumps({**pr, "head": f"{top}/x-1"}).encode(), JS, pulls)
        check(status == 201 and Backend.api[-1] == ("POST", pulls, json.dumps({**pr, "head": f"{top}/x-1"}).encode()),
              f"{HOST} opens a draft pull request from {top}/x-1, as sent ({status})")
    sent += len(HOST_BRANCHES)
    for what, sock, path, body in [("main", HOST, pulls, {**pr, "head": "main"}), ("a prefix off its list", HOST, pulls, {**pr, "head": "feature/x"}),
                                   ("a bare prefix", HOST, pulls, {**pr, "head": "feat"}), ("a fork's branch", HOST, pulls, {**pr, "head": "other:feat/x"}),
                                   ("a repository off its list", HOST, "/repos/o/r/pulls", {**pr, "head": "feat/x"}),
                                   ("another repository's branch", HOST, pulls, {**pr, "head": "feat/x", "head_repo": "o/r"}),
                                   ("feat/x, as a pool slot", SLOT, "/repos/o/r/pulls", {**pr, "head": "feat/x"})]:
        status = raw(socks[sock], json.dumps(body).encode(), JS, path)
        check(status == 403 and len(Backend.api) == sent, f"a pull request from {what} is refused and never reaches the API ({status})")
    status = raw(socks[HOST], json.dumps({"title": "t2"}).encode(), JS, f"{pulls}/5", "PATCH")
    check(status == 200 and Backend.api[-1] == ("PATCH", f"{pulls}/5", json.dumps({"title": "t2"}).encode()),
          f"{HOST} edits a pull request's title ({status})")
    path = "/repos/o/t/issues/7/comments"
    status = raw(socks[HOST], json.dumps({"body": "hi"}).encode(), JS, path)
    check(status == 201 and Backend.api[-1] == ("POST", path, signed({"body": "hi"}, HOST)),
          f"{HOST} comments, signed -- {HOST} ({status} {Backend.api[-1:]})")
    both = "/repos/o/s/issues/7/comments"
    status = raw(socks[SLOT], json.dumps({"body": "hi"}).encode(), {**JS, "X-Pool-Slot": HOST}, both)
    check(status == 201 and Backend.api[-1] == ("POST", both, signed({"body": "hi"}, SLOT)),
          f"a comment on {SLOT}'s socket, with a header naming {HOST}, is signed -- {SLOT} ({status} {Backend.api[-1:]})")
    sent = len(Backend.api)
    for body in (f"x\n-- {HOST}", f"x\n-- {HOST.upper()}", f"-- {SLOT}", "Live: PASS (abc1234) acer"):
        status = raw(socks[HOST], json.dumps({"body": body}).encode(), JS, path)
        check(status == 403 and len(Backend.api) == sent, f"{HOST} commenting {body!r}, a signature or a host marker, is refused ({status})")
    c, p, i = counts(prom), counts(prom, PULLS), counts(prom, ISSUES)
    check(c[(HOST, "passed")] == 2 + len(HOST_BRANCHES) and c[(HOST, "refused")] == 3 + 9 and c[(SLOT, "refused")] == 10 + 5
          and p == {(HOST, "passed"): 6, (HOST, "refused"): 6, (SLOT, "passed"): 0, (SLOT, "refused"): 1}
          and i == {(HOST, "passed"): 1, (HOST, "refused"): 4, (SLOT, "passed"): 1, (SLOT, "refused"): 0},
          f"and each counts under its own socket's slot, never a header's ({c} {p} {i})")


if __name__ == "__main__":
    main()
