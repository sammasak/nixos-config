#!/usr/bin/env python3
"""pkgs/exec-pool-push-filter with real git pushes: git -> Caddy (a slot site's receive-pack route, X-Pool-Slot set)
-> the filter -> Caddy's push socket -> git http-backend on a bare repository. A slot creates or moves any
`refs/heads/pool/*` branch (a large push too, chunked) and nothing else: main, a tag, `refs/pool-wip/*`, a mixed push,
any deletion, an unknown slot and an unreadable body leave the remote as it was.
A pull request it opens (`POST /repos/o/r/pulls`) reaches the API only from a `pool/` branch of that repository; an
edit (`PATCH .../pulls/<n>`) sets only its title and body. GraphQL is refused.
An issue write (open, label, comment, assign) reaches the API only when no label it names is `approved`,
`needs-live` or `agent:*`, in any of GitHub's label shapes and any case. An issue edit (`PATCH .../issues/<n>`) is
refused: a guest adds labels and never replaces them or closes an issue.
A new issue's and a comment's body reaches the API signed, its last line `-- <slot id>`; one holding a line break other
than "\n", or a line shaped like that signature, is refused and counted as a marker.
A push into a repository not on the slot's own list is refused before its body is read.
A fleet key (msi-ms7758, "fleet": true) admits its host's slot ids `msi-ms7758-dev<N>` only, counted under the key.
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
PUSHES, PULLS, ISSUES, MARKERS = ("exec_pool_push_filter_pushes_total", "exec_pool_push_filter_pulls_total",
                                  "exec_pool_push_filter_issues_total", "exec_pool_push_filter_markers_total")
JS = {"Content-Type": "application/json"}
SLOT = "acer-swift-dev1"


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



def site(port, sock, backend_port):
    return f"""http://127.0.0.1:{port} {{
  @receive path_regexp (?i)git-receive-pack
  handle @receive {{
    reverse_proxy unix/{sock} {{
      header_up X-Pool-Slot acer-swift-dev1
      flush_interval -1
    }}
  }}
  @api {{
    path_regexp (?i)^/repos/(?i:o/r)/(pulls|issues)(/[0-9]+(/(labels|comments|assignees))?)?/?$
    method POST PATCH
  }}
  handle @api {{
    reverse_proxy unix/{sock} {{
      header_up X-Pool-Slot acer-swift-dev1
    }}
  }}
  @graphql {{
    path /graphql
    method POST
  }}
  handle @graphql {{
    reverse_proxy unix/{sock} {{
      header_up X-Pool-Slot acer-swift-dev1
    }}
  }}
  handle {{
    reverse_proxy 127.0.0.1:{backend_port}
  }}
}}
"""


def start(sock, up, slots, prom):
    return subprocess.Popen([FILTER, sock, up, str(slots), str(prom)], stdout=subprocess.DEVNULL,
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

        (d / "slots.json").write_text(json.dumps({"acer-swift-dev1": {"repos": ["O/R", "o/s"]}}))
        (d / "slots2.json").write_text(json.dumps({"acer-swift-dev1": {"repos": ["O/R", "o/s"]},
                                                   "msi-ms7758": {"repos": ["o/t"], "fleet": True}}))
        fsock, push, down = str(d / "filter.sock"), str(d / "push.sock"), str(d / "down.sock")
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
        filt = start(fsock, push, d / "slots.json", prom)
        broken = [(what, str(d / f"b{n}.sock"), d / f"b{n}.prom", start(str(d / f"b{n}.sock"), up, d / "slots.json",
                                                                       d / f"b{n}.prom"))
                  for n, (what, up) in enumerate([("a 502 upstream", down), ("no upstream", str(d / "nothing.sock"))])]
        rsock, rprom = str(d / "repos.sock"), d / "repos.prom"
        two = start(rsock, push, d / "slots2.json", rprom)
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
            wait_for(lambda: socket.socket(socket.AF_UNIX).connect(rsock), "the two-slot filter", two)
            repos(rsock, rprom)
            fleet(rsock, rprom)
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
    zero = {(s, r): 0 for s in ("acer-swift-dev1", "unknown") for r in ("passed", "refused")}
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
    check(raw(fsock, "acer-swift-dev1", pkt("refs/heads/pool/t-1", zero_new=True)) == 403,
          "(b) a deletion's ref update, sent straight to the filter, is refused")
    for ref in ("refs/heads/pool/../../tags/v1", "refs/heads/pool/a..b", "refs/heads/pool/.x", "refs/heads/pool/x/.y",
                "refs/heads/pool//x", "refs/heads/pool/x/", "refs/heads/pool/x.lock", "refs/heads/pool/x.",
                "refs/heads/pool/x\x01y", "refs/heads/pool/x\ty"):
        check(raw(fsock, "acer-swift-dev1", pkt(ref)) == 403, f"a ref name git refuses, {ref!r}, is refused by the filter too")
    check(raw(fsock, "acer-swift-dev1", pkt("refs/heads/pool/x.y/z-1_2")) != 403, "a dotted, nested pool ref name still passes")

    # past http.postBuffer: git probes, then sends the pack chunked
    (work / "big").write_bytes(os.urandom(3 << 20))
    git("add", "big", cwd=work)
    git("commit", "-qm", "big", cwd=work)
    ok = push("HEAD:refs/heads/pool/t-1")
    head = git("rev-parse", "HEAD", cwd=work).stdout.strip()
    landed = git("rev-parse", "refs/heads/pool/t-1", cwd=bare).stdout.strip()
    check(ok.returncode == 0 and landed == head, f"a large push to a pool branch lands ({ok.stderr.strip()[-200:]})")

    shallow = b"shallow %s\n" % (b"2" * 40)
    check(raw(fsock, "acer-swift-dev1", b"%04x%s" % (len(shallow) + 4, shallow) + pkt("refs/heads/pool/t-1")) != 403,
          "a shallow clone's push, its capabilities after the shallow line, passes the filter")
    check(raw(fsock, None, pkt("refs/heads/pool/t-1")) == 403 and raw(fsock, "acer-swift-dev9", pkt("refs/heads/pool/t-1")) == 403,
          "a request with no slot, or a slot the filter does not know, is refused")
    good = pkt("refs/heads/pool/t-1")
    check(raw(fsock, "acer-swift-dev1", b"zzzz") == 403 and raw(fsock, "acer-swift-dev1", good[:10]) == 403
          and raw(fsock, "acer-swift-dev1", good, {"Content-Encoding": "gzip"}) == 403,
          "a body that is no pkt-line, a cut one and a compressed one are refused")
    c = counts(prom)
    check(c[("unknown", "refused")] == 2 and c[("acer-swift-dev1", "refused")] == 22 and "acer-swift-dev9" not in str(c),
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
    for what, args in [("an unknown slot", ("acer-swift-dev9", body, JS, "/repos/o/r/pulls")),
                       ("a query", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls?x=1")),
                       ("a POST to a number", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls/1")),
                       ("a PATCH of the list", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls", "PATCH")),
                       ("a merge", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls/1/merge", "PUT")),
                       ("a DELETE", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls/1", "DELETE")),
                       ("number 0", ("acer-swift-dev1", body, JS, "/repos/o/r/pulls/0", "PATCH"))]:
        check(raw(fsock, *args) == 403 and len(Backend.api) == sent, f"a pull request write by {what} is refused")
    c = counts(prom, PULLS)
    check(c[("acer-swift-dev1", "passed")] == 5 and c[("acer-swift-dev1", "refused")] == 26 and c[("unknown", "refused")] == 1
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
        for labels in (["bug"], [{"name": "pool"}], []):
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
    for label in ("approved", "needs-live", "agent:pi-ready", "agent:pool-running"):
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
    check(raw(fsock, "acer-swift-dev9", json.dumps(["bug"]).encode(), JS, "/repos/o/r/issues/7/labels") == 403
          and raw(fsock, "acer-swift-dev1", json.dumps(["bug"]).encode(), JS, "/repos/o/r/issues/7/labels?x=1") == 403
          and len(Backend.api) == sent,
          "an issue write from a slot the filter does not know, or with a query, is refused")
    c = counts(prom, ISSUES)
    check(c[("acer-swift-dev1", "passed")] - before[("acer-swift-dev1", "passed")] == passed
          and c[("acer-swift-dev1", "refused")] - before[("acer-swift-dev1", "refused")] == refused + 1
          and c[("unknown", "refused")] - before[("unknown", "refused")] == 1,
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
                 "Run with:\n--dry-run", "- --no-verify", "-- TODO", "\u2013 2 tests fixed", "\u22123 lines",
                 "x\n---acer", "x\n\t--\u3000dev2"]:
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
              "x\n-- acer-swift-dev2.", "Slot: x\nJob: triage", "Live: PASS (abc1234) acer", "Freed: acer-swift-dev1",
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
    conn.request(method, path, body=json.dumps(body).encode(), headers={**JS, "X-Pool-Slot": "acer-swift-dev1"})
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
    check(raw(sock, "acer-swift-dev1", pkt("refs/heads/pool/t-1")) == 502, f"{what}: a pool push is a 502")
    check(counts(prom, ISSUES)[("acer-swift-dev1", "passed")] == 1 and counts(prom, PULLS)[("acer-swift-dev1", "passed")] == 1,
          f"{what}: each counts as passed the filter ({counts(prom, ISSUES)})")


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
    """A filter of its own whose slots file holds acer-swift-dev1 (o/r, o/s) and the fleet key msi-ms7758 (o/t), counted
    under msi-ms7758 for its slot msi-ms7758-dev2: a slot pushes only into a repository on its own list, another slot's
    list no help, refused before its body is read."""
    zero = {(s, r): 0 for s in ("acer-swift-dev1", "msi-ms7758", "unknown") for r in ("passed", "refused")}
    key = {"acer-swift-dev1": "acer-swift-dev1", "msi-ms7758-dev2": "msi-ms7758"}
    for path in ["/o/r.git/git-receive-pack", "/o/r/git-receive-pack", "/O/R.git/git-receive-pack",
                 "/o/S/git-receive-pack"]:
        status, _, text = receive(sock, "acer-swift-dev1", path, pkt("refs/heads/pool/t-1"))
        check(status != 403 and "not on this slot's list" not in text and Backend.received[-1] == path,
              f"acer-swift-dev1 pushing a pool branch to its listed {path} passes to the push site ({status} {text!r})")
    check(counts(prom) == {**zero, ("acer-swift-dev1", "passed"): 4}, f"and counts 4 passed ({counts(prom)})")
    refused = {"acer-swift-dev1": 0, "msi-ms7758-dev2": 0}
    for slot, path, repo in [("acer-swift-dev1", "/o/t.git/git-receive-pack", "o/t"),
                             ("acer-swift-dev1", "/x/pub.git/git-receive-pack", "x/pub"),
                             ("msi-ms7758-dev2", "/o/r.git/git-receive-pack", "o/r"),
                             ("acer-swift-dev1", "/o/r.git.git/git-receive-pack", "o/r.git"),
                             ("acer-swift-dev1", "/o/rr.git/git-receive-pack", "o/rr"),
                             ("acer-swift-dev1", "/oo/r/git-receive-pack", "oo/r")]:
        for body in (b"", pkt("refs/heads/pool/t-1")):
            received = len(Backend.received)
            status, ctype, text = receive(sock, slot, path, body)
            refused[slot] += 1
            check(status == 403 and ctype == "text/plain" and len(Backend.received) == received
                  and text == f"push refused by the pool's ref filter: {repo}: a repository not on this slot's list\n",
                  f"{slot} pushing to {path} (body {len(body)} bytes), not on its list, is refused unforwarded "
                  f"({status} {ctype} {text!r})")
            c = counts(prom)
            check(c[(key[slot], "refused")] == refused[slot], f"and counts one more refused push for {slot} ({c})")
    status, _, text = receive(sock, "msi-ms7758-dev2", "/o/t.git/git-receive-pack", pkt("refs/heads/pool/t-1"))
    check(status != 403 and Backend.received[-1] == "/o/t.git/git-receive-pack",
          f"msi-ms7758-dev2 pushing any pool branch to its listed o/t passes to the push site ({status} {text!r})")
    status, _, text = receive(sock, "msi-ms7758-dev2", "/o/t.git/git-receive-pack", pkt("refs/heads/main"))
    check(status == 403 and "not on this slot's list" not in text and "refs/heads/main" in text,
          f"and main there is refused for its ref, not its repository ({status} {text!r})")
    check(counts(prom) == {**zero, ("acer-swift-dev1", "passed"): 4, ("acer-swift-dev1", "refused"): 10, ("msi-ms7758", "passed"): 1,
                           ("msi-ms7758", "refused"): 3}
          and counts(prom, PULLS) == zero and counts(prom, ISSUES) == zero,
          f"every refusal counts as a refused push of its slot, none as a pull request or issue write ({counts(prom)})")


def fleet(sock, prom):
    """The fleet key msi-ms7758 admits its host's slot ids msi-ms7758-dev<N>, signed with the full id, nothing else."""
    sent = len(Backend.api)
    path = "/repos/o/t/issues/7/comments"
    status = raw(sock, "msi-ms7758-dev2", json.dumps({"body": "hi"}).encode(), JS, path)
    check(status == 201 and len(Backend.api) == sent + 1
          and Backend.api[-1] == ("POST", path, signed({"body": "hi"}, "msi-ms7758-dev2")),
          f"msi-ms7758-dev2 under the fleet key msi-ms7758 comments, signed -- msi-ms7758-dev2 ({status} {Backend.api[-1:]})")
    bad = ["msi-ms7758", "msi-ms7758-devx", "msi-ms7758-dev0", "msi-ms7758-dev1000", "msi-ms7758-dev", "msi-ms7758-",
           "acer-swift-dev1-dev2", "msi-ms7758-dev2x", "msi-ms7758-dev2-dev3", "msi-ms7758-DEV2", "x-msi-ms7758-dev2",
           "msi-ms7758-dev1,msi-ms7758-dev2", "msi-ms7758-dev1, msi-ms7758-dev2", "acer-swift-dev1,acer-swift-dev1"]
    for slot in bad:
        check(raw(sock, slot, json.dumps({"body": "hi"}).encode(), JS, path) == 403 and len(Backend.api) == sent + 1,
              f"the slot header {slot!r} is refused")
    c = counts(prom, ISSUES)
    check(c[("msi-ms7758", "passed")] == 1 and c[("unknown", "refused")] == len(bad) and "msi-ms7758-dev2" not in str(c),
          f"and counts under the fleet key, the refused ones as unknown ({c})")


if __name__ == "__main__":
    main()
