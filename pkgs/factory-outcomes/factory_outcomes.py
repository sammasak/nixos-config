#!/usr/bin/env python3
"""The dark factory's outcomes (nixos-config#1687, metric contract stages 5 to 8) as one node-exporter textfile.

Per pull request updated in the window, for each repository: merged, its closing issue's open time, the first `Grade:
N/10 (head <sha>)` verdict, the rounds to reach 9 and whether it did, the newest verdict on an open PR's head while it
is 9 or more (ready to merge), the newest `Live: PASS|FAIL (<sha>) <host>` marker, the merge time of a PR merged since
--live-since with no marker (awaiting live), and for the deploy repository the time each host's deploy record first
contained its merge commit (`git merge-base --is-ancestor` in a cached clone). Labels: repo, task (closing issue or
none), pr, harness and model (whole `Harness:` and `Model:` lines of the PR body, else unknown), and host where one
applies. A repository whose query fails leaves its series out and is marked failed; a sha the clone does not have is
unknown, never a no.

Usage: factory-outcomes --out FILE --state DIR --deploy-dir DIR --clone DIR --owner OWNER --repos a,b
       --deploy-repo REPO --live-since ISO8601 [--remote URL] [--days N] [--now ISO8601]"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

HARNESSES = ("claude", "codex", "pi")
UNKNOWN = "unknown"
GRADE = re.compile(r"^Grade:[ \t]*(10|[0-9])/10[ \t]+\(head ([0-9a-fA-F]{7,40})\)", re.MULTILINE)
LIVE = re.compile(r"^Live:[ \t]+(PASS|FAIL)[ \t]+\(([0-9a-fA-F]{7,40})\)[ \t]+(\S+)", re.MULTILINE)
HARNESS = re.compile(r"^Harness:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
MODEL = re.compile(r"^Model:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
QUERY = """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 50, states: [OPEN, MERGED], orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes {
        number body createdAt updatedAt mergedAt headRefOid isDraft
        mergeCommit { oid }
        closingIssuesReferences(first: 1) { nodes { number createdAt } }
        comments(last: 100) { nodes { body createdAt } }
      }
    }
  }
}"""
METRICS = {
    "factory_pr_merged_timestamp_seconds": "Unix time the pull request was merged.",
    "factory_task_opened_timestamp_seconds": "Unix time the pull request's closing issue (the task) was opened.",
    "factory_review_first_grade": "The first Grade: N/10 (head <sha>) verdict on the pull request.",
    "factory_review_rounds": "Verdicts up to the first grade of 9 or more, or all while none reached 9.",
    "factory_review_reached": "1 when a verdict reached 9 or more, else 0.",
    "factory_pr_live_timestamp_seconds": "Unix time of the newest Live: marker on the PR, by host and result.",
    "factory_pr_ready_timestamp_seconds": "Time of the newest verdict on an open PR's head, while it is 9 or more.",
    "factory_pr_awaiting_live_timestamp_seconds": "Merge time of a PR merged since --live-since with no Live: marker.",
    "factory_pr_deployed_timestamp_seconds": "Record time of the first deploy of the host seen containing the merge.",
    "factory_outcomes_source_failed": "1 when the source failed this run, else 0.",
    "factory_outcomes_deploy_unknown": "1 when the host's deploy record names a commit the clone lacks, else 0.",
    "factory_outcomes_last_run_timestamp_seconds": "Unix time of the run that wrote this file.",
}


@dataclass(frozen=True)
class Grade:
    grade: int
    head: str
    at: str


@dataclass(frozen=True)
class Review:
    first: int
    rounds: int
    reached: bool


@dataclass(frozen=True)
class Live:
    result: str
    sha: str
    host: str
    at: str


class Out:
    def __init__(self) -> None:
        self.rows: dict[str, list[str]] = {}

    def add(self, name: str, value: float, **labels: str) -> None:
        if name not in METRICS:
            raise KeyError(name)
        lab = ",".join(f'{k}="{escape(v)}"' for k, v in sorted(labels.items()))
        self.rows.setdefault(name, []).append(f"{name}{{{lab}}} {value:.15g}" if lab else f"{name} {value:.15g}")

    def text(self) -> str:
        body: list[str] = []
        for name, rows in self.rows.items():
            body += [f"# HELP {name} {METRICS[name]}", f"# TYPE {name} gauge", *rows]
        return "\n".join(body) + "\n"


def escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def epoch(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


def grades(comments: list[dict[str, Any]]) -> list[Grade]:
    """The verdicts in comment order: a comment's first whole Grade: N/10 (head <sha>) line."""
    found = []
    for c in comments:
        m = GRADE.search(c.get("body") or "")
        if m:
            found.append(Grade(int(m.group(1)), m.group(2).lower(), c.get("createdAt") or ""))
    return found


def review(verdicts: list[Grade]) -> Review | None:
    """First grade, rounds to reach 9 (all rounds while none did), and whether it did; None without a verdict."""
    if not verdicts:
        return None
    reached = next((i for i, g in enumerate(verdicts) if g.grade >= 9), None)
    rounds = len(verdicts) if reached is None else reached + 1
    return Review(verdicts[0].grade, rounds, reached is not None)


def live(comments: list[dict[str, Any]]) -> Live | None:
    """The newest whole Live: PASS|FAIL (<sha>) <host> line across the comments."""
    markers = [
        Live(m.group(1).lower(), m.group(2).lower(), m.group(3), c.get("createdAt") or "")
        for c in comments
        for m in LIVE.finditer(c.get("body") or "")
    ]
    return max(markers, key=lambda x: epoch(x.at)) if markers else None


def labels(body: str | None) -> tuple[str, str]:
    """(harness, model) from whole Harness: and Model: lines; unknown when absent or not a known harness."""
    text = body or ""
    h = HARNESS.search(text)
    m = MODEL.search(text)
    harness = h.group(1).lower() if h and h.group(1).lower() in HARNESSES else UNKNOWN
    return harness, m.group(1) if m else UNKNOWN


def git(clone: pathlib.Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(clone), *argv], capture_output=True, text=True, check=False, timeout=120)


def has(clone: pathlib.Path, sha: str) -> bool:
    return git(clone, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def contained(clone: pathlib.Path, merge: str, deployed: str) -> bool | None:
    """Whether `deployed` has `merge`; None when the clone lacks either commit or git fails."""
    if not (has(clone, merge) and has(clone, deployed)):
        return None
    rc = git(clone, "merge-base", "--is-ancestor", merge, deployed).returncode
    return {0: True, 1: False}.get(rc)


def refresh(clone: pathlib.Path, remote: str) -> bool:
    if not clone.exists():
        r = subprocess.run(["git", "clone", "--quiet", "--bare", "--filter=tree:0", remote, str(clone)],
                           capture_output=True, text=True, check=False, timeout=300)
        return r.returncode == 0
    return git(clone, "fetch", "--quiet", "origin", "+refs/heads/main:refs/heads/main").returncode == 0


def pulls(owner: str, repo: str) -> list[dict[str, Any]]:
    r = subprocess.run(["gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={repo}"],
                       capture_output=True, text=True, check=False, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gh api graphql {repo}: rc {r.returncode}: {r.stderr.strip()[-300:]}")
    nodes: list[dict[str, Any]] = json.loads(r.stdout)["data"]["repository"]["pullRequests"]["nodes"]
    return nodes


def records(deploy_dir: pathlib.Path) -> dict[str, tuple[str, float]]:
    found = {}
    for f in sorted(deploy_dir.glob("*.sha")):
        try:
            found[f.name.removesuffix(".sha")] = (f.read_text().strip().lower(), f.stat().st_mtime)
        except OSError as e:
            print(f"factory-outcomes: {f} unread: {e}", file=sys.stderr)
    return found


def load_state(path: pathlib.Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}


def write_atomic(path: pathlib.Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def ready(pr: dict[str, Any], verdicts: list[Grade]) -> float | None:
    """The time of the newest verdict on an open, non-draft PR's head (a short sha matches), when it is 9 or more."""
    head = (pr.get("headRefOid") or "").lower()
    on_head = [g for g in verdicts if head and head.startswith(g.head)]
    if pr.get("mergedAt") or pr.get("isDraft") or not on_head or on_head[-1].grade < 9:
        return None
    return epoch(on_head[-1].at)


def emit(out: Out, repo: str, pr: dict[str, Any], deploys: dict[str, tuple[str, float]] | None,
         clone: pathlib.Path, seen: dict[str, float], live_since: float) -> None:
    harness, model = labels(pr.get("body"))
    issues = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    lab = {"repo": repo, "task": str(issues[0]["number"]) if issues else "none", "pr": str(pr["number"]),
           "harness": harness, "model": model}
    if issues:
        out.add("factory_task_opened_timestamp_seconds", epoch(issues[0]["createdAt"]), **lab)
    comments = (pr.get("comments") or {}).get("nodes") or []
    verdicts = grades(comments)
    r = review(verdicts)
    if r:
        out.add("factory_review_first_grade", r.first, **lab)
        out.add("factory_review_rounds", r.rounds, **lab)
        out.add("factory_review_reached", 1 if r.reached else 0, **lab)
    at = ready(pr, verdicts)
    if at is not None:
        out.add("factory_pr_ready_timestamp_seconds", at, **lab)
    marker = live(comments)
    if marker:
        out.add("factory_pr_live_timestamp_seconds", epoch(marker.at), **lab, host=marker.host, result=marker.result)
    merge = (pr.get("mergeCommit") or {}).get("oid")
    if not pr.get("mergedAt") or not merge:
        return
    out.add("factory_pr_merged_timestamp_seconds", epoch(pr["mergedAt"]), **lab)
    if marker is None and epoch(pr["mergedAt"]) >= live_since:
        out.add("factory_pr_awaiting_live_timestamp_seconds", epoch(pr["mergedAt"]), **lab)
    for host, (sha, at) in (deploys or {}).items():
        key = f"{repo}#{pr['number']}@{host}"
        if key not in seen and contained(clone, merge.lower(), sha):
            seen[key] = at
        if key in seen:
            out.add("factory_pr_deployed_timestamp_seconds", seen[key], **lab, host=host)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    for opt in ("--out", "--state", "--deploy-dir", "--clone", "--owner", "--repos", "--deploy-repo", "--live-since"):
        p.add_argument(opt, required=True)
    p.add_argument("--remote")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--now")
    a = p.parse_args(argv)
    now = datetime.fromisoformat(a.now) if a.now else datetime.now().astimezone()
    since = (now - timedelta(days=a.days)).timestamp()
    clone, state_file = pathlib.Path(a.clone), pathlib.Path(a.state) / "deployed.json"
    out, seen = Out(), load_state(state_file)
    git_ok = refresh(clone, a.remote or f"https://github.com/{a.owner}/{a.deploy_repo}.git")
    out.add("factory_outcomes_source_failed", 0 if git_ok else 1, source="git")
    deploys = records(pathlib.Path(a.deploy_dir))
    for host, (sha, _) in deploys.items():
        out.add("factory_outcomes_deploy_unknown", 0 if has(clone, sha) else 1, host=host)
    for repo in a.repos.split(","):
        try:
            nodes = [n for n in pulls(a.owner, repo) if epoch(n["updatedAt"]) >= since]
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            print(f"factory-outcomes: {repo}: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source=repo)
            continue
        out.add("factory_outcomes_source_failed", 0, source=repo)
        for pr in nodes:
            emit(out, repo, pr, deploys if repo == a.deploy_repo else None, clone, seen, epoch(a.live_since))
    out.add("factory_outcomes_last_run_timestamp_seconds", now.timestamp())
    try:
        write_atomic(state_file, json.dumps(seen, sort_keys=True))
        write_atomic(pathlib.Path(a.out), out.text())
    except OSError as e:
        print(f"factory-outcomes: cannot write: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
