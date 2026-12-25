#!/usr/bin/env python3
"""The fork collector (scripts/fork-metrics.py) against a fake gh that answers from fixtures keyed on its arguments:
two forks written with their drift and merge-base time, a parent mismatch, a failing gh, a compare without behind_by
and a hung gh each failing only their fork with exit 1, label escaping and --list."""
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


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


def repo(parent: str, default: str = "main") -> dict[str, object]:
    return {"parent": {"full_name": parent, "default_branch": default}}


def compare(behind: int | None, ahead: int, date: str) -> dict[str, object]:
    data: dict[str, object] = {"ahead_by": ahead, "merge_base_commit": {"commit": {"committer": {"date": date}}}}
    if behind is not None:
        data["behind_by"] = behind
    return data


def epoch(date: str) -> int:
    return int(datetime.strptime(date, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


FIXTURES = {
    f"repos/{OWNER}/ARTEX": repo("BaaRai/ARTEX", "master"),
    f"repos/{OWNER}/ARTEX/compare/BaaRai:master...homelab?per_page=1": compare(4, 2, "2026-12-01T10:00:00Z"),
    f"repos/{OWNER}/paddock": repo("Truespar/Paddock"),
    f"repos/{OWNER}/paddock/compare/Truespar:main...asus/integration-28f7234?per_page=1":
        compare(17, 9, "2026-11-30T23:59:59Z"),
    f"repos/{OWNER}/moved": repo("someone/else"),
    f"repos/{OWNER}/short": repo("up/short"),
    f"repos/{OWNER}/short/compare/up:main...b?per_page=1": compare(None, 1, "2026-12-01T00:00:00Z"),
    f"repos/{OWNER}/odd": repo("up/odd", "release 1.x"),
    f"repos/{OWNER}/odd/compare/up:release%201.x...feat/a%22b?per_page=1": compare(0, 3, "2026-12-02T00:00:00Z"),
}


def fake(tmp: Path, name: str, body: str) -> Path:
    path = tmp / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    return path


def run(tmp: Path, forks: dict[str, dict[str, str]], gh: Path, *extra: str) -> tuple[int, str, list[str]]:
    listed = tmp / "forks.json"
    listed.write_text(json.dumps(forks))
    out = tmp / "fork.prom"
    if out.exists():
        out.unlink()
    done = subprocess.run([sys.executable, "-I", SCRIPT, "--forks", listed, "--owner", OWNER, "--out", out,
                           "--gh", gh, *extra], capture_output=True, text=True, check=False)
    return done.returncode, out.read_text() if out.exists() else "", done.stderr.splitlines()


def series(text: str) -> list[str]:
    return [line for line in text.splitlines() if not line.startswith("#")]


HEADER = [f"# TYPE {m} gauge" for m in ("fork_behind_commits", "fork_ahead_commits", "fork_last_sync_timestamp_seconds")]
PADDOCK = {"parent": "truespar/paddock", "patchBranch": "asus/integration-28f7234"}
ARTEX = {"parent": "BaaRai/ARTEX", "patchBranch": "homelab"}
P_LABELS = 'fork="paddock",parent="truespar/paddock",branch="asus/integration-28f7234"'
A_LABELS = 'fork="ARTEX",parent="BaaRai/ARTEX",branch="homelab"'

with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    gh = fake(tmp, "gh", f"""import json, sys
fixtures = json.loads({json.dumps(json.dumps(FIXTURES))})
if sys.argv[1] != "api" or sys.argv[2] not in fixtures:
    print("gh: Not Found (HTTP 404) " + " ".join(sys.argv[1:]) + "\\n" * 5 + "body", file=sys.stderr)
    sys.exit(1)
print(json.dumps(fixtures[sys.argv[2]]))
""")

    code, text, err = run(tmp, {"paddock": PADDOCK, "ARTEX": ARTEX}, gh)
    check("two forks: exit 0, nothing on stderr", (code, err), (0, []))
    check("two forks: every series, in metric then fork name order, the merge-base time in epoch seconds",
          series(text), [
              f"fork_behind_commits{{{A_LABELS}}} 4",
              f"fork_behind_commits{{{P_LABELS}}} 17",
              f"fork_ahead_commits{{{A_LABELS}}} 2",
              f"fork_ahead_commits{{{P_LABELS}}} 9",
              f"fork_last_sync_timestamp_seconds{{{A_LABELS}}} {epoch('2026-12-01T10:00:00Z')}",
              f"fork_last_sync_timestamp_seconds{{{P_LABELS}}} {epoch('2026-11-30T23:59:59Z')}",
          ])
    check("the timestamp is the UTC epoch", epoch("2026-11-30T23:59:59Z"), 1796083199)
    check("HELP and TYPE for each metric", [line for line in text.splitlines() if line.startswith("# TYPE")], HEADER)
    check("no temp file left behind", sorted(p.name for p in tmp.iterdir()), ["fork.prom", "forks.json", "gh"])

    code, text, err = run(tmp, {"paddock": PADDOCK, "moved": {"parent": "up/moved", "patchBranch": "b"}}, gh)
    check("parent mismatch: exit 1, only paddock written", (code, {s.split("{")[1].split(",")[0] for s in series(text)}),
          (1, {'fork="paddock"'}))
    check("parent mismatch: one line naming the fork and both parents", err,
          ["fork-metrics: moved: parent is someone/else, not up/moved"])

    code, text, err = run(tmp, {"paddock": PADDOCK, "gone": {"parent": "up/gone", "patchBranch": "b"}}, gh)
    check("gh failure: exit 1, paddock still written, one stderr line without gh's output",
          (code, len(series(text)), err), (1, 3, [f"fork-metrics: gone: gh api repos/{OWNER}/gone exited 1"]))

    code, text, err = run(tmp, {"short": {"parent": "up/short", "patchBranch": "b"}, "ARTEX": ARTEX}, gh)
    check("compare without behind_by: exit 1, no series for it, ARTEX written",
          (code, any('fork="short"' in s for s in series(text)), len(series(text)), err),
          (1, False, 3, ["fork-metrics: short: missing behind_by"]))

    code, text, err = run(tmp, {"odd": {"parent": "up/odd", "patchBranch": 'feat/a"b'}}, gh)
    check("branch names quoted in the compare path, label values escaped",
          (code, series(text)[0]), (0, 'fork_behind_commits{fork="odd",parent="up/odd",branch="feat/a\\"b"} 0'))

    hung = fake(tmp, "hung", "import time\ntime.sleep(30)\n")
    code, text, err = run(tmp, {"paddock": PADDOCK}, hung, "--timeout", "1")
    check("hung gh: exit 1, no series, one timeout line", (code, series(text), err),
          (1, [], [f"fork-metrics: paddock: gh api repos/{OWNER}/paddock timed out after 1 s"]))
    check("hung gh: HELP and TYPE still written",
          [line for line in text.splitlines() if line.startswith("# TYPE")], HEADER)

    listed = subprocess.run([sys.executable, "-I", SCRIPT, "--list"], capture_output=True, text=True, check=False)
    check("--list: the three names, exit 0", (listed.returncode, listed.stdout),
          (0, "fork_behind_commits\nfork_ahead_commits\nfork_last_sync_timestamp_seconds\n"))

    missing = subprocess.run([sys.executable, "-I", SCRIPT, "--forks", tmp / "forks.json", "--out", tmp / "x.prom"],
                             capture_output=True, text=True, check=False)
    check("--owner is required without --list", (missing.returncode, (tmp / "x.prom").exists()), (2, False))
    os.remove(tmp / "hung")
