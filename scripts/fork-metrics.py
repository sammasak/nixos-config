#!/usr/bin/env python3
"""Fork drift metrics: for each fork we run (lib/forks.nix, those with run = true), read through `gh api` as the
owner's user, how far its patch branch has drifted from its parent's default branch, as one node-exporter textfile.
The fork's own repository names its parent; a parent that differs from the listed one fails that fork. The compare
of the parent's default branch with the patch branch gives the commits behind and ahead, and the committer time of
their merge base: the newest upstream commit the patch branch contains. A failed fork leaves no series, prints one
line to stderr and makes the run exit 1 after the file is written; the other forks are still written.

Usage: fork-metrics.py --forks FILE --owner OWNER --out FILE [--gh BIN]
       fork-metrics.py --list   (the metric names it can emit, one per line)"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
from dataclasses import dataclass
from datetime import datetime

METRICS = {
    "fork_behind_commits": "Commits on the parent's default branch that the fork's patch branch does not contain.",
    "fork_ahead_commits": "Commits on the fork's patch branch that are not on the parent's default branch.",
    "fork_last_sync_timestamp_seconds": "Committer time of the merge base of the patch branch and the parent's default branch: the newest upstream commit the patch branch contains.",
}


class ForkError(Exception):
    pass


@dataclass(frozen=True)
class Drift:
    fork: str
    parent: str
    branch: str
    behind: int
    ahead: int
    synced: int


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def field(data: object, path: str) -> object:
    for key in path.split("."):
        if not isinstance(data, dict) or key not in data:
            raise ForkError(f"missing {path}")
        data = data[key]
    return data


def text_field(data: object, path: str) -> str:
    value = field(data, path)
    if not isinstance(value, str) or not value:
        raise ForkError(f"{path} is not a string")
    return value


def int_field(data: object, path: str) -> int:
    value = field(data, path)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ForkError(f"{path} is not an integer")
    return value


class GitHub:
    def __init__(self, gh: str, timeout: float) -> None:
        self.gh = gh
        self.timeout = timeout

    def api(self, path: str) -> object:
        try:
            done = subprocess.run([self.gh, "api", path], capture_output=True, text=True,
                                  timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired:
            raise ForkError(f"gh api {path} timed out after {self.timeout:g} s") from None
        except OSError as e:
            raise ForkError(f"gh could not run: {e.strerror}") from None
        if done.returncode != 0:
            raise ForkError(f"gh api {path} exited {done.returncode}")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise ForkError(f"gh api {path} printed no JSON") from None


def drift(github: GitHub, owner: str, name: str, parent: str, branch: str) -> Drift:
    repo = github.api(f"repos/{owner}/{name}")
    actual = text_field(repo, "parent.full_name")
    if actual.lower() != parent.lower():
        raise ForkError(f"parent is {actual}, not {parent}")
    default = text_field(repo, "parent.default_branch")
    base = f"{actual.split('/', 1)[0]}:{urllib.parse.quote(default, safe='/')}"
    compare = github.api(
        f"repos/{owner}/{name}/compare/{base}...{urllib.parse.quote(branch, safe='/')}?per_page=1")
    date = text_field(compare, "merge_base_commit.commit.committer.date")
    try:
        synced = int(datetime.fromisoformat(date.replace("Z", "+00:00")).timestamp())
    except ValueError:
        raise ForkError(f"merge base date {date!r} is not ISO 8601") from None
    return Drift(fork=name, parent=parent, branch=branch, behind=int_field(compare, "behind_by"),
                 ahead=int_field(compare, "ahead_by"), synced=synced)


def render(drifts: list[Drift]) -> str:
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge"]
        for d in drifts:
            value = {"fork_behind_commits": d.behind, "fork_ahead_commits": d.ahead,
                     "fork_last_sync_timestamp_seconds": d.synced}[metric]
            out.append(f'{metric}{{fork="{label(d.fork)}",parent="{label(d.parent)}",'
                       f'branch="{label(d.branch)}"}} {value}')
    return "\n".join(out) + "\n"


def write(path: str, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".fork-metrics.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load(path: str) -> dict[str, tuple[str, str]]:
    with open(path, encoding="utf-8") as f:
        forks = json.load(f)
    if not isinstance(forks, dict):
        raise ValueError("not an object")
    listed = {}
    for name, fork in forks.items():
        entry = fork if isinstance(fork, dict) else {}
        parent, branch = entry.get("parent"), entry.get("patchBranch")
        if not isinstance(parent, str) or not isinstance(branch, str):
            raise ValueError(f"{name} has no parent and patchBranch strings")
        listed[str(name)] = (parent, branch)
    return listed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--forks")
    parser.add_argument("--owner")
    parser.add_argument("--out")
    parser.add_argument("--gh", default="gh")
    parser.add_argument("--timeout", type=float, default=60.0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.forks or not args.owner or not args.out:
        parser.error("--forks, --owner and --out are required")
    try:
        forks = load(args.forks)
    except (OSError, ValueError) as e:
        parser.error(f"--forks {args.forks}: {e}")
    github = GitHub(args.gh, args.timeout)
    drifts, failed = [], False
    for name in sorted(forks):
        parent, branch = forks[name]
        try:
            drifts.append(drift(github, args.owner, name, parent, branch))
        except ForkError as e:
            print(f"fork-metrics: {name}: {e}", file=sys.stderr)
            failed = True
    write(args.out, render(drifts))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
