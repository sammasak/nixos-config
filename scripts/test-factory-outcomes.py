"""pkgs/factory-outcomes on fixture GraphQL (scripts/fixtures/factory-outcomes), a fake gh and a real git repository:
a verdict is a comment's last `Grade: N/10 (head <sha>)`, indented or inline and emphasised as relayed ones are, never
on a quoted line, and only when its head is one of the PR's commits (real comments of #1684, #1651, #1645 and #1702);
the first grade and the rounds to reach 9 come from the verdicts in order; the newest `Live: PASS|FAIL (<sha>) <host>`
line wins; harness and model are whole `Harness:`/`Model:` lines with a known harness, else unknown; every page of a
repository's PRs back to the window is read, and a page cap that stops short is marked truncated; a closed, unmerged PR
counts as opened and closed; a nixos-config merge counts as deployed on a host when it is an ancestor of
/var/lib/deploy/<host>.sha in the cached clone, at that record's time, kept from the first run that saw it, and unknown
when it was already in the record the first time the host was seen; a sha the clone does not have is unknown, never a
no; a repository whose query fails leaves its series out and is marked failed; a PR not updated in the window is not read.
git ignores the host user's git config on both the first clone and each later fetch; an unreachable remote marks the git
source failed and names the op and rc; git timing out or missing is a failed source, not a crashed run or a half clone;
the clone goes to <clone>.part and is renamed into place only when it succeeds, a relative --clone included, and a
failed rename is a failed source; only a lower-case hex sha reaches git, never a ref (HEAD) or an option (--help).
The deploy loop: the exporter's probe query on promtool over real samples, then a stub Prometheus answering it
with one evaluation time, and emit() with Live: markers.
One deadline, 220 s after the run begins or --deadline-seconds N, bounds every git and gh call to the smaller of its own
cap and the time left and starts none once it is gone, so a slow gh, fetch or clone is a failed source (a slow
merge-base check unknown containment) in a run that still writes its textfile in time, and a run that finishes in time
writes the same textfile with the flag as without it, with no series main's program did not write; git(), has() and
refresh() called without main() have no deadline.
write_atomic() on real failures, nothing patched, each call in a child with a timeout: a rename onto an existing
directory (EISDIR) and a write past RLIMIT_FSIZE (EFBIG) leave no temp file beside the target and the old target
untouched, and raise their OSError, not wrapped, to the caller (the rename's own, unchanged); main() reports it and
exits 1 with its state file still written, mode 0644; a successful write, under umask 077 and over a 0600 target, leaves
only the target, mode 0644, with the exact text. A failing chmod is not exercised (#1749's goal names it, no criterion
does).
A state file whose deployed is not an object, whose deployed, old flat form or live stamps are strings (numeric ones
too), booleans, lists or objects, or whose non-empty hosts or live has the wrong type loads as an empty State with one
`factory-outcomes: <path> malformed, read as empty` line on stderr, and a run from it exits 0 and writes what a run
from an empty state dir writes; well-formed files, the old flat form included, and a missing one load as before, silently.
load_state never raises: not on a null, zero, empty or false hosts or live, a stamp that is a JSON integer too large
for a float, or a null stamp in live or in the old flat form.
Run: python3 scripts/test-factory-outcomes.py FACTORY_OUTCOMES PROMTOOL"""

import errno
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from gate_probe import check, finish

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "factory-outcomes"
NOW = "2026-12-21T12:00:00Z"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1"}
FAKE_GH = r'''
import os, pathlib, sys
args = sys.argv[1:]
name = next(a.split("=", 1)[1] for a in args if a.startswith("name="))
after = [a.split("=", 1)[1] for a in args if a.startswith("after=")]
states = [a.split("=", 1)[1] for a in args if a.startswith("states[]=")]
since = [a.split("=", 1)[1] for a in args if a.startswith("since=")]
issues = any("issues(" in a for a in args)
if issues:
    name += "-issues-" + "".join(states).lower()
f = pathlib.Path(os.environ["FIXTURE_DIR"], name + ("@" + after[0] if after else "") + ".json")
window = since == (["2026-12-07T12:00:00Z"] if "CLOSED" in states else [])
owner = any("createdBy: $owner" in a for a in args) and "owner=sammasak" in args
if args[:2] != ["api", "graphql"] or not f.exists() or (issues and not (window and owner)):
    print(f"gh: no fixture for {args}", file=sys.stderr)
    sys.exit(1)
sys.stdout.write(f.read_text())
'''
LOGGED = r'''
import os, sys, time
args = sys.argv[1:]
words = args[2:3] if args[:1] == ["-C"] else [a for a in args if a.startswith(("name=", "after=", "states[]="))]
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(" ".join([repr(time.time()), os.path.basename(sys.argv[0]), *words]) + "\n")
'''
SLOW_GH = LOGGED + '''sleep = os.environ.get("GH_SLEEP", "0")
time.sleep(float(os.environ.get("GH_SLEEP_ISSUES", sleep) if any("issues(" in a for a in args) else sleep))
''' + FAKE_GH
WRITE_ATOMIC = r'''
import importlib.machinery, importlib.util, json, os, pathlib, resource, signal, sys
loader = importlib.machinery.SourceFileLoader("factory_outcomes", sys.argv[1])
fo = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_outcomes", loader))
sys.modules["factory_outcomes"] = fo
loader.exec_module(fo)
case, path, text = sys.argv[2], pathlib.Path(sys.argv[3]), sys.argv[4]
limit = resource.getrlimit(resource.RLIMIT_FSIZE)
if case == "fsize":
    text = "x 1\n" * 16384
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (4096, limit[1]))
os.umask(0o077)
def name(x):
    return None if x is None else os.fsdecode(x) if isinstance(x, (str, bytes, os.PathLike)) else repr(x)
try:
    fo.write_atomic(path, text)
    got = None
except BaseException as e:
    got = {"type": type(e).__name__, "oserror": isinstance(e, OSError), "errno": getattr(e, "errno", None),
           "filename": name(getattr(e, "filename", None)), "filename2": name(getattr(e, "filename2", None)),
           "cause": None if e.__cause__ is None else repr(e.__cause__),
           "context": None if e.__context__ is None else repr(e.__context__), "repr": repr(e)}
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE, limit)
print(json.dumps(got))
'''
SLOW_GIT = LOGGED + '''if set(args) & set(os.environ.get("GIT_SLOW", "fetch").split(",")):
    time.sleep(float(os.environ.get("GIT_SLEEP", "0")))
os.execv(REAL_GIT, ["git", *args])
'''


MAIN_METRICS = {"factory_pr_opened_timestamp_seconds", "factory_pr_closed_timestamp_seconds",
                "factory_pr_merged_timestamp_seconds", "factory_task_opened_timestamp_seconds", "factory_review_first_grade",
                "factory_review_rounds", "factory_review_reached", "factory_pr_live_timestamp_seconds",
                "factory_pr_ready_timestamp_seconds", "factory_pr_awaiting_live_timestamp_seconds",
                "factory_pr_verified_live_timestamp_seconds", "factory_pr_deployed_timestamp_seconds",
                "factory_outcomes_source_failed", "factory_outcomes_source_truncated", "factory_outcomes_deploy_unknown",
                "factory_outcomes_last_run_timestamp_seconds", "factory_issues", "factory_issue_state_seconds",
                "factory_issue_rework_rounds", "factory_triage_relabels"}
TARGETS = {"acer-swift": {"node": "acer-swift", "probes": ["alloy-http", "gateway-admin"], "scheduled": True},
           "black-pi": {"node": "black-pi", "probes": ["prometheus"], "scheduled": True},
           "lenovo": {"node": "lenovo-21CB001PMX", "probes": ["ntfy"], "scheduled": False}}


class Prometheus(BaseHTTPRequestHandler):
    """/api/v1/query as Prometheus answers an instant query: value[0] is the one evaluation time, value[1] what the
    exporter's PROBES or BOOT query evaluates to (`answers`), the sample times there; status 500 when down."""
    answers = {"down": False, "probes": {}, "boot": {}, "queries": {}}

    def do_GET(self):
        a = type(self).answers
        q = parse_qs(urlparse(self.path).query).get("query", [""])[0]
        label, values = a["queries"].get(q, ("", {}))
        if a["down"]:
            self.send_response(500)
            self.end_headers()
            return
        result = [{"metric": {label: k}, "value": [1797999999.5, str(v)]} for k, v in a[values].items()] if label else []
        body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def load(path):
    loader = importlib.machinery.SourceFileLoader("factory_outcomes", path)
    spec = importlib.util.spec_from_loader("factory_outcomes", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["factory_outcomes"] = mod
    loader.exec_module(mod)
    return mod


def git(d, *argv):
    return subprocess.run(["git", "-C", str(d), *argv], check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def make_repo(d):
    git(d, "init", "-q", "-b", "main")
    shas = []
    for i in range(1, 5):
        pathlib.Path(d, "f").write_text(str(i))
        git(d, "add", "f")
        git(d, "commit", "-q", "-m", f"c{i}")
        shas.append(git(d, "rev-parse", "HEAD"))
    return shas


def series(text):
    rows = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, value = line.rsplit(" ", 1)
            rows[key] = float(value)
    return rows


def key(name, **labels):
    return name + "{" + ",".join(f'{k}="{v}"' for k, v in sorted(labels.items())) + "}"


def oids(node):
    return [c["commit"]["oid"] for c in node["commits"]["nodes"]]


def check_parsers(fo):
    node = json.loads((FIXTURES / "nixos-config.json").read_text())["data"]["repository"]["pullRequests"]["nodes"][0]
    grades = fo.grades(node["comments"]["nodes"], oids(node))
    check([g.grade for g in grades] == [6, 9, 10] and grades[0].head == "1" * 40,
          f"a quoted Grade: line and one without a head are not verdicts ({grades})")
    r = fo.review(grades)
    check((r.first, r.rounds, r.reached) == (6, 2, True), f"first grade 6, 9 reached in round 2 ({r})")
    r = fo.review([fo.Grade(7, "6" * 40, "a"), fo.Grade(8, "7" * 40, "b")])
    check((r.first, r.rounds, r.reached) == (7, 2, False), f"never 9: rounds so far, not reached ({r})")
    check(fo.review([]) is None, "no verdict, no review")
    pr = ["abcdef1" + "0" * 33]
    one = [{"body": "Grade: 9/10 (head 1234567)", "createdAt": "a"}, {"body": "Grade: 9/10 (head abcdef1)", "createdAt": "b"}]
    check([(g.grade, g.at) for g in fo.grades(one, pr)] == [(9, "b")],
          f"a grade naming a head that is none of the PR's commits is not a verdict ({fo.grades(one, pr)})")
    two = [{"body": "First Grade: 5/10 (head abcdef1), then\n  Grade: 9/10 (head abcdef1)", "createdAt": "a"}]
    check([g.grade for g in fo.grades(two, pr)] == [9], f"a comment's last grade is its verdict ({fo.grades(two, pr)})")
    real = json.loads((FIXTURES / "real-comments.json").read_text())
    got = {}
    for n, pr in real.items():
        r = fo.review(fo.grades(pr["comments"], pr["commits"]))
        got[n] = (r.first, r.rounds, r.reached) if r else None
    want = {"1684": (8, 2, True), "1651": (8, 2, True), "1645": (8, 3, True), "1702": (5, 1, False)}
    check(got == want,
          f"real comments: #1684's indented relayed grades, #1651's inline bold relay (first 8, not 9), #1645's 8 then 5 on one head, and #1702's own 5 with #1651's grade quoted inline above it ({got}, want {want})")
    live = fo.live([{"body": "Live: PASS (abcdef1) acer-swift curl", "createdAt": "2026-12-20T14:00:00Z"},
                    {"body": "Live: FAIL (abcdef1) msi-ms7758 curl", "createdAt": "2026-12-20T13:00:00Z"},
                    {"body": "> Live: FAIL (abcdef1) acer-swift curl", "createdAt": "2026-12-20T15:00:00Z"}])
    check(live is not None and (live.result, live.sha, live.host) == ("pass", "abcdef1", "acer-swift"),
          f"the newest whole Live: line wins, a quoted one does not count ({live})")
    cases = [("Harness: claude\nModel: claude-opus-5-5", ("claude", "claude-opus-5-5")),
             ("Built in a slot.\r\nHarness: claude\r\nModel: claude-opus-5-5\r\n", ("claude", "claude-opus-5-5")),
             ("Harness:\r\nModel: local qwen\r\n", ("unknown", "unknown")),
             ("Harness: Codex\n", ("codex", "unknown")), ("Harness: gpt\nModel: local qwen", ("unknown", "unknown")),
             ("We used Harness: claude here.", ("unknown", "unknown")), ("", ("unknown", "unknown")), (None, ("unknown", "unknown"))]
    got = [fo.labels(b) for b, _ in cases]
    check(got == [w for _, w in cases], f"harness and model only from whole lines with a known harness, else unknown ({got})")


def check_containment(fo, d, shas):
    c1, c2, c3, c4 = shas
    got = [fo.contained(d, c2, c3), fo.contained(d, c4, c3), fo.contained(d, c1, c1), fo.contained(d, c2, "f" * 40),
           fo.contained(d, "e" * 40, c4)]
    check(got == [True, False, True, None, None],
          f"a merge is deployed when it is an ancestor of the record, the record's own commit included; a sha the clone lacks is unknown ({got})")
    got = [fo.has(d, "HEAD"), fo.has(d, "--help"), fo.has(d, c1.upper()), fo.contained(d, "HEAD", c4)]
    check(got == [False, False, False, None], f"only a lower-case hex sha reaches git, never a ref or an option ({got})")


def run(exe, tmp, deploy, clone, state, out, repos, *extra, home=None, prometheus="http://127.0.0.1:1", bindir="bin",
        more=None):
    probes = tmp / "probes.json"
    if not probes.exists():
        probes.write_text(json.dumps(TARGETS))
    extra = ("--prometheus", prometheus, "--probes", str(probes), *extra)
    env = {**os.environ, "FIXTURE_DIR": str(tmp / "fx"), "PATH": f"{tmp / bindir}:{os.environ['PATH']}", **(more or {})}
    env |= {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")} if home else GIT_ENV
    try:
        return subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(state), "--deploy-dir", str(deploy),
                               "--clone", str(clone), "--owner", "sammasak", "--repos", repos, "--deploy-repo", "nixos-config",
                               "--days", "14", "--now", NOW, "--live-since", "2026-12-21T00:00:00Z", *extra],
                              capture_output=True, text=True, env=env, timeout=60)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(e.cmd, None, "", f"killed after {e.timeout} s")


def check_run(exe, tmp, src, shas):
    c1, c2, c3, c4 = shas
    (tmp / "fx").mkdir()
    for f in FIXTURES.glob("*.json"):
        text = f.read_text()
        for i, s in enumerate(shas, 1):
            text = text.replace(f"@C{i}@", s)
        (tmp / "fx" / f.name).write_text(text)
    (tmp / "bin").mkdir()
    gh = tmp / "bin" / "gh"
    gh.write_text(f"#!{sys.executable}" + FAKE_GH)
    gh.chmod(0o755)
    clone = tmp / "clone.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(clone)], check=True, env={**os.environ, **GIT_ENV})
    deploy = tmp / "deploy"
    deploy.mkdir()
    def record(host, sha, at):
        (deploy / f"{host}.sha").write_text(sha + "\n")
        os.utime(deploy / f"{host}.sha", (at, at))

    for host, sha, at in [("acer-swift", c1, 1797770000), ("msi-ms7758", c3, 1797770100), ("black-pi", "f" * 40, 1797770200),
                          ("lenovo", c1, 1797770300)]:
        record(host, sha, at)
    state, out = tmp / "state", tmp / "out" / "factory.prom"
    state.mkdir()
    out.parent.mkdir()
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills,herman")
    check(r.returncode == 0 and out.exists(), f"a run with one failing repository still writes the file (rc {r.returncode}: {r.stderr[-400:]})")
    rows = series(out.read_text() if out.exists() else "")
    first = [k for k in rows if k.startswith("factory_pr_deployed_timestamp_seconds")]
    check(not first, f"the first run that sees a host stamps no deploy time for merges its record already has: msi's c3 holds 101, 104 and 110 ({first})")
    nc = {"repo": "nixos-config"}
    pr101 = {**nc, "task": "90", "pr": "101", "harness": "claude", "model": "claude-opus-5-5"}
    pr102 = {**nc, "task": "none", "pr": "102", "harness": "unknown", "model": "unknown"}
    pr103 = {**nc, "task": "95", "pr": "103", "harness": "unknown", "model": "unknown"}
    pr104 = {**nc, "task": "none", "pr": "104", "harness": "claude", "model": "claude-opus-5-5"}
    pr105 = {**nc, "task": "none", "pr": "105", "harness": "claude", "model": "claude-opus-5-5"}
    pr110 = {**nc, "task": "none", "pr": "110", "harness": "unknown", "model": "unknown"}
    pr111 = {**nc, "task": "none", "pr": "111", "harness": "codex", "model": "unknown"}
    sk7 = {"repo": "skills", "task": "3", "pr": "7", "harness": "pi", "model": "homelab/local"}
    want = {
        key("factory_pr_opened_timestamp_seconds", **pr101): 1797753600,
        key("factory_pr_merged_timestamp_seconds", **pr101): 1797768000,
        key("factory_task_opened_timestamp_seconds", **pr101): 1797667200,
        key("factory_review_first_grade", **pr101): 6,
        key("factory_review_rounds", **pr101): 2,
        key("factory_review_reached", **pr101): 1,
        key("factory_review_first_grade", **pr102): 9,
        key("factory_review_rounds", **pr102): 1,
        key("factory_review_reached", **pr103): 0,
        key("factory_review_rounds", **pr103): 2,
        key("factory_pr_live_timestamp_seconds", **pr101, host="acer-swift", result="pass"): 1797775200,
        key("factory_pr_merged_timestamp_seconds", **pr110): 1797328800,
        key("factory_pr_opened_timestamp_seconds", **pr111): 1797840000,
        key("factory_pr_closed_timestamp_seconds", **pr111): 1797847200,
        key("factory_review_first_grade", **pr111): 4,
        key("factory_pr_merged_timestamp_seconds", **sk7): 1797836400,
        key("factory_review_rounds", **sk7): 1,
        key("factory_outcomes_source_failed", source="herman"): 1,
        key("factory_pr_ready_timestamp_seconds", **pr105): 1797849000,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="acer-swift"): 1797843600,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="black-pi"): 1797843600,
        key("factory_outcomes_source_failed", source="prometheus"): 1,
        key("factory_pr_awaiting_live_timestamp_seconds", **sk7): 1797836400,
        key("factory_outcomes_source_failed", source="nixos-config"): 0,
        key("factory_outcomes_source_failed", source="skills"): 0,
        key("factory_outcomes_source_truncated", source="nixos-config"): 0,
        key("factory_outcomes_deploy_unknown", host="black-pi"): 1,
        key("factory_outcomes_deploy_unknown", host="acer-swift"): 0,
    }
    wrong = {k: (rows.get(k), v) for k, v in want.items() if rows.get(k) != v}
    check(not wrong, f"the fixture's series and values, the second page's PR 110 and the closed PR 111 included ({wrong})")
    absent = [k for k in rows if 'repo="herman"' in k] + [k for k in rows if 'pr="50"' in k] \
        + [k for k in rows if 'pr="103"' in k and ("merged" in k or "deployed" in k)] \
        + [k for k in rows if 'pr="111"' in k and ("merged" in k or "ready" in k or "awaiting" in k)] \
        + [k for k in rows if "live" in k and 'result="fail"' in k] \
        + [k for k in rows if k.startswith("factory_pr_closed_timestamp_seconds") and 'pr="111"' not in k]
    check(not absent, f"no series for a failed repository, a PR out of the window, an open PR's merge, a closed PR's merge, readiness or awaited live, a superseded live marker, or a merged PR's close ({absent})")
    ready = sorted(k for k in rows if k.startswith("factory_pr_ready_timestamp_seconds{"))
    check(ready == [key("factory_pr_ready_timestamp_seconds", **pr105)],
          f"ready to merge only for an open, non-draft PR whose newest verdict on its head (a short sha too) is 9 or more: not 103 (never 9), 106 (a later 6 on the head), 107 (draft), 108 (9 on an old head), 111 (closed) or a merged one ({ready})")
    awaiting = sorted(k for k in rows if k.startswith("factory_pr_awaiting_live_timestamp_seconds{"))
    check(awaiting == sorted([key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="acer-swift"),
                              key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="black-pi"),
                              key("factory_pr_awaiting_live_timestamp_seconds", **sk7)]),
          f"awaiting live only for a PR merged since --live-since: nixos-config's 102 on each scheduled host (not lenovo) while Prometheus does not answer, skills' 7 while it has no Live: marker; not 101 (marked), 104 or 110 (merged before), an open or closed one ({awaiting})")
    check(not any(k.startswith("factory_pr_verified_live_timestamp_seconds") for k in rows),
          f"a Prometheus that does not answer verifies nothing ({[k for k in rows if 'verified' in k]})")
    check_issues(rows)

    record("acer-swift", c3, 1797850000)
    record("lenovo", c4, 1797860000)
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    rows = series(out.read_text() if out.exists() else "")
    deployed = {k: v for k, v in rows.items() if k.startswith("factory_pr_deployed_timestamp_seconds")}
    want = {key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"): 1797850000,
            key("factory_pr_deployed_timestamp_seconds", **pr104, host="acer-swift"): 1797850000,
            key("factory_pr_deployed_timestamp_seconds", **pr101, host="lenovo"): 1797860000,
            key("factory_pr_deployed_timestamp_seconds", **pr102, host="lenovo"): 1797860000,
            key("factory_pr_deployed_timestamp_seconds", **pr104, host="lenovo"): 1797860000}
    check(r.returncode == 0 and deployed == want,
          f"a later deploy's record stamps the merges it newly holds at its time; 110, in both hosts' first records, and msi's first-run merges stay unknown ({deployed}, {r.stderr[-300:]})")

    record("acer-swift", c3, 1797900000)
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    got = series(out.read_text() if out.exists() else "").get(
        key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"))
    check(r.returncode == 0 and got == 1797850000, f"a deploy's time is kept after the record is rewritten ({got}, {r.stderr[-300:]})")

    capped = tmp / "out" / "capped.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", capped, "nixos-config,skills", "--max-pages", "1")
    rows = series(capped.read_text() if capped.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_truncated", source="nixos-config")) == 1
          and not any('pr="110"' in k for k in rows)
          and rows.get(key("factory_outcomes_source_truncated", source="skills-issues")) == 1
          and not any('issue="3"' in k for k in rows),
          f"a page cap that stops before the window's end marks the repository truncated, and skills' issues before their second open page ({ {k: v for k, v in rows.items() if 'truncated' in k} })")

    window = tmp / "out" / "window.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", window, "pi-harness", "--max-pages", "1")
    rows = series(window.read_text() if window.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="pi-harness")) == 0
          and rows.get(key("factory_outcomes_source_truncated", source="pi-harness")) == 0
          and any('pr="31"' in k for k in rows) and not any('pr="30"' in k for k in rows),
          f"a page reaching past the window's start ends the read: no next page is asked for and the page cap does not mark it"
          f" truncated ({ {k: v for k, v in rows.items() if 'source' in k} }, {r.stderr[-300:]})")


def check_issues(rows):
    """skills' issues (scripts/fixtures/factory-outcomes/skills-issues-*.json, NOW 2026-12-21T12:00Z, window from
    2026-12-07T12:00Z), every open one on two pages, then the open and closed ones of the window, the later read
    winning (#2 read open, then closed). #1 ready, running, back to ready
    and running again (one rework round), then ready to hold after running (no relabel); #2 held as needs-owner, then
    needs-owner swapped for question in one group (a relabel), closed at 10:00; #3 closed for a day and reopened, running,
    hold and resumed (no rework), then unblocked (no relabel); #4 no state label, question added before blocked
    (question, first of CLASSES, wins) and an event after NOW; #5 ready to hold before running and epic swapped for
    tracking (two relabels); #6 a timeline past 100 items, left out; #7 opened on 11-01, its class swapped on 11-02
    before the window (no relabel), ready to hold on 12-14 (a relabel), clipped to the window's 14 days; #8 a class
    swap before any pool label, then epic and needs-owner added over the held class (no relabel, herman#27's shape);
    #9 twice ready, unlabelled a while, then hold (two relabels); #10 closed in November after a rework round before the
    window (no rework series); #11 ready since 11-05, 14 days of ready."""
    h = 3600
    sk = {"repo": "skills"}
    seconds = {(c, s): v * h for c, s, v in [
        ("none", "unlabelled", 1 + 1 + 2 + 1 + 1 + 2.5), ("none", "ready", 4 + 16 + 1.5 + 14 * 24), ("none", "running", 6 + 2),
        ("none", "hold", 1 + 2), ("needs-owner", "hold", 1), ("question", "hold", 8), ("question", "unlabelled", 3),
        ("blocked", "running", 2 + 1), ("blocked", "hold", 1), ("blocked", "unlabelled", 0.5),
        ("tracking", "unlabelled", 0.5), ("epic", "hold", 2 + 10), ("epic", "ready", 3),
        ("tracking", "hold", 4 + 7 * 24), ("tracking", "ready", 7 * 24)]}
    want = {key("factory_issue_state_seconds", **sk, **{"class": c, "state": s}): v for (c, s), v in seconds.items()}
    open_now = {("none", "ready"): 1, ("none", "hold"): 2, ("none", "running"): 1, ("question", "unlabelled"): 1, ("tracking", "hold"): 2,
                ("epic", "hold"): 1}
    want |= {key("factory_issues", **sk, **{"class": c, "state": s}): open_now.get((c, s), 0)
             for c in ("epic", "question", "needs-owner", "blocked", "tracking", "none")
             for s in ("ready", "running", "hold", "parked", "unlabelled")}
    want |= {key("factory_issue_rework_rounds", **sk, issue="1"): 1,
             key("factory_issue_rework_rounds", **sk, issue="3"): 0,
             key("factory_triage_relabels", **sk): 6,
             key("factory_outcomes_source_failed", source="skills-issues"): 0,
             key("factory_outcomes_source_truncated", source="skills-issues"): 0,
             key("factory_outcomes_source_truncated", source="skills-issue-timeline"): 1,
             key("factory_outcomes_source_failed", source="nixos-config-issues"): 1,
             key("factory_outcomes_source_failed", source="herman-issues"): 1}
    got = {k: v for k, v in rows.items() if k.startswith(("factory_issue", "factory_triage")) or "-issue" in k}
    check(got == want, "issue states from the label timeline: seconds per (class, state) at each moment within the "
          "window, none after a close; the latest-added state label winning an overlap, unlabelled without one; open "
          "counts by current class and state, 0 where empty; rework as ready to running after the first entry, in the "
          "window; a relabel, in the window, as one class label swapped for another in one group after a pool label, "
          "or ready to hold before running; a failed issues query leaves its series out and is marked failed, a "
          "timeline past 100 items marks <repo>-issue-timeline truncated and leaves its issue out "
          f"(extra {sorted(set(got) - set(want))}, wrong "
          f"{ {k: (got.get(k), v) for k, v in want.items() if got.get(k) != v} })")


def check_host_git_config(exe, tmp, src):
    home = tmp / "home"
    (home / ".config" / "git").mkdir(parents=True)
    remote = f"file://{src}"
    subprocess.run(["git", "config", "--file", str(home / ".config" / "git" / "config"),
                    "url.file:///nonexistent/.insteadOf", remote], check=True)
    clone, state = tmp / "hostcfg.git", tmp / "hostcfg-state"
    state.mkdir()
    for op in ("clone", "fetch"):
        out = tmp / "out" / f"hostcfg-{op}.prom"
        r = run(exe, tmp, tmp / "deploy", clone, state, out, "nixos-config", "--remote", remote, home=home)
        rows = series(out.read_text() if out.exists() else "")
        check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="git")) == 0 and clone.exists(),
              f"the {op} ignores the host user's git config, whose insteadOf rewrites the remote to an unreachable URL"
              f" (lenovo's owner config rewrites https://github.com/sammasak/ to ssh) ({r.stderr[-300:]})")
    out = tmp / "out" / "unreachable.prom"
    r = run(exe, tmp, tmp / "deploy", tmp / "unreachable.git", state, out, "nixos-config",
            "--remote", "file:///nonexistent/repo")
    rows = series(out.read_text() if out.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="git")) == 1
          and "factory-outcomes: git clone: rc " in r.stderr and not (tmp / "unreachable.git").exists()
          and not (tmp / "unreachable.git.part").exists(),
          f"an unreachable remote marks the git source failed, names the op and rc and leaves no clone ({r.stderr[-300:]})")


def check_git_hangs(fo, tmp):
    real = fo.subprocess.run
    for exc in (fo.subprocess.TimeoutExpired(["git"], 150), FileNotFoundError("git")):
        def raising(cmd, *a, exc=exc, **k):
            if "clone" in cmd:
                pathlib.Path(cmd[-1]).mkdir(exist_ok=True)
            raise exc
        fo.subprocess.run = raising
        try:
            got = (fo.refresh(tmp / "hang.git", "file:///x"), fo.refresh(tmp, "file:///x"),
                   fo.has(tmp / "hang.git", "0" * 40), fo.contained(tmp / "hang.git", "0" * 40, "1" * 40),
                   (tmp / "hang.git").exists())
        except Exception as e:
            got = e
        finally:
            fo.subprocess.run = real
        check(got == (False, False, False, None, False),
              f"git raising {type(exc).__name__} is a failed source, not a crashed run or a half clone ({got!r})")


def check_clone_paths(fo, tmp, src):
    cwd = os.getcwd()
    (tmp / "rel").mkdir()
    os.chdir(tmp)
    try:
        got = fo.refresh(pathlib.Path("rel/c.git"), str(src))
    finally:
        os.chdir(cwd)
    check(got and (tmp / "rel" / "c.git").is_dir() and not (tmp / "rel" / "rel").exists(),
          f"a relative --clone clones beside itself, not under its own parent again ({got})")
    real = pathlib.Path.rename
    def failing(self, target):
        raise OSError("raced")
    pathlib.Path.rename = failing
    try:
        got = fo.refresh(tmp / "raced.git", str(src))
    except Exception as e:
        got = e
    finally:
        pathlib.Path.rename = real
    check(got is False and not (tmp / "raced.git").exists(),
          f"a clone whose rename into place fails is a failed source, not a crashed run ({got!r})")


def check_deadline(exe, tmp):
    """--deadline-seconds on the CLI, over check_run's fixtures, records and clone: a fake gh and git on PATH log each
    call, with the time it starts, to CALL_LOG and sleep GH_SLEEP per gh page (GH_SLEEP_ISSUES, if set, per issues page) or GIT_SLEEP per git call whose op
    GIT_SLOW names (fetch unless set). A run's time counts from its first call (from its launch when it makes none), so
    the interpreter's start-up is not charged to the deadline."""
    (tmp / "slowbin").mkdir()
    for name, body in (("gh", SLOW_GH), ("git", f"REAL_GIT = {shutil.which('git')!r}\n" + SLOW_GIT)):
        (tmp / "slowbin" / name).write_text(f"#!{sys.executable}\n" + body)
        (tmp / "slowbin" / name).chmod(0o755)
    deploy, clone = tmp / "deploy", tmp / "clone.git"

    def timed(name, repos, deadline, *extra, at=clone, **env):
        log, state, out = tmp / f"calls-{name}.log", tmp / f"deadline-{name}", tmp / "out" / f"deadline-{name}.prom"
        state.mkdir()
        start = time.time()
        r = run(exe, tmp, deploy, at, state, out, repos, "--deadline-seconds", str(deadline), *extra, bindir="slowbin",
                more={"CALL_LOG": str(log), **{k: str(v) for k, v in env.items()}})
        end = time.time()
        logged = [line.split(" ", 1) for line in log.read_text().splitlines()] if log.exists() else []
        took = end - (float(logged[0][0]) if logged else start)
        return r, took, [c for _, c in logged], series(out.read_text() if out.exists() else "")

    failed, truncated = "factory_outcomes_source_failed", "factory_outcomes_source_truncated"
    r, took, calls, rows = timed("gh", "nixos-config,skills", 6, GH_SLEEP=20)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="nixos-config")) == 1
          and rows.get(key(failed, source="skills")) == 1 and not any('repo="skills"' in k for k in rows)
          and not {key(truncated, source="nixos-config"), key(truncated, source="skills")} & rows.keys()
          and rows.get(key(failed, source="nixos-config-issues")) == 1 and rows.get(key(failed, source="skills-issues")) == 1
          and [c for c in calls if c.startswith("gh")] == ["gh name=nixos-config states[]=OPEN"]
          and calls[-1:] == ["gh name=nixos-config states[]=OPEN"],
          f"a gh that sleeps 20 s past a 6 s deadline is cut at the deadline: the run exits by the deadline plus 5 s, writes"
          f" the textfile with nixos-config's issues cut and failed, its PRs and skills, never read, failed too (neither"
          f" truncated), and starts no later gh (nixos-config's PRs, skills) or git call ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("pages", "nixos-config", 8, GH_SLEEP=4.5, GH_SLEEP_ISSUES=0)
    gh = [c for c in calls if c.startswith("gh") and "states[]=" not in c]
    check(r.returncode == 0 and took < 13 and rows.get(key(failed, source="nixos-config")) == 1
          and not any('repo="nixos-config"' in k for k in rows)
          and key(truncated, source="nixos-config") not in rows
          and gh in (["gh name=nixos-config"], ["gh name=nixos-config", "gh name=nixos-config after=c1"])
          and calls[-1:] == gh[-1:],
          f"one deadline for the whole run, not per call: two 4.5 s pages that each fit an 8 s deadline but together pass it"
          f" leave nixos-config failed (not truncated) with no series from its first page, the second page cut at the"
          f" deadline (or, on a slow start, not begun) and no call started after it ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("git", "nixos-config", 6, GIT_SLEEP=20)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="git")) == 1
          and rows.get(key(failed, source="nixos-config")) == 1 and calls == ["git fetch"],
          f"git is bounded as gh is: a fetch that sleeps 20 s past a 6 s deadline is cut at it, the run exits by the deadline"
          f" plus 5 s with the git source failed and nixos-config, never read, failed too, and starts no git or gh call"
          f" after it ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("clone", "nixos-config", 6, "--remote", str(clone), at=tmp / "fresh.git", GIT_SLEEP=20,
                                 GIT_SLOW="clone")
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="git")) == 1
          and rows.get(key(failed, source="nixos-config")) == 1 and calls == ["git clone"],
          f"so is a first clone, despite its own 150 s cap: one that sleeps 20 s past a 6 s deadline is cut at it, the run"
          f" exits by the deadline plus 5 s with the git source and nixos-config failed and starts no git or gh call after"
          f" it ({took:.1f} s,"
          f" rc {r.returncode}, { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("merge-base", "nixos-config", 8, GIT_SLEEP=20, GIT_SLOW="merge-base")
    check(r.returncode == 0 and took < 13 and rows.get(key(failed, source="nixos-config")) == 0
          and calls.count("git merge-base") == 1 and calls[-1:] == ["git merge-base"],
          f"so is a merge-base check: the first one, sleeping 20 s past an 8 s deadline after the fetch and the gh page, is"
          f" cut at it as unknown containment, so nixos-config is not failed, the run still writes the textfile by the"
          f" deadline plus 5 s, and starts no git or gh call after it"
          f" ({took:.1f} s, rc {r.returncode}, { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls},"
          f" {r.stderr[-300:]})")

    texts, rcs = [], []
    for name, extra in (("plain", ()), ("flagged", ("--deadline-seconds", "60"))):
        state, out = tmp / f"intime-{name}", tmp / "out" / f"intime-{name}.prom"
        state.mkdir()
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills,herman", *extra)
        rcs.append((r.returncode, r.stderr[-200:]))
        texts.append(out.read_text() if out.exists() else None)
    rows = series(texts[0] or "")
    written = {k.split("{")[0] for k in rows} - MAIN_METRICS
    own = {k for k in rows if k.startswith("factory_outcomes_")}
    want = {key(failed, source=s) for s in ("git", "prometheus", "nixos-config", "skills", "herman")} \
        | {key("factory_outcomes_source_truncated", source=s) for s in ("nixos-config", "skills")} \
        | {key("factory_outcomes_deploy_unknown", host=h) for h in ("acer-swift", "msi-ms7758", "black-pi", "lenovo")} \
        | {key(failed, source=f"{s}-issues") for s in ("nixos-config", "skills", "herman")} \
        | {key("factory_outcomes_source_truncated", source=s) for s in ("skills-issues", "skills-issue-timeline")} \
        | {"factory_outcomes_last_run_timestamp_seconds"}
    check([rc for rc, _ in rcs] == [0, 0] and texts[0] is not None and texts[0] == texts[1] and not written
          and own == want,
          f"a run that finishes in time writes the same textfile with --deadline-seconds 60 as without it, and no series"
          f" main's program did not write: no new metric, and its own factory_outcomes_ series only for the sources and"
          f" hosts main's program writes ({rcs}, new {sorted(written)}, extra {sorted(own - want)}, missing"
          f" {sorted(want - own)})")


def check_default_deadline(exe, fo, tmp):
    """main() without --deadline-seconds, its git and gh calls made through subprocess.run with timeout=, on a clock
    (time.monotonic, perf_counter, time and clock_gettime, their _ns forms, and the program's datetime.now) that only
    the fake subprocess.run moves: 50 s on the fetch (or the clone, when there is none yet), none on the deploy record's
    cat-file, 150 s on nixos-config's gh call, 19.7 s on skills' and 30 s on each later call. While the default 220 s
    has room each call gets its own cap (clone 150, other git 60, gh 120); then skills' gh call gets the 20 s left and
    herman's the 0.3 s left (no floor, no rounding), and no call starts after that, pi-harness's gh call included."""
    deploy = tmp / "clock-deploy"
    deploy.mkdir()
    (deploy / "acer-swift.sha").write_text("a" * 40 + "\n")
    for first, cap in (("fetch", 60), ("clone", 150)):
        clone, state, out = tmp / f"clock-{first}.git", tmp / f"clock-{first}", tmp / "out" / f"clock-{first}.prom"
        state.mkdir()
        if first == "fetch":
            clone.mkdir()
        calls, moved = [], [0.0]
        base = (time.monotonic(), time.time())
        clock = (lambda: base[0] + moved[0]), (lambda: base[1] + moved[0])
        pick = {time.CLOCK_REALTIME: clock[1]}.get
        fakes = {"monotonic": clock[0], "perf_counter": clock[0], "time": clock[1],
                 "clock_gettime": lambda c: pick(c, clock[0])(),
                 "clock_gettime_ns": lambda c: int(pick(c, clock[0])() * 1e9),
                 "monotonic_ns": lambda: int(clock[0]() * 1e9), "perf_counter_ns": lambda: int(clock[0]() * 1e9),
                 "time_ns": lambda: int(clock[1]() * 1e9)}
        real = {n: getattr(time, n) for n in fakes}, subprocess.run

        def fake(cmd, *a, timeout=None, **k):
            op = next((w for w in ("fetch", "clone", "cat-file", "merge-base", "graphql") if w in cmd), cmd[0])
            calls.append((op, timeout))
            moved[0] += {1: 50, 2: 0, 3: 150, 4: 19.7}.get(len(calls), 30)
            return subprocess.CompletedProcess(cmd, 1, "", "fake")

        class Now(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(clock[1](), tz)

        path = os.environ["PATH"]
        for n, f in fakes.items():
            setattr(time, n, f)
        subprocess.run = fake
        try:
            os.environ["PATH"] = f"{tmp / 'bin'}:{path}"
            m = load(exe)
            if getattr(m, "datetime", None) is datetime:
                m.datetime = Now
            rc = m.main(["--out", str(out), "--state", str(state), "--deploy-dir", str(deploy), "--clone", str(clone),
                         "--owner", "sammasak", "--repos", "nixos-config,skills,herman,pi-harness", "--deploy-repo",
                         "nixos-config", "--live-since", "2026-12-21T00:00:00Z", "--prometheus", "http://127.0.0.1:1",
                         "--probes", str(tmp / "probes.json"), "--now", NOW, "--remote", str(tmp / "no-remote.git")])
        except BaseException as e:
            rc = e
        finally:
            os.environ["PATH"] = path
            for n, f in real[0].items():
                setattr(time, n, f)
            subprocess.run = real[1]
            sys.modules["factory_outcomes"] = fo
        want = [(first, cap), ("cat-file", 60), ("graphql", 120), ("graphql", 20), ("graphql", 0.3)]
        check(rc == 0 and out.exists() and [op for op, _ in calls] == [op for op, _ in want]
              and all(isinstance(t, (int, float)) and abs(t - w) < 0.05 for (_, t), (_, w) in zip(calls, want)),
              f"the default deadline is 220 s after the run begins and each git and gh call gets the smaller of its own"
              f" cap and the time left, none once it is gone: with the {first} first, calls and timeouts {calls}, want"
              f" {want} (rc {rc!r})")


def check_promql(fo, tmp, promtool):
    """PROBES and BOOT on promtool: a name's value is its latest sample's own time (not the evaluation time), and 0
    when any of its series fails; BOOT is each node's boot time."""
    s = 'probe_success{job="inside-names",instance="%s",name="%s"}'
    spec = {"evaluation_interval": "1m", "tests": [{"interval": "1m", "input_series": [
        {"series": s % ("x", "fresh"), "values": "1 1 1 1"},
        {"series": s % ("x", "stale"), "values": "1 1 _ _"},
        {"series": s % ("x", "split"), "values": "1 1 1 1"},
        {"series": s % ("y", "split"), "values": "1 1 1 0"},
        {"series": s % ("x", "down"), "values": "1 1 1 0"},
        {"series": 'node_boot_time_seconds{job="node-exporter",instance="a",node="n1"}', "values": "500 500 500 500"}],
        "promql_expr_test": [
            {"expr": fo.PROBES, "eval_time": "3m", "exp_samples": [
                {"labels": '{name="fresh"}', "value": 180}, {"labels": '{name="stale"}', "value": 60},
                {"labels": '{name="split"}', "value": 0}, {"labels": '{name="down"}', "value": 0}]},
            {"expr": fo.BOOT, "eval_time": "3m", "exp_samples": [{"labels": '{node="n1"}', "value": 500}]}]}]}
    f = tmp / "promql-test.json"
    f.write_text(json.dumps(spec))
    r = subprocess.run([promtool, "test", "rules", str(f)], capture_output=True, text=True, check=False)
    check(r.returncode == 0, f"PROBES gives a name its latest sample's own time (stale: 60 at 3m) and 0 when one of its "
          f"series fails; BOOT each node's boot time, on promtool ({r.stdout[-600:]} {r.stderr[-300:]})")


def check_markers(fo, tmp):
    """emit(): a Live: FAIL or a text-only `none` PASS settles a recent nixos-config merge; a PASS naming a host does not."""
    loop = fo.Loop({"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
                    "lenovo": {"node": "lenovo", "probes": ["b"], "scheduled": False}}, {}, {}, tmp)
    got = {}
    for name, body in [("none", ""), ("fail", "Live: FAIL (abcdef1) acer-swift curl"),
                       ("text-only", "Live: PASS (abcdef1) none text-only"), ("host", "Live: PASS (abcdef1) acer-swift curl")]:
        pr = {"number": 1, "createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z", "state": "MERGED",
              "mergeCommit": {"oid": "abcdef1" + "0" * 33}, "body": "",
              "comments": {"nodes": [{"body": body, "createdAt": "2026-12-21T10:00:00Z"}] if body else []}}
        out = fo.Out()
        fo.emit(out, "nixos-config", pr, {}, tmp, fo.State({}, set()), fo.epoch("2026-12-21T00:00:00Z"), loop)
        got[name] = sorted(r.split('host="')[1].split('"')[0] for r in out.rows.get("factory_pr_awaiting_live_timestamp_seconds", []))
    check(got == {"none": ["acer-swift"], "fail": [], "text-only": [], "host": ["acer-swift"]},
          f"a recent merge awaits live on its scheduled hosts only; a FAIL or a `none` PASS settles it, a PASS naming a host does not ({got})")


def check_loop(exe, fo, tmp, src, shas):
    """PR 102 (merge c4, 2026-12-21T09:00Z) through skipped, pending-reboot, stale, equal-time, pre-boot, no-boot and
    live runs, then a Prometheus that refuses."""
    c1, c2, c3, c4 = shas
    clone, deploy, state, out = tmp / "loop.git", tmp / "loop-deploy", tmp / "loop-state", tmp / "loop" / "factory.prom"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(clone)], check=True, env={**os.environ, **GIT_ENV})
    for d in (deploy, state, out.parent):
        d.mkdir()
    a = Prometheus.answers
    a["queries"] = {fo.PROBES: ("name", "probes"), fo.BOOT: ("node", "boot")}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Prometheus)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"

    def record(host, sha, at):
        (deploy / f"{host}.sha").write_text(sha + "\n")
        os.utime(deploy / f"{host}.sha", (at, at))

    def step(what, probes, boot, want, failed=0):
        a.update(probes=probes, boot=boot)
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config", prometheus=url)
        rows = series(out.read_text() if out.exists() else "")
        got = {k.split("{")[0].removeprefix("factory_pr_").removesuffix("_live_timestamp_seconds") + "@"
               + k.split('host="')[1].split('"')[0]: v for k, v in rows.items()
               if 'pr="102"' in k and ("awaiting" in k or "verified" in k)}
        src_failed = rows.get(key("factory_outcomes_source_failed", source="prometheus"))
        check(r.returncode == 0 and got == want and src_failed == failed, f"{what} ({got}, prometheus failed {src_failed}, {r.stderr[-300:]})")

    up = {"acer-swift": 1797000000, "black-pi": 1797000000, "lenovo-21CB001PMX": 1797850300}
    names = ("alloy-http", "gateway-admin", "prometheus", "ntfy")
    record("acer-swift", c3, 1797850000)
    record("black-pi", c4, 1797850100)
    record("lenovo", c4, 1797850200)
    (deploy / "black-pi.boot").write_text("staged\n")
    step("a skipped deploy (acer's record lacks c4) and a pending reboot (black-pi.boot) leave 102 outstanding; lenovo, "
         "rebooted after its record, is live at its probe's sample time and awaits nothing unscheduled",
         dict.fromkeys(names, 1797850500), up,
         {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500})
    record("acer-swift", "0" * 40, 1797850000)
    step("a record the clone lacks is unknown containment, never live, though acer's probes passed after it",
         dict.fromkeys(names, 1797850500), up,
         {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500})
    (deploy / "black-pi.boot").unlink()
    record("acer-swift", c4, 1797851000)
    step("acer's probes sampled before its new record, black-pi's sampled exactly at its record (not later): neither is live",
         {**dict.fromkeys(names, 1797850500), "prometheus": 1797850100}, up,
         {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500})
    step("black-pi's probe passed after its record but before its boot: not live; one failing acer probe (0) keeps acer out",
         {**dict.fromkeys(names, 1797851100), "gateway-admin": 0}, {**up, "black-pi": 1797851200},
         {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500})
    step("a probe name missing from Prometheus never passed, though its host's boot and other probes are later: not live, "
         "and Prometheus is marked failed",
         {"alloy-http": 1797851300, "ntfy": 1797851300}, {**up, "black-pi": 1797851200},
         {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500}, failed=1)
    step("a node with no boot reading is never live, and the partial answer marks Prometheus failed; acer is live at its "
         "earliest probe sample",
         {**dict.fromkeys(names, 1797851300), "gateway-admin": 1797851350}, {k: v for k, v in up.items() if k != "black-pi"},
         {"verified@acer-swift": 1797851300, "awaiting@black-pi": 1797843600, "verified@lenovo": 1797850500}, failed=1)
    step("black-pi goes live once its probe passed after its boot; a host's stamp is its earliest probe sample",
         {"alloy-http": 1797851700, "gateway-admin": 1797851600, "prometheus": 1797851400, "ntfy": 1797851700},
         {**up, "black-pi": 1797851200},
         {"verified@acer-swift": 1797851300, "verified@black-pi": 1797851400, "verified@lenovo": 1797850500})
    a["down"] = True
    step("a Prometheus that refuses is a failed source; live stamps already found stay", {}, {},
         {"verified@acer-swift": 1797851300, "verified@black-pi": 1797851400, "verified@lenovo": 1797850500}, failed=1)
    a["down"] = False
    server.shutdown()


def check_write_atomic(exe, tmp):
    """write_atomic() on failures the kernel makes, whatever call writes or renames, each call in a child (WRITE_ATOMIC,
    umask 077, 30 s) that reports what it raised, SystemExit included: a rename onto an existing directory fails with
    EISDIR, and a write past RLIMIT_FSIZE (SIGXFSZ ignored) with EFBIG, at the write or the close; a success, new and
    over a 0600 target; then main() under umask 077 whose --out is a directory, with its own fake gh."""
    def left(d):
        def body(p):
            if not stat.S_ISREG(p.lstat().st_mode):
                return sorted(os.listdir(p)) if p.is_dir() else None
            return p.read_text() if p.stat().st_size <= 200 else f"<{p.stat().st_size} bytes>"
        return sorted((p.name, oct(stat.S_IMODE(p.lstat().st_mode)), body(p)) for p in d.iterdir())

    def real(name):
        return os.path.realpath(name) if isinstance(name, str) else None

    def child(case, path, text=""):
        try:
            r = subprocess.run([sys.executable, "-I", "-B", "-c", WRITE_ATOMIC, exe, case, str(path), text],
                               capture_output=True, text=True, check=False, timeout=30)
        except subprocess.TimeoutExpired as e:
            return f"killed after {e.timeout} s"
        try:
            return json.loads(r.stdout.splitlines()[-1]) if r.returncode == 0 else f"rc {r.returncode}"
        except (ValueError, IndexError):
            return f"rc {r.returncode}, stdout {r.stdout[-200:]!r}, stderr {r.stderr[-300:]!r}"

    d = tmp / "write-atomic-replace"
    (d / "factory.prom").mkdir(parents=True)
    e = child("rename", d / "factory.prom", "x 1\n")
    want, temp = real(str(d / "factory.prom")), real(e["filename"]) if isinstance(e, dict) else None
    own = (temp is not None and e["type"] == "IsADirectoryError" and e["errno"] == errno.EISDIR
           and os.path.dirname(temp) == real(str(d)) and temp != want and real(e["filename2"]) == want
           and e["cause"] is None and e["context"] is None)
    check(own and [(n, c) for n, _, c in left(d)] == [("factory.prom", [])],
          f"when the rename fails (the target is an existing directory) write_atomic removes its temp file and raises"
          f" the rename's own OSError to the caller, not a new, wrapped or swallowed one: IsADirectoryError, errno"
          f" EISDIR, naming the temp beside the target and the target (raised {e!r}; left {left(d)})")

    d = tmp / "write-atomic-fsize"
    d.mkdir()
    (d / "factory.prom").write_text("old\n")
    (d / "factory.prom").chmod(0o644)
    e = child("fsize", d / "factory.prom")
    check(isinstance(e, dict) and e["oserror"] and e["errno"] == errno.EFBIG and e["cause"] is None
          and left(d) == [("factory.prom", "0o644", "old\n")],
          f"when writing the text fails (64 KiB past a 4 KiB RLIMIT_FSIZE) write_atomic removes its temp file and"
          f" raises the OSError (EFBIG), not wrapped, to the caller, the old target untouched (raised {e!r};"
          f" left {left(d)})")

    text = "# HELP x y\n# TYPE x gauge\nx 1\n"
    got = {}
    for name, old in (("new", None), ("over", "stale\n")):
        d = tmp / f"write-atomic-{name}"
        d.mkdir()
        if old is not None:
            (d / "factory.prom").write_text(old)
            (d / "factory.prom").chmod(0o600)
        e = child("ok", d / "factory.prom", text)
        got[name] = left(d) if e is None else e
    want = [("factory.prom", "0o644", text)]
    check(got == {"new": want, "over": want},
          f"a successful write still leaves only the target file in the directory, mode 0644 with the exact text, under"
          f" umask 077 and over a 0600 target ({got})")

    d = tmp / "write-atomic-cli"
    state, out = d / "state", d / "out" / "factory.prom"
    for p in (state, out, d / "deploy", d / "bin"):
        p.mkdir(parents=True)
    (d / "bin" / "gh").write_text(f"#!{sys.executable}" + FAKE_GH)
    (d / "bin" / "gh").chmod(0o755)
    mask = os.umask(0o077)
    try:
        r = run(exe, tmp, d / "deploy", d / "clone.git", state, out, "herman", "--remote", "file:///nonexistent/repo",
                bindir="write-atomic-cli/bin")
    finally:
        os.umask(mask)
    got = {"state": [(n, m) for n, m, _ in left(state)], "out": left(out.parent)}
    check(r.returncode == 1 and "factory-outcomes: cannot write: [Errno 21] Is a directory" in r.stderr
          and "Traceback" not in r.stderr and got["state"] == [("deployed.json", "0o644")]
          and [(n, c) for n, _, c in got["out"]] == [("factory.prom", [])],
          f"a run under umask 077 whose --out is a directory writes its state file alone, mode 0644, reports `cannot"
          f" write: [Errno 21] Is a directory` and exits 1, leaving no temp file beside the state file or the textfile"
          f" (rc {r.returncode}, {r.stderr[-300:]!r}, left {got})")


def check_state_file(fo, tmp):
    """load_state on hand-written files under tmp/state-file: each malformed one keeps valid entries beside its bad part,
    so an empty State differs from a partial load or from dropping just the bad entry."""
    d = tmp / "state-file"
    d.mkdir()

    def read(name, data):
        path = d / f"{name.replace(' ', '-')}.json"
        if data is not None:
            path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                s = fo.load_state(path)
            got = ({k: (type(v).__name__, v) for k, v in s.deployed.items()}, type(s.hosts).__name__,
                   sorted((type(h).__name__, h) for h in s.hosts), {k: (type(v).__name__, v) for k, v in s.live.items()})
        except BaseException as e:
            got = f"raised {type(e).__name__}: {e}"
        return got, out.getvalue(), err.getvalue(), f"factory-outcomes: {path} malformed, read as empty"

    a, b, n, live_key = "nixos-config#101@acer-swift", "nixos-config#110@lenovo", "nixos-config#104@lenovo", "nixos-config#102@lenovo"
    deployed, hosts, live = {a: 1797850000, b: None}, ["acer-swift", "lenovo"], {live_key: 1797850500}
    whole = {"deployed": deployed, "hosts": hosts, "live": live}
    empty = ({}, "set", [], {})
    shaped = ({a: ("float", 1797850000.0), b: ("NoneType", None)}, "set", [("str", h) for h in hosts],
              {live_key: ("float", 1797850500.0)})
    values = (("a numeric string", "1797860000"), ("a word", "soon"), ("true", True), ("false", False), ("a list", [1797860000]),
              ("an object", {"at": 1797860000}))
    groups = {
        "deployed is not an object": [(f"deployed {w}", {**whole, "deployed": v}) for w, v in
                                      (("a list", [[a, 1797850000]]), ("a string", a), ("a number", 1797850000), ("null", None))],
        "deployed, old flat form or live stamps are strings (numeric ones too), booleans, lists or objects, not numbers":
            [(f"deployed value {w}", {**whole, "deployed": {**deployed, n: v}}) for w, v in values]
            + [(f"flat value {w}", {a: 1797850000, n: v}) for w, v in values]
            + [(f"live value {w}", {**whole, "live": {**live, n: v}}) for w, v in values]
            + [("deployed with three bad values", {**whole, "deployed": {**deployed, n: "soon", "x#1@lenovo": True, "x#2@lenovo": [1]}}),
               ("every part bad", {"deployed": [], "hosts": "acer-swift", "live": 5})],
        "hosts or live has the wrong type": [(f"hosts {w}", {**whole, "hosts": v}) for w, v in
                                             (("a string", "acer-swift"), ("an object", dict.fromkeys(hosts, 1)), ("a number", 5), ("true", True))]
            + [(f"live {w}", {**whole, "live": v}) for w, v in
               (("a list", [[live_key, 1797850500]]), ("a string", live_key), ("a number", 1797850500), ("true", True))],
    }
    logged = {}
    for what, cases in groups.items():
        wrong = {}
        for name, data in cases:
            got, out, err, line = read(name, data)
            if got != empty:
                wrong[name] = got
            if out or err.splitlines() != [line]:
                logged[name] = (out[-120:], err[-200:])
        check(not wrong, f"a state file whose {what} yields an empty State, not a partial load, the bad entry dropped or an"
              f" error ({wrong})")
    check(not logged, f"each malformed state file, one with several bad values included, prints exactly one"
          f" `factory-outcomes: <path> malformed, read as empty` line to stderr and nothing to stdout ({logged})")

    well = [("old flat form", {a: 1797850000, n: 1797860000.5},
             ({a: ("float", 1797850000.0), n: ("float", 1797860000.5)}, "set", [("str", "acer-swift"), ("str", "lenovo")], {})),
            ("empty flat form", {}, empty),
            ("deployed and hosts", {"deployed": deployed, "hosts": [*hosts, "msi-ms7758"]},
             (shaped[0], "set", [*shaped[2], ("str", "msi-ms7758")], {})),
            ("deployed, hosts and live", whole, shaped),
            ("empty current form", {"deployed": {}, "hosts": [], "live": {}}, empty)]
    wrong = {}
    for name, data, want in well:
        got, out, err, _ = read(name, data)
        if (got, out, err) != (want, "", ""):
            wrong[name] = (got, out[-120:], err[-200:])
    check(not wrong, f"well-formed state files, the old flat form included, load exactly as before (int stamps as floats,"
          f" null kept in deployed, hosts a set of str) and print nothing ({wrong})")
    got, out, err, _ = read("missing", None)
    check((got, out, err) == (empty, "", ""), f"a missing state file, as on every first run, reads as empty and prints nothing"
          f" ({got}, {out[-120:]!r}, {err[-200:]!r})")

    wrong = {}
    for part, absent in (("hosts", (shaped[0], "set", [], shaped[3])), ("live", (*shaped[:3], {}))):
        for w, v in (("null", None), ("an empty string", ""), ("0", 0), ("false", False),
                     ("an empty list" if part == "live" else "an empty object", [] if part == "live" else {})):
            got, out, err, line = read(f"{part} {w}", {**whole, part: v})
            if not ((got, out, err.splitlines()) == (empty, "", [line]) or (got, out, err) == (absent, "", "")):
                wrong[f"{part} {w}"] = (got, out[-120:], err[-200:])
    check(not wrong, f"load_state never raises: a falsy hosts or live of the wrong type reads either as empty with the line"
          f" or, silently, as if the key were absent ({wrong})")
    wrong = {}
    for name, data in (("huge in deployed", {**whole, "deployed": {**deployed, n: 10 ** 400}}),
                       ("huge in the flat form", {a: 1797850000, n: 10 ** 400}),
                       ("null in live", {**whole, "live": {**live, n: None}}), ("null in the flat form", {a: 1797850000, n: None})):
        got, out, _, _ = read(f"stamp {name}", data)
        if isinstance(got, str) or out:
            wrong[name] = (got, out[-120:])
    check(not wrong, f"load_state never raises on a stamp that is a JSON integer too large for a float (1 and 400 zeros), in"
          f" deployed or in the old flat form, or on a null stamp in live or in the old flat form, and prints nothing on"
          f" stdout; what it then yields and whether it logs are left open ({wrong})")
    wrong = {}
    for name, data in (("an empty file", b""), ("cut-off JSON", b'{"deployed": {'), ("not JSON", b"soon"),
                       ("not UTF-8", b'\xff\xfe{"deployed": {}}'), ("a top-level list", json.dumps([[a, 1797850000]]).encode()),
                       ("a top-level string", b'"soon"'), ("a top-level number", b"1797850000"), ("top-level null", b"null")):
        got, out, err, _ = read(name, data)
        if (got, out) != (empty, ""):
            wrong[name] = (got, out[-120:])
    check(not wrong, f"a state file that is not a JSON object reads as empty, never raising, with nothing on stdout ({wrong})")


def check_state_file_run(exe, tmp):
    """A run over check_run's fixtures, records and clone from a state dir whose deployed.json is malformed, beside the
    same run from an empty state dir: reading it as empty means the same textfile and the same rewritten state."""
    deploy, clone = tmp / "deploy", tmp / "clone.git"

    def go(name, data=None):
        state, out = tmp / f"badstate-run-{name}", tmp / "out" / f"badstate-run-{name}.prom"
        state.mkdir()
        if data is not None:
            (state / "deployed.json").write_text(json.dumps(data))
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
        saved = state / "deployed.json"
        line = f"factory-outcomes: {saved} malformed, read as empty"
        return r, out.read_text() if out.exists() else None, saved.read_text() if saved.exists() else None, line

    r0, text0, saved0, _ = go("empty")
    check(r0.returncode == 0 and text0 is not None and saved0 is not None and "malformed, read as empty" not in r0.stderr,
          f"a run from an empty state dir exits 0, writes the textfile and the state, and logs nothing malformed"
          f" (rc {r0.returncode}, {r0.stderr[-300:]!r})")
    hosts = ["acer-swift", "lenovo", "msi-ms7758"]
    for name, data in (("deployed-list", {"deployed": [["nixos-config#101@acer-swift", 1797850000]], "hosts": hosts, "live": {}}),
                       ("numeric-string", {"deployed": {"nixos-config#101@acer-swift": "1797850000",
                                                        "nixos-config#104@lenovo": 1797860000}, "hosts": hosts, "live": {}}),
                       ("hosts-string", {"deployed": {"nixos-config#101@acer-swift": 1797850000}, "hosts": "acer-swift",
                                         "live": {}})):
        r, text, saved, line = go(name, data)
        lines = r.stderr.splitlines()
        check(r.returncode == 0 and text is not None and text == text0 and saved == saved0 and r.stdout == r0.stdout
              and lines.count(line) == 1 and not [x for x in lines if "malformed, read as empty" in x and x != line],
              f"a run whose deployed.json is malformed ({name}) completes: exit 0, one malformed line on stderr, and the"
              f" same textfile and rewritten state as the run from an empty state dir (rc {r.returncode}, same textfile"
              f" {text == text0}, same state {saved == saved0}, saved {(saved or '')[:200]!r}, stdout {r.stdout[-120:]!r},"
              f" stderr {r.stderr[-400:]!r})")


def main():
    exe = sys.argv[1]
    fo = load(exe)
    check_parsers(fo)
    listed = subprocess.run([exe, "--list"], capture_output=True, text=True, check=False)
    check(listed.returncode == 0 and listed.stdout.splitlines() == list(fo.METRICS),
          f"--list prints every metric it can write, one per line, for the dashboards check ({listed.returncode}, "
          f"{listed.stdout.splitlines()[:3]}, {listed.stderr[-200:]})")
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        src = tmp / "src"
        src.mkdir()
        shas = make_repo(src)
        check_containment(fo, src, shas)
        check_run(exe, tmp, src, shas)
        check_deadline(exe, tmp)
        check_promql(fo, tmp, sys.argv[2])
        check_markers(fo, tmp)
        check_loop(exe, fo, tmp, src, shas)
        check_host_git_config(exe, tmp, src)
        check_git_hangs(fo, tmp)
        check_clone_paths(fo, tmp, src)
        check_default_deadline(exe, fo, tmp)
        check_write_atomic(exe, tmp)
        check_state_file(fo, tmp)
        check_state_file_run(exe, tmp)
    finish()


if __name__ == "__main__":
    main()
