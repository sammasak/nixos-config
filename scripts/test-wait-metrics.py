"""scripts/wait-metrics.py, which flake-modules/grafana-dashboards-check.nix and flake-modules/llm-bench.nix wait for
their in-sandbox exporters with, on stand-in exporters, without Nix: one that starts late is waited for and its body
saved to OUT byte for byte, by renaming a new file over OUT; with nothing listening, an exporter that answers without
the expected series (a series only named inside another line does not count), one that answers an HTTP error, or one
that has exited, it fails with "exporter did not start" after the exporter's log, no sooner and not much later than its
bound, instead of leaving a missing or partial scrape for the dashboard check to report as metrics provided by nothing.
The shell version is gone, both callers run the Python one, and it is stdlib Python that runs no other program.

While the port is not merged (the merge base with origin/main has no scripts/wait-metrics.py), the files changed since
that base are first held to the ones #1745 lets change, and to the changes it allows in them; that check exits on its
own, before scripts/gate_probe.py is imported, so an edit there cannot hide it. Once the base has the port it retires."""
import ast
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
OWNER = "scripts/test-wait-metrics.py"
PORT = "scripts/wait-metrics.py"
SHELL = "scripts/wait-metrics.sh"
ALLOW = "scripts/glue-ratchet.allow"
BASELINE = "comment-ban-baseline.json"
BASELINE_ENTRY = b'  "scripts/wait-metrics.sh": 6,\n'
CALLERS = ("flake-modules/grafana-dashboards-check.nix", "flake-modules/llm-bench.nix")
CALL_EDITS = ((b"bash ${../scripts/wait-metrics.sh}", b"python3 -I ${../scripts/wait-metrics.py}"),
              (b"(scripts/wait-metrics.sh)", b"(scripts/wait-metrics.py)"))
IN_SCOPE = {OWNER, PORT, SHELL, ALLOW, BASELINE, *CALLERS}
SCOPE = "the change stays inside #1745's Out of scope"


def git(*argv):
    """git's stdout in ROOT, or None when git is missing or exits non-zero."""
    try:
        r = subprocess.run(["git", *argv], cwd=ROOT, capture_output=True)
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


def now(path):
    p = ROOT / path
    return p.read_bytes() if p.is_file() else None


def scope_problems():
    """What was checked, and what breaks #1745's Out of scope: a file changed since the merge base with
    origin/main (committed, staged, unstaged or untracked) other than the ones it names, a glue-ratchet.allow change
    other than one added scripts/wait-metrics.py line, a baseline change other than dropping the wait-metrics.sh entry,
    a caller change other than its call and comment edits. None, and the reason, once the base has the port."""
    found = git("merge-base", "HEAD", "origin/main")
    if found is None:
        return "", ["no merge base of HEAD with origin/main (git missing, or origin/main not fetched), so the files "
                    "changed since it cannot be listed"]
    base = found.decode().strip()
    if git("cat-file", "-e", f"{base}:{PORT}") is not None:
        return f"retired: the merge base {base[:12]} with origin/main has {PORT}", []
    diff = git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, "--")
    untracked = git("ls-files", "-z", "--others", "--exclude-standard")
    if diff is None or untracked is None:
        return "", [f"git diff or git ls-files failed against {base[:12]}"]
    changed = {os.fsdecode(f) for f in (diff + untracked).split(b"\0") if f}
    problems = [f"{f!r} changed since {base[:12]}, and only {sorted(IN_SCOPE)} may" for f in sorted(changed - IN_SCOPE)]
    was = git("show", f"{base}:{ALLOW}") or b""
    lines = (now(ALLOW) or b"").splitlines(keepends=True)
    added = [line for line in lines if line.startswith(PORT.encode() + b"\t")]
    if len(added) > 1 or b"".join(line for line in lines if line not in added) != was:
        problems.append(f"{ALLOW} differs from {base[:12]} by more than one added {PORT} line")
    was = git("show", f"{base}:{BASELINE}") or b""
    if BASELINE_ENTRY not in was or now(BASELINE) not in (was, was.replace(BASELINE_ENTRY, b"", 1)):
        problems.append(f"{BASELINE} differs from {base[:12]} by more than dropping its {SHELL} entry")
    for caller in CALLERS:
        undone = now(caller) or b""
        for old, new in CALL_EDITS:
            undone = undone.replace(new, old)
        if not undone or undone != git("show", f"{base}:{caller}"):
            problems.append(f"{caller} differs from {base[:12]} by more than its wait-metrics call and comment edits")
    return f"files changed since the merge base {base[:12]} with origin/main", problems


scope_checked, scope_broken = scope_problems()
for problem in scope_broken:
    print(f"FAIL ({OWNER}): {SCOPE}: {problem}")
if scope_broken:
    sys.exit(1)
print(f"PASS: {SCOPE} ({scope_checked})")

from gate_probe import check, finish

SCRIPT = ROOT / PORT
SLACK = 20
CALLS = {
    "flake-modules/grafana-dashboards-check.nix":
        "              python3 -I ${../scripts/wait-metrics.py} node-exporter http://127.0.0.1:${toString node.port}"
        "/metrics node.prom \\\n"
        "                exporter.log \"$exporter\" 120 '^node_cpu_seconds_total{' '^homelab_nixos_generation '\n",
    "flake-modules/llm-bench.nix":
        "              python3 -I ${../scripts/wait-metrics.py} gpu-exporter http://127.0.0.1:${toString "
        "gpuHost.services.prometheus.exporters.nvidia-gpu.port}/metrics \\\n"
        "                metrics exporter.log \"$exporter\" 120 ${lib.concatMapStringsSep \" \" (m: \"'^${m}{'\") needed}\n",
}
NOT_STDLIB = {"subprocess", "pty", "multiprocessing", "importlib", "ctypes", "runpy"}
SHELL_OUT = {"system", "popen", "fork", "forkpty", "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp",
             "execvpe", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
             "posix_spawn", "posix_spawnp", "startfile", "__import__", "exec", "eval"}
SERVER = """import http.server, time
time.sleep({delay})
body = open({body!r}, "rb").read()
class Metrics(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        with open({gets!r}, "a") as f:
            f.write(repr(time.monotonic()) + "\\n")
        self.send_response({status})
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
http.server.ThreadingHTTPServer(("127.0.0.1", {port}), Metrics).serve_forever()
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def exporter(t, body, delay, status=200):
    """A stand-in exporter that logs a seeded line, starts listening after DELAY seconds and answers every GET with
    STATUS and the bytes BODY, noting the GET's time.monotonic() (one clock for all processes) in T/gets."""
    port = free_port()
    (t / "metrics").write_bytes(body)
    (t / "exporter.log").write_text(f"stand-in exporter on {port}\n")
    code = SERVER.format(delay=delay, body=str(t / "metrics"), gets=str(t / "gets"), status=status, port=port)
    log = open(t / "exporter.log", "a")
    return port, subprocess.Popen(["python3", "-c", code], stdout=log, stderr=log)


def listening(port):
    """Wait, up to 10 s, until the stand-in exporter on PORT accepts connections, so its first GET is wait-metrics.py's
    first poll."""
    until = time.monotonic() + 10
    while time.monotonic() < until:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return
        except OSError:
            time.sleep(0.05)
    check(False, f"the stand-in exporter on {port} did not listen within 10 s")


def stop(p):
    p.kill()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        check(False, f"TimeoutExpired: stand-in process {p.pid} did not exit within 5 s of SIGKILL")


def url(port):
    return f"http://127.0.0.1:{port}/metrics"


def wait(t, port, pid, seconds, *patterns):
    """wait-metrics.py's exit code (None on a timeout) and stderr, with its temporary files kept in T, the seconds from
    its start to its exit and those from the stand-in exporter's first GET (when one came) to its exit."""
    argv = ["python3", "-I", str(SCRIPT), "node", url(port), str(t / "node.prom"), str(t / "exporter.log"), str(pid),
            str(seconds), *patterns]
    start = time.monotonic()
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=seconds + SLACK,
                           env={**os.environ, "TMPDIR": str(t)})
    except subprocess.TimeoutExpired:
        check(False, f"TimeoutExpired: wait-metrics.py with SECONDS {seconds} did not return within {seconds + SLACK} s")
        r = subprocess.CompletedProcess(argv, None, "", "")
    end = time.monotonic()
    gets = [float(g) for g in (t / "gets").read_text().split()] if (t / "gets").is_file() else []
    return r.returncode, r.stderr, end - start, end - min(gets, default=start)


def failed_after_log(err, log, message):
    """stderr ends with MESSAGE as its last line, with LOG's seeded line somewhere before it."""
    lines = err.splitlines()
    return bool(lines) and lines[-1] == message and log in "\n".join(lines[:-1])


def on_time(took, polled, seconds):
    """Gave up after its own SECONDS: not before, counted from its first GET when the stand-in saw one (its interpreter's
    start-up would hide an early deadline; the stand-in already listens), else from its start, with 0.1 s of tolerance;
    and less than 3 s after SECONDS from its start. 8 and 3 s apart, so a fixed bound fails one."""
    return seconds - 0.1 <= polled and took < seconds + 3


def leftovers(t, *known):
    return sorted(set(os.listdir(t)) - set(known))


with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    body = b'node_cpu_seconds_total{cpu="0"} 1\r\nhomelab_nixos_generation 27\ngo_goroutines 7'
    (t / "node.prom").write_bytes(b"stale scrape\n")
    os.link(t / "node.prom", t / "stale.prom")
    port, p = exporter(t, body, 2)
    try:
        rc, err, took, polled = wait(t, port, p.pid, 30, "^node_cpu_seconds_total{", "^homelab_nixos_generation 27$")
    finally:
        stop(p)
    out = (t / "node.prom").read_bytes() if (t / "node.prom").is_file() else None
    kept = (t / "stale.prom").read_bytes()
    left = leftovers(t, "metrics", "gets", "exporter.log", "node.prom", "stale.prom")
    check(rc == 0 and 1.5 <= took < 30 and out == body and kept == b"stale scrape\n" and left == [],
          f"an exporter that starts 2 s late is waited for (SECONDS 30), its body (a CRLF line, an LF line, no final "
          f"newline) is written to OUT exactly as served, byte for byte, by renaming a new file over OUT (a hard link to "
          f"the old OUT keeps the old bytes), no partial file is left, exit 0 ({rc}, {took:.1f} s, OUT {out!r}, old "
          f"link {kept!r}, left {left}, {err.strip()[-200:]})")

with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / "exporter.log").write_text("listen: bind refused\n")
    sleeper = subprocess.Popen(["sleep", "60"])
    port = free_port()
    try:
        rc, err, took, polled = wait(t, port, sleeper.pid, 8)
    finally:
        stop(sleeper)
    want = f"exporter did not start: node gave no metrics at {url(port)} in 8 s"
    left = leftovers(t, "exporter.log")
    check(rc == 1 and failed_after_log(err, "listen: bind refused", want) and on_time(took, polled, 8) and left == [],
          f"seeded: nothing listening until SECONDS ends (no PATTERN): exit 1, the LOG file's content then '{want}' as "
          f"the last line of stderr, no sooner than SECONDS 8 and less than 3 s after it, neither OUT nor a partial file "
          f"left ({rc}, {took:.2f} s, left {left}, {err.strip()[-200:]})")

with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    port, p = exporter(t, b'go_goroutines 7\nx_node_cpu_seconds_total{cpu="0"} 1\n', 0)
    try:
        listening(port)
        rc, err, took, polled = wait(t, port, p.pid, 3, "^go_goroutines 7$", "^node_cpu_seconds_total{")
    finally:
        stop(p)
    want = f"exporter did not start: node gave no metrics at {url(port)} with ^node_cpu_seconds_total{{ in 3 s"
    left = leftovers(t, "metrics", "gets", "exporter.log")
    check(rc == 1 and failed_after_log(err, f"stand-in exporter on {port}", want) and on_time(took, polled, 3) and left == [],
          f"seeded: an exporter answering without one of two PATTERNs (each a regex per line, re.M: "
          f"'^node_cpu_seconds_total{{' does not match inside 'x_node_cpu_seconds_total{{'): exit 1, the LOG file's "
          f"content then '{want}' as the last line of stderr, MISSING only the lacking pattern, no sooner than SECONDS 3 "
          f"after its first GET and less than 3 s after it, neither OUT nor a partial file kept ({rc}, {took:.2f} s, "
          f"{polled:.2f} s from the first GET, left {left}, "
          f"{err.strip()[-200:]})")

with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    port, p = exporter(t, b'node_cpu_seconds_total{cpu="0"} 1\n', 0, status=500)
    try:
        listening(port)
        rc, err, took, polled = wait(t, port, p.pid, 3, "^node_cpu_seconds_total{")
    finally:
        stop(p)
    want = f"exporter did not start: node gave no metrics at {url(port)} with ^node_cpu_seconds_total{{ in 3 s"
    left = leftovers(t, "metrics", "gets", "exporter.log")
    check(rc == 1 and failed_after_log(err, f"stand-in exporter on {port}", want) and on_time(took, polled, 3) and left == [],
          f"seeded: an exporter answering HTTP 500 with a body that holds every PATTERN: no answer succeeded, so exit 1, "
          f"the LOG file's content then '{want}' as the last line of stderr, MISSING every PATTERN, no sooner than "
          f"SECONDS 3 after its first GET and less than 3 s after it, neither OUT nor a partial file kept ({rc}, "
          f"{took:.2f} s, {polled:.2f} s from the first GET, left {left}, "
          f"{err.strip()[-200:]})")

with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / "exporter.log").write_text("panic: collector failed\n")
    dead = subprocess.Popen(["true"])
    try:
        dead.wait(timeout=5)
    except subprocess.TimeoutExpired:
        check(False, "TimeoutExpired: the stand-in 'true' did not exit within 5 s")
    port = free_port()
    rc, err, took, polled = wait(t, port, dead.pid, 30)
    want = f"exporter did not start: node (pid {dead.pid}) exited before {url(port)} answered"
    left = leftovers(t, "exporter.log")
    check(rc == 1 and failed_after_log(err, "panic: collector failed", want) and took < 5 and left == [],
          f"seeded: an exporter whose PID has exited: exit 1 at once (under 5 s with SECONDS 30), the LOG file's content "
          f"then '{want}' as the last line of stderr, no partial file left ({rc}, {took:.1f} s, left {left}, "
          f"{err.strip()[-200:]})")

text = SCRIPT.read_text() if SCRIPT.is_file() else ""
try:
    tree = ast.parse(text)
except SyntaxError as e:
    check(False, f"scripts/wait-metrics.py parses as Python ({e})")
    tree = ast.Module(body=[], type_ignores=[])
nodes = list(ast.walk(tree))
imported = ({a.name.split(".")[0] for n in nodes if isinstance(n, ast.Import) for a in n.names}
            | {n.module.split(".")[0] for n in nodes if isinstance(n, ast.ImportFrom) and n.module})
relative = [n.module for n in nodes if isinstance(n, ast.ImportFrom) and n.level]
names = ({n.attr for n in nodes if isinstance(n, ast.Attribute)} | {n.id for n in nodes if isinstance(n, ast.Name)}
         | {a.name for n in nodes if isinstance(n, ast.ImportFrom) for a in n.names})
check(text.startswith("#!/usr/bin/env python3\n"), "scripts/wait-metrics.py's first line is #!/usr/bin/env python3")
check(bool(text) and "urllib" in imported and "urlopen" in names and imported <= sys.stdlib_module_names
      and not relative,
      f"scripts/wait-metrics.py imports the standard library only (no relative imports) and polls URL with "
      f"urllib.request.urlopen ({sorted(imported)}, {relative}, urlopen named: {'urlopen' in names})")
check(bool(text) and not imported & NOT_STDLIB and not names & SHELL_OUT and "curl" not in text.lower(),
      f"scripts/wait-metrics.py runs no other program: none of {sorted(NOT_STDLIB)} imported, none of "
      f"{sorted(SHELL_OUT)} used, and the word curl nowhere in the file in any case "
      f"({sorted(imported & NOT_STDLIB)}, {sorted(names & SHELL_OUT)}, curl named: {'curl' in text.lower()})")

statements = sum(isinstance(n, ast.stmt) for n in nodes)
allow = [line.split("\t") for line in (ROOT / ALLOW).read_text().splitlines()]
mine = [f for f in allow if f[0] == PORT]
check(bool(text) and len(mine) == 1 and len(mine[0]) == 5 and mine[0][1:4] == ["python", str(statements), "#295"]
      and mine[0][4].strip() != "",
      f"scripts/glue-ratchet.allow gains one tab-separated line: scripts/wait-metrics.py, python, its ast statement "
      f"count {statements}, #295, a non-empty retirement condition ({mine})")
check(SHELL not in (ROOT / BASELINE).read_text(), "comment-ban-baseline.json loses its scripts/wait-metrics.sh entry")

check(not (ROOT / SHELL).exists(), "scripts/wait-metrics.sh is deleted")
for caller, call in CALLS.items():
    text = (ROOT / caller).read_text()
    check(call in text and "(scripts/wait-metrics.py)" in text and "wait-metrics.sh" not in text,
          f"{caller} calls python3 -I ${{../scripts/wait-metrics.py}} with the same arguments in place of bash "
          f"${{../scripts/wait-metrics.sh}}, its comment reference becomes (scripts/wait-metrics.py), and it no longer "
          f"names wait-metrics.sh")

finish()
