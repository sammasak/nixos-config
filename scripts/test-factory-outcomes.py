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
Run: python3 scripts/test-factory-outcomes.py FACTORY_OUTCOMES"""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "factory-outcomes"
NOW = "2026-12-21T12:00:00Z"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1"}
FAKE_GH = r'''
import os, pathlib, re, sys
args = sys.argv[1:]
query = next(a.split("=", 1)[1] for a in args if a.startswith("query="))
states = re.search(r"reviews\(last: 100, states: \[([A-Z_, ]*)\]\)", query)
if not states or sorted(states.group(1).split(", ")) != ["APPROVED", "CHANGES_REQUESTED", "COMMENTED"]:
    print("gh: the fixtures hold only submitted, undismissed reviews; the query must ask for exactly those states", file=sys.stderr)
    sys.exit(1)
selection = re.search(r"reviews\([^)]*\)\s*\{\s*nodes\s*\{([^{}]*)\}", query)
if not selection or "".join(selection.group(1).split()) != "bodycreatedAt:submittedAt":
    print("gh: a review's own createdAt is when its draft was started; the query must select exactly { body createdAt: submittedAt } so reviews sort with comments by submission", file=sys.stderr)
    sys.exit(1)
name = next(a.split("=", 1)[1] for a in args if a.startswith("name="))
after = [a.split("=", 1)[1] for a in args if a.startswith("after=")]
f = pathlib.Path(os.environ["FIXTURE_DIR"], name + ("@" + after[0] if after else "") + ".json")
if args[:2] != ["api", "graphql"] or not f.exists():
    print(f"gh: no fixture for {args}", file=sys.stderr)
    sys.exit(1)
sys.stdout.write(f.read_text())
'''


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


def run(exe, tmp, deploy, clone, state, out, repos, *extra):
    env = {**os.environ, "FIXTURE_DIR": str(tmp / "fx"), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", **GIT_ENV}
    return subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(state), "--deploy-dir", str(deploy),
                           "--clone", str(clone), "--owner", "sammasak", "--repos", repos, "--deploy-repo", "nixos-config",
                           "--days", "14", "--now", NOW, "--live-since", "2026-12-21T00:00:00Z", *extra], capture_output=True, text=True, env=env, timeout=60)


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
    pr112 = {**nc, "task": "none", "pr": "112", "harness": "claude", "model": "claude-opus-5-5"}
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
        key("factory_review_first_grade", **pr112): 4,
        key("factory_review_rounds", **pr112): 3,
        key("factory_review_reached", **pr112): 1,
        key("factory_pr_ready_timestamp_seconds", **pr112): 1797849000,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102): 1797843600,
        key("factory_pr_awaiting_live_timestamp_seconds", **sk7): 1797836400,
        key("factory_outcomes_source_failed", source="nixos-config"): 0,
        key("factory_outcomes_source_failed", source="skills"): 0,
        key("factory_outcomes_source_truncated", source="nixos-config"): 0,
        key("factory_outcomes_deploy_unknown", host="black-pi"): 1,
        key("factory_outcomes_deploy_unknown", host="acer-swift"): 0,
    }
    wrong = {k: (rows.get(k), v) for k, v in want.items() if rows.get(k) != v}
    check(not wrong, f"the fixture's series and values, the second page's PR 110, the closed PR 111 and PR 112's grade"
          f" posted as a PR review, after a review's 4 and an issue comment's 6, in time order, from a query that asks GitHub"
          f" for approving, change-requesting and commenting reviews only ({wrong}, {r.stderr[-800:]})")
    absent = [k for k in rows if 'repo="herman"' in k] + [k for k in rows if 'pr="50"' in k] \
        + [k for k in rows if 'pr="103"' in k and ("merged" in k or "deployed" in k)] \
        + [k for k in rows if 'pr="111"' in k and ("merged" in k or "ready" in k or "awaiting" in k)] \
        + [k for k in rows if "live" in k and 'result="fail"' in k] \
        + [k for k in rows if k.startswith("factory_pr_closed_timestamp_seconds") and 'pr="111"' not in k]
    check(not absent, f"no series for a failed repository, a PR out of the window, an open PR's merge, a closed PR's merge, readiness or awaited live, a superseded live marker, or a merged PR's close ({absent})")
    ready = sorted(k for k in rows if k.startswith("factory_pr_ready_timestamp_seconds{"))
    check(ready == sorted([key("factory_pr_ready_timestamp_seconds", **pr105), key("factory_pr_ready_timestamp_seconds", **pr112)]),
          f"ready to merge only for an open, non-draft PR whose newest verdict on its head (a short sha too) is 9 or more, from a comment or a PR review (112): not 103 (never 9), 106 (a later 6 on the head), 107 (draft), 108 (9 on an old head), 111 (closed) or a merged one ({ready})")
    awaiting = sorted(k for k in rows if k.startswith("factory_pr_awaiting_live_timestamp_seconds{"))
    check(awaiting == sorted([key("factory_pr_awaiting_live_timestamp_seconds", **pr102), key("factory_pr_awaiting_live_timestamp_seconds", **sk7)]),
          f"awaiting live only for a PR merged since --live-since with no Live: marker, deployed or not: not 101 (marked), 104 or 110 (merged before), an open or closed one ({awaiting})")

    record("acer-swift", c3, 1797850000)
    record("lenovo", c4, 1797860000)
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    rows = series(out.read_text())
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
    got = series(out.read_text()).get(key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"))
    check(r.returncode == 0 and got == 1797850000, f"a deploy's time is kept after the record is rewritten ({got}, {r.stderr[-300:]})")

    capped = tmp / "out" / "capped.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", capped, "nixos-config", "--max-pages", "1")
    rows = series(capped.read_text() if capped.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_truncated", source="nixos-config")) == 1
          and not any('pr="110"' in k for k in rows),
          f"a page cap that stops before the window's end marks the repository truncated ({ {k: v for k, v in rows.items() if 'truncated' in k} })")

    window = tmp / "out" / "window.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", window, "pi-harness", "--max-pages", "1")
    rows = series(window.read_text() if window.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="pi-harness")) == 0
          and rows.get(key("factory_outcomes_source_truncated", source="pi-harness")) == 0
          and any('pr="31"' in k for k in rows) and not any('pr="30"' in k for k in rows),
          f"a page reaching past the window's start ends the read: no next page is asked for and the page cap does not mark it"
          f" truncated ({ {k: v for k, v in rows.items() if 'source' in k} }, {r.stderr[-300:]})")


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
    finish()


if __name__ == "__main__":
    main()
