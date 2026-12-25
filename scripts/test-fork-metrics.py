#!/usr/bin/env python3
"""The fork collector (scripts/fork-metrics.py) against a fake gh that answers from fixtures keyed on its arguments,
the compare of the patch branch with the parent's default branch: a fork not behind synced at the run's time, one
behind whose oldest missing commit is newer than the merge base and one whose is older (the later of the two), and
each failure failing only its fork with exit 1: a parent mismatch, a failing gh, non-JSON, a compare without
ahead_by, a bool count, no or empty commits while behind, a date not ISO 8601 or without a zone, a hung gh. Then
label escaping, --list, a missing --owner and a --forks file that is not an object."""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "fork-metrics.py"
OWNER = "sammasak"
NOW = 1798000000


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


def repo(parent: str, default: str = "main") -> str:
    return json.dumps({"parent": {"full_name": parent, "default_branch": default}})


def compare(behind: object, ahead: object, base: str, commits: object = None) -> str:
    data: dict[str, object] = {"behind_by": ahead, "merge_base_commit": {"commit": {"committer": {"date": base}}}}
    if behind is not None:
        data["ahead_by"] = behind
    if commits is not None:
        data["commits"] = commits
    return json.dumps(data)


def commit(date: str) -> dict[str, object]:
    return {"commit": {"committer": {"date": date}}}


def epoch(date: str) -> int:
    return int(datetime.strptime(date, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def path(name: str, compared: str = "b...up:main") -> str:
    return f"repos/{OWNER}/{name}/compare/{compared}?per_page=1"


FIXTURES = {
    f"repos/{OWNER}/ARTEX": repo("BaaRai/ARTEX"),
    path("ARTEX", "homelab...BaaRai:main"):
        compare(2287, 0, "2026-11-20T07:28:05Z", [commit("2026-11-18T02:05:18Z")]),
    f"repos/{OWNER}/paddock": repo("Truespar/Paddock", "master"),
    path("paddock", "asus/integration-28f7234...Truespar:master"):
        compare(17, 9, "2026-11-01T00:00:00Z", [commit("2026-11-30T23:59:59Z")]),
    f"repos/{OWNER}/synced": repo("up/synced"),
    path("synced"): compare(0, 5, "2026-01-01T00:00:00Z"),
    f"repos/{OWNER}/moved": repo("someone/else"),
    f"repos/{OWNER}/garbled": repo("up/garbled"),
    path("garbled"): "<html>rate limited</html>",
    f"repos/{OWNER}/short": repo("up/short"),
    path("short"): compare(None, 1, "2026-12-01T00:00:00Z"),
    f"repos/{OWNER}/boolish": repo("up/boolish"),
    path("boolish"): compare(True, 1, "2026-12-01T00:00:00Z", [commit("2026-12-01T00:00:00Z")]),
    f"repos/{OWNER}/nocommits": repo("up/nocommits"),
    path("nocommits"): compare(3, 0, "2026-12-01T00:00:00Z"),
    f"repos/{OWNER}/emptycommits": repo("up/emptycommits"),
    path("emptycommits"): compare(3, 0, "2026-12-01T00:00:00Z", []),
    f"repos/{OWNER}/baddate": repo("up/baddate"),
    path("baddate"): compare(3, 0, "2026-12-01T00:00:00Z", [commit("yesterday")]),
    f"repos/{OWNER}/nozone": repo("up/nozone"),
    path("nozone"): compare(3, 0, "2026-12-01T00:00:00", [commit("2026-12-01T00:00:00Z")]),
    f"repos/{OWNER}/odd": repo("up/odd", "release 1.x"),
    path("odd", "feat/a%22b...up:release%201.x"): compare(0, 3, "2026-12-02T00:00:00Z"),
}


def fake(tmp: Path, name: str, body: str) -> Path:
    exe = tmp / name
    exe.write_text(f"#!{sys.executable}\n{body}")
    exe.chmod(0o755)
    return exe


def run(tmp: Path, forks: object, gh: Path, *extra: str) -> tuple[int, str, list[str]]:
    listed = tmp / "forks.json"
    listed.write_text(json.dumps(forks))
    out = tmp / "fork.prom"
    if out.exists():
        out.unlink()
    done = subprocess.run([sys.executable, "-I", SCRIPT, "--forks", listed, "--owner", OWNER, "--out", out,
                           "--gh", gh, "--now", str(NOW), *extra], capture_output=True, text=True, check=False)
    return done.returncode, out.read_text() if out.exists() else "", done.stderr.splitlines()


def series(text: str) -> list[str]:
    return [line for line in text.splitlines() if not line.startswith("#")]


def fork(name: str) -> dict[str, str]:
    return {"parent": f"up/{name}", "patchBranch": "b"}


HEADER = [f"# TYPE {m} gauge" for m in ("fork_behind_commits", "fork_ahead_commits", "fork_last_sync_timestamp_seconds")]
PADDOCK = {"parent": "truespar/paddock", "patchBranch": "asus/integration-28f7234"}
ARTEX = {"parent": "BaaRai/ARTEX", "patchBranch": "homelab"}
P_LABELS = 'fork="paddock",parent="truespar/paddock",branch="asus/integration-28f7234"'
A_LABELS = 'fork="ARTEX",parent="BaaRai/ARTEX",branch="homelab"'
S_LABELS = 'fork="synced",parent="up/synced",branch="b"'

with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    gh = fake(tmp, "gh", f"""import json, sys
fixtures = json.loads({json.dumps(json.dumps(FIXTURES))})
if sys.argv[1] != "api" or sys.argv[2] not in fixtures:
    print("gh: Not Found (HTTP 404) " + " ".join(sys.argv[1:]) + "\\n" * 5 + "body", file=sys.stderr)
    sys.exit(1)
print(fixtures[sys.argv[2]])
""")

    code, text, err = run(tmp, {"paddock": PADDOCK, "ARTEX": ARTEX, "synced": fork("synced")}, gh)
    check("three forks: exit 0, nothing on stderr", (code, err), (0, []))
    check("three forks: behind is the reverse compare's ahead_by, ahead its behind_by; the last sync is the run's "
          "time when not behind, else the later of the merge base and the oldest missing commit", series(text), [
              f"fork_behind_commits{{{A_LABELS}}} 2287",
              f"fork_behind_commits{{{P_LABELS}}} 17",
              f"fork_behind_commits{{{S_LABELS}}} 0",
              f"fork_ahead_commits{{{A_LABELS}}} 0",
              f"fork_ahead_commits{{{P_LABELS}}} 9",
              f"fork_ahead_commits{{{S_LABELS}}} 5",
              f"fork_last_sync_timestamp_seconds{{{A_LABELS}}} {epoch('2026-11-20T07:28:05Z')}",
              f"fork_last_sync_timestamp_seconds{{{P_LABELS}}} {epoch('2026-11-30T23:59:59Z')}",
              f"fork_last_sync_timestamp_seconds{{{S_LABELS}}} {NOW}",
          ])
    check("the timestamp is the UTC epoch", epoch("2026-11-30T23:59:59Z"), 1796083199)
    check("HELP and TYPE for each metric", [line for line in text.splitlines() if line.startswith("# TYPE")], HEADER)
    check("no temp file left behind", sorted(p.name for p in tmp.iterdir()), ["fork.prom", "forks.json", "gh"])
    check("the textfile is world-readable for node-exporter", oct((tmp / "fork.prom").stat().st_mode & 0o777), "0o644")

    bad = ["baddate", "boolish", "emptycommits", "garbled", "gone", "moved", "nocommits", "nozone", "short"]
    code, text, err = run(tmp, {"paddock": PADDOCK, **{name: fork(name) for name in bad}}, gh)
    check("failed forks: exit 1, only paddock written",
          (code, {s.split("{")[1].split(",")[0] for s in series(text)}), (1, {'fork="paddock"'}))
    check("failed forks: one line each, naming the fork and the reason, not gh's output", err, [
        "fork-metrics: baddate: commit.committer.date 'yesterday' is not ISO 8601",
        "fork-metrics: boolish: ahead_by is not an integer",
        "fork-metrics: emptycommits: behind by 3 but commits is empty or not a list",
        f"fork-metrics: garbled: gh api {path('garbled')} printed no JSON",
        f"fork-metrics: gone: gh api repos/{OWNER}/gone exited 1",
        "fork-metrics: moved: parent is someone/else, not up/moved",
        "fork-metrics: nocommits: missing commits",
        "fork-metrics: nozone: merge_base_commit.commit.committer.date '2026-12-01T00:00:00' has no time zone",
        "fork-metrics: short: missing ahead_by",
    ])

    code, text, err = run(tmp, {"odd": {"parent": "up/odd", "patchBranch": 'feat/a"b'}}, gh)
    check("branch names quoted in the compare path, label values escaped",
          (code, series(text)[0]), (0, 'fork_behind_commits{fork="odd",parent="up/odd",branch="feat/a\\"b"} 0'))

    hung = fake(tmp, "hung", "import time\ntime.sleep(30)\n")
    code, text, err = run(tmp, {"paddock": PADDOCK}, hung, "--timeout", "1")
    check("hung gh: exit 1, no series, one timeout line", (code, series(text), err),
          (1, [], [f"fork-metrics: paddock: gh api repos/{OWNER}/paddock timed out after 1 s"]))
    check("hung gh: HELP and TYPE still written",
          [line for line in text.splitlines() if line.startswith("# TYPE")], HEADER)

    code, text, err = run(tmp, [PADDOCK], gh)
    check("a --forks file that is not an object: exit 2, no textfile", (code, text, err[-1]),
          (2, "", f"fork-metrics.py: error: --forks {tmp / 'forks.json'}: not an object"))

    code, text, err = run(tmp, {"paddock": {"parent": "truespar/paddock", "patchBranch": None}}, gh)
    check("a fork with no patch branch string: exit 2, no textfile", (code, text, err[-1]),
          (2, "", f"fork-metrics.py: error: --forks {tmp / 'forks.json'}: paddock has no parent and patchBranch strings"))

    listed = subprocess.run([sys.executable, "-I", SCRIPT, "--list"], capture_output=True, text=True, check=False)
    check("--list: the three names, exit 0", (listed.returncode, listed.stdout),
          (0, "fork_behind_commits\nfork_ahead_commits\nfork_last_sync_timestamp_seconds\n"))

    missing = subprocess.run([sys.executable, "-I", SCRIPT, "--forks", tmp / "forks.json", "--out", tmp / "x.prom"],
                             capture_output=True, text=True, check=False)
    check("--owner is required without --list", (missing.returncode, (tmp / "x.prom").exists()), (2, False))
    os.remove(tmp / "hung")
