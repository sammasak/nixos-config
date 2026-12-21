"""pkgs/factory-outcomes on fixture GraphQL (scripts/fixtures/factory-outcomes), a fake gh and a real git repository:
a verdict is a whole `Grade: N/10 (head <sha>)` line, so a quoted or headless one is not; the first grade and the rounds
to reach 9 come from the verdicts in order; the newest `Live: PASS|FAIL (<sha>) <host>` line wins; harness and model are
whole `Harness:`/`Model:` lines with a known harness, else unknown; a nixos-config merge counts as deployed on a host
when it is an ancestor of /var/lib/deploy/<host>.sha in the cached clone, at that record's time, kept from the first
run that saw it; a sha the clone does not have is unknown, never a no; a repository whose query fails leaves its series
out and is marked failed; a PR not updated in the window is not read.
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
import os, pathlib, sys
args = sys.argv[1:]
name = next(a.split("=", 1)[1] for a in args if a.startswith("name="))
f = pathlib.Path(os.environ["FIXTURE_DIR"], name + ".json")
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


def check_parsers(fo):
    comments = json.loads((FIXTURES / "nixos-config.json").read_text())["data"]["repository"]["pullRequests"]["nodes"][0]["comments"]["nodes"]
    grades = fo.grades(comments)
    check([g.grade for g in grades] == [6, 9, 10] and grades[0].head == "1" * 40,
          f"only whole Grade: N/10 (head <sha>) lines are verdicts: a quoted one and one without a head are not ({grades})")
    r = fo.review(grades)
    check((r.first, r.rounds, r.reached) == (6, 2, True), f"first grade 6, 9 reached in round 2 ({r})")
    r = fo.review([fo.Grade(7, "6" * 40, "a"), fo.Grade(8, "7" * 40, "b")])
    check((r.first, r.rounds, r.reached) == (7, 2, False), f"never 9: rounds so far, not reached ({r})")
    check(fo.review([]) is None, "no verdict, no review")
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


def run(exe, tmp, deploy, clone, state, out, repos):
    env = {**os.environ, "FIXTURE_DIR": str(tmp / "fx"), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", **GIT_ENV}
    return subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(state), "--deploy-dir", str(deploy),
                           "--clone", str(clone), "--owner", "sammasak", "--repos", repos, "--deploy-repo", "nixos-config",
                           "--days", "14", "--now", NOW, "--live-since", "2026-12-21T00:00:00Z"], capture_output=True, text=True, env=env, timeout=60)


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
    records = {"acer-swift": (c3, 1797770000), "msi-ms7758": (c1, 1797770100), "black-pi": ("f" * 40, 1797770200),
               "lenovo": (c4, 1797850000)}
    for host, (sha, at) in records.items():
        (deploy / f"{host}.sha").write_text(sha + "\n")
        os.utime(deploy / f"{host}.sha", (at, at))
    state, out = tmp / "state", tmp / "out" / "factory.prom"
    state.mkdir()
    out.parent.mkdir()
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills,herman")
    check(r.returncode == 0 and out.exists(), f"a run with one failing repository still writes the file (rc {r.returncode}: {r.stderr[-400:]})")
    rows = series(out.read_text() if out.exists() else "")
    nc = {"repo": "nixos-config"}
    pr101 = {**nc, "task": "90", "pr": "101", "harness": "claude", "model": "claude-opus-5-5"}
    pr102 = {**nc, "task": "none", "pr": "102", "harness": "unknown", "model": "unknown"}
    pr103 = {**nc, "task": "95", "pr": "103", "harness": "unknown", "model": "unknown"}
    sk7 = {"repo": "skills", "task": "3", "pr": "7", "harness": "pi", "model": "homelab/local"}
    pr105 = {**nc, "task": "none", "pr": "105", "harness": "claude", "model": "claude-opus-5-5"}
    want = {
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
        key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"): 1797770000,
        key("factory_pr_deployed_timestamp_seconds", **pr101, host="lenovo"): 1797850000,
        key("factory_pr_deployed_timestamp_seconds", **pr102, host="lenovo"): 1797850000,
        key("factory_pr_merged_timestamp_seconds", **sk7): 1797836400,
        key("factory_review_rounds", **sk7): 1,
        key("factory_outcomes_source_failed", source="herman"): 1,
        key("factory_pr_ready_timestamp_seconds", **pr105): 1797849000,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102): 1797843600,
        key("factory_pr_awaiting_live_timestamp_seconds", **sk7): 1797836400,
        key("factory_outcomes_source_failed", source="nixos-config"): 0,
        key("factory_outcomes_source_failed", source="skills"): 0,
        key("factory_outcomes_deploy_unknown", host="black-pi"): 1,
        key("factory_outcomes_deploy_unknown", host="acer-swift"): 0,
    }
    wrong = {k: (rows.get(k), v) for k, v in want.items() if rows.get(k) != v}
    check(not wrong, f"the fixture's series and values ({wrong})")
    absent = [k for k in rows if 'pr="102"' in k and 'host="acer-swift"' in k] + [k for k in rows if 'host="msi-ms7758"' in k and "deployed" in k] \
        + [k for k in rows if 'host="black-pi"' in k and "deployed" in k] + [k for k in rows if 'repo="herman"' in k] \
        + [k for k in rows if 'pr="50"' in k] + [k for k in rows if 'repo="skills"' in k and "deployed" in k] \
        + [k for k in rows if 'pr="103"' in k and ("merged" in k or "deployed" in k)] \
        + [k for k in rows if "live" in k and 'result="fail"' in k]
    ready = sorted(k for k in rows if k.startswith("factory_pr_ready_timestamp_seconds{"))
    check(ready == [key("factory_pr_ready_timestamp_seconds", **pr105)],
          f"ready to merge only for an open, non-draft PR whose newest verdict on its head (a short sha too) is 9 or more: not 103 (never 9), 106 (a later 6 on the head), 107 (draft), 108 (9 on an old head) or a merged one ({ready})")
    awaiting = sorted(k for k in rows if k.startswith("factory_pr_awaiting_live_timestamp_seconds{"))
    check(awaiting == sorted([key("factory_pr_awaiting_live_timestamp_seconds", **pr102), key("factory_pr_awaiting_live_timestamp_seconds", **sk7)]),
          f"awaiting live only for a PR merged since --live-since with no Live: marker, deployed or not: not 101 (marked), 104 (merged before), an open one ({awaiting})")
    check(not any(k.startswith("factory_pr_opened_timestamp_seconds") for k in rows), "stage 4 (PR opened) is cut: no factory_pr_opened_timestamp_seconds")
    check(not absent, f"no series for a merge the record lacks, an unknown sha, a failed repository, a PR out of the window, another repository's deploy, an open PR's merge or a superseded live marker ({absent})")
    os.utime(deploy / "acer-swift.sha", (1797900000, 1797900000))
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    rows = series(out.read_text())
    got = rows.get(key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"))
    check(r.returncode == 0 and got == 1797770000, f"a deploy's time is the record's time when a run first saw the merge in it, kept after the record is rewritten ({got}, {r.stderr[-300:]})")


def main():
    exe = sys.argv[1]
    fo = load(exe)
    check_parsers(fo)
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
