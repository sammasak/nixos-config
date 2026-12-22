#!/usr/bin/env python3
"""The dark factory's outcomes (nixos-config#1687, metric contract stages 4 to 8) as one node-exporter textfile.

Per pull request updated in the window (open, merged or closed, read page by page up to --max-pages), for each
repository: opened, merged, or closed without a merge, its closing issue's open time, the first `Grade: N/10 (head
<sha>)` verdict (a comment's last one naming one of the PR's commits, indented or relayed inline, never quoted), the
rounds to reach 9 and whether it did, the newest verdict on an open PR's head while it is 9 or more (ready to merge),
the newest `Live: PASS|FAIL (<sha>) <host>` marker, the merge time of a PR merged since --live-since with no marker
(awaiting live), and for the deploy repository the time a host's deploy record first contained its merge commit (`git
merge-base --is-ancestor` in a cached clone); a merge already in the record when the host is first seen is unknown, not
stamped. Labels: repo, task (closing issue or none), pr, harness and model (whole `Harness:` and `Model:` lines of the
PR body, else unknown), and host where one applies. A repository whose query fails leaves its series out and is marked
failed, one cut short by the page cap is marked truncated; a sha the clone does not have is unknown, never a no.

The deploy loop (nixos-config#1688 assignment 10): a deploy-repository merge since --live-since is live on a host only
when that host's record contains it, no reboot into it is pending (<host>.boot), and every inside probe of the host
(--probes, read from Prometheus at --prometheus) passed in a sample later than both the record and the host's boot;
the first run that sees it so stamps that sample's time, kept from then on. Until then the merge awaits live on each
scheduled host of --probes, so a skipped deploy, a pending reboot or a failing probe leaves it outstanding; a Live:
FAIL marker or a `Live: PASS (<sha>) none` (text-only) marker settles it by hand. A Prometheus read that fails is
marked failed and verifies nothing.

Usage: factory-outcomes --out FILE --state DIR --deploy-dir DIR --clone DIR --owner OWNER --repos a,b
       --deploy-repo REPO --live-since ISO8601 --prometheus URL --probes FILE
       [--remote URL] [--days N] [--now ISO8601] [--max-pages N]
       factory-outcomes --list   (the metric names it can write, one per line)"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

HARNESSES = ("claude", "codex", "pi")
UNKNOWN = "unknown"
GRADE = re.compile(r"Grade:[ \t]*(10|[0-9])/10[ \t]*\(head ([0-9a-fA-F]{7,40})\)")
LIVE = re.compile(r"^Live:[ \t]+(PASS|FAIL)[ \t]+\(([0-9a-fA-F]{7,40})\)[ \t]+(\S+)", re.MULTILINE)
HARNESS = re.compile(r"^Harness:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
MODEL = re.compile(r"^Model:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
QUERY = """query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 50, after: $after, states: [OPEN, MERGED, CLOSED],
                 orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number state body createdAt updatedAt mergedAt closedAt headRefOid isDraft
        mergeCommit { oid }
        closingIssuesReferences(first: 1) { nodes { number createdAt } }
        commits(last: 100) { nodes { commit { oid } } }
        comments(last: 100) { nodes { body createdAt } }
      }
    }
  }
}"""
METRICS = {
    "factory_pr_opened_timestamp_seconds": "Unix time the pull request was opened (open, merged or closed).",
    "factory_pr_closed_timestamp_seconds": "Unix time a pull request was closed without a merge.",
    "factory_pr_merged_timestamp_seconds": "Unix time the pull request was merged.",
    "factory_task_opened_timestamp_seconds": "Unix time the pull request's closing issue (the task) was opened.",
    "factory_review_first_grade": "The first Grade: N/10 (head <sha>) verdict on the pull request.",
    "factory_review_rounds": "Verdicts up to the first grade of 9 or more, or all while none reached 9.",
    "factory_review_reached": "1 when a verdict reached 9 or more, else 0.",
    "factory_pr_live_timestamp_seconds": "Unix time of the newest Live: marker on the PR, by host and result.",
    "factory_pr_ready_timestamp_seconds": "Time of the newest verdict on an open PR's head, while it is 9 or more.",
    "factory_pr_awaiting_live_timestamp_seconds": "Merge time of a PR merged since --live-since and not yet live: by "
    "scheduled host for the deploy repository, else while it has no Live: marker.",
    "factory_pr_verified_live_timestamp_seconds": "Time of the first probe sample that found the host live with the "
    "merge in its deploy record.",
    "factory_pr_deployed_timestamp_seconds": "Record time of the first deploy of the host seen containing the merge.",
    "factory_outcomes_source_failed": "1 when the source failed this run, else 0.",
    "factory_outcomes_source_truncated": "1 when the page cap stopped before the window's end, else 0.",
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


def grades(comments: list[dict[str, Any]], commits: list[str]) -> list[Grade]:
    """The verdicts in comment order: a comment's last Grade: N/10 (head <sha>), indented or inline as a relay writes
    it, never on a quoted (>) line, and only when the head is one of the PR's commits."""
    oids = [c.lower() for c in commits]
    found = []
    for c in comments:
        lines = (line for line in (c.get("body") or "").splitlines() if not line.lstrip().startswith(">"))
        ours = [m for line in lines for m in GRADE.finditer(line)
                if any(o.startswith(m.group(2).lower()) for o in oids)]
        if ours:
            found.append(Grade(int(ours[-1].group(1)), ours[-1].group(2).lower(), c.get("createdAt") or ""))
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


GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
SHA = re.compile(r"[0-9a-f]{7,40}")


def git(cwd: pathlib.Path, *argv: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(cwd), *argv]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout,
                              env={**os.environ, **GIT_ENV})
    except (subprocess.TimeoutExpired, OSError) as e:
        return subprocess.CompletedProcess(cmd, -1, "", str(e))


def has(clone: pathlib.Path, sha: str) -> bool:
    return SHA.fullmatch(sha) is not None and git(clone, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def contained(clone: pathlib.Path, merge: str, deployed: str) -> bool | None:
    """Whether `deployed` has `merge`; None when the clone lacks either commit or git fails."""
    if not (has(clone, merge) and has(clone, deployed)):
        return None
    return {0: True, 1: False}.get(git(clone, "merge-base", "--is-ancestor", merge, deployed).returncode)


def refresh(clone: pathlib.Path, remote: str) -> bool:
    if clone.exists():
        op, r = "fetch", git(clone, "fetch", "--quiet", "origin", "+refs/heads/main:refs/heads/main")
    else:
        part = clone.resolve().with_name(f"{clone.name}.part")
        shutil.rmtree(part, ignore_errors=True)
        op, r = "clone", git(part.parent, "clone", "--quiet", "--bare", "--filter=tree:0", remote, str(part),
                             timeout=150)
        if r.returncode == 0:
            try:
                part.rename(clone)
            except OSError as e:
                r = subprocess.CompletedProcess(r.args, -1, "", f"rename {part}: {e}")
    if r.returncode != 0:
        print(f"factory-outcomes: git {op}: rc {r.returncode}: {r.stderr.strip()[-300:]}", file=sys.stderr)
    return r.returncode == 0


def pulls(owner: str, repo: str, since: float, max_pages: int) -> tuple[list[dict[str, Any]], bool]:
    """The PRs updated since `since`, newest first, page by page; True when the page cap stopped short of it."""
    nodes: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(max_pages):
        argv = ["gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={repo}"]
        if after:
            argv += ["-f", f"after={after}"]
        r = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"gh api graphql {repo}: rc {r.returncode}: {r.stderr.strip()[-300:]}")
        page = json.loads(r.stdout)["data"]["repository"]["pullRequests"]
        nodes += page["nodes"]
        recent = [n for n in nodes if epoch(n["updatedAt"]) >= since]
        if not page["pageInfo"]["hasNextPage"] or len(recent) < len(nodes) or not page["nodes"]:
            return recent, False
        after = page["pageInfo"]["endCursor"]
    return [n for n in nodes if epoch(n["updatedAt"]) >= since], True


def records(deploy_dir: pathlib.Path) -> dict[str, tuple[str, float]]:
    found = {}
    for f in sorted(deploy_dir.glob("*.sha")):
        try:
            found[f.name.removesuffix(".sha")] = (f.read_text().strip().lower(), f.stat().st_mtime)
        except OSError as e:
            print(f"factory-outcomes: {f} unread: {e}", file=sys.stderr)
    return found


@dataclass
class State:
    deployed: dict[str, float | None]
    hosts: set[str]
    live: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    node: str
    probes: tuple[str, ...]
    scheduled: bool


@dataclass(frozen=True)
class Probes:
    success: dict[str, tuple[float, float]]
    boot: dict[str, float]


@dataclass(frozen=True)
class Loop:
    targets: dict[str, Target]
    probes: Probes | None
    deploy_dir: pathlib.Path


def load_state(path: pathlib.Path) -> State:
    """Deploy times by repo#pr@host (None: already deployed when the host was first seen) and the hosts seen."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return State({}, set())
    if not isinstance(data, dict):
        return State({}, set())
    if "deployed" not in data:
        return State({str(k): float(v) for k, v in data.items()}, {str(k).rsplit("@", 1)[-1] for k in data})
    deployed = {str(k): None if v is None else float(v) for k, v in data["deployed"].items()}
    live = {str(k): float(v) for k, v in (data.get("live") or {}).items()}
    return State(deployed, {str(h) for h in data.get("hosts", [])}, live)


def targets(path: pathlib.Path) -> dict[str, Target]:
    """The deploy-record hosts with inside probes: {host: {"node", "probes", "scheduled"}}, as Nix writes it."""
    data = json.loads(path.read_text())
    return {str(h): Target(str(v["node"]), tuple(str(n) for n in v["probes"]), bool(v["scheduled"]))
            for h, v in data.items()}


def query(url: str, promql: str) -> list[dict[str, Any]]:
    with urllib.request.urlopen(f"{url}/api/v1/query?{urllib.parse.urlencode({'query': promql})}", timeout=20) as r:
        data = json.loads(r.read())
    if data.get("status") != "success" or data["data"]["resultType"] != "vector":
        raise ValueError(f"prometheus: {promql}: {str(data)[:200]}")
    return list(data["data"]["result"])


def readings(url: str) -> Probes:
    """Every inside probe's newest sample (time, value; the worst of a name's series) and each node's boot time."""
    success: dict[str, tuple[float, float]] = {}
    for r in query(url, 'probe_success{job="inside-names"}'):
        name, sample = r["metric"].get("name"), (float(r["value"][0]), float(r["value"][1]))
        if name and (name not in success or sample[1] < success[name][1]):
            success[name] = sample
    boot = {r["metric"]["node"]: float(r["value"][1]) for r in query(url, 'node_boot_time_seconds{job="node-exporter"}')
            if r["metric"].get("node")}
    return Probes(success, boot)


def passed_after(t: Target, p: Probes, after: float) -> float | None:
    """The earliest of the host's probe samples when every one passed later than `after` and the host's boot."""
    since = max(after, p.boot.get(t.node, 0.0))
    got = [p.success.get(n) for n in t.probes]
    ok = [g for g in got if g is not None and g[1] == 1 and g[0] > since]
    return min(g[0] for g in ok) if t.probes and len(ok) == len(got) else None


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
    if pr.get("state", "OPEN") != "OPEN" or pr.get("isDraft") or not on_head or on_head[-1].grade < 9:
        return None
    return epoch(on_head[-1].at)


def emit(out: Out, repo: str, pr: dict[str, Any], deploys: dict[str, tuple[str, float]] | None,
         clone: pathlib.Path, state: State, live_since: float, loop: Loop | None = None) -> None:
    harness, model = labels(pr.get("body"))
    issues = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    lab = {"repo": repo, "task": str(issues[0]["number"]) if issues else "none", "pr": str(pr["number"]),
           "harness": harness, "model": model}
    out.add("factory_pr_opened_timestamp_seconds", epoch(pr["createdAt"]), **lab)
    if pr.get("state") == "CLOSED" and not pr.get("mergedAt") and pr.get("closedAt"):
        out.add("factory_pr_closed_timestamp_seconds", epoch(pr["closedAt"]), **lab)
    if issues:
        out.add("factory_task_opened_timestamp_seconds", epoch(issues[0]["createdAt"]), **lab)
    comments = (pr.get("comments") or {}).get("nodes") or []
    commits = [n["commit"]["oid"] for n in (pr.get("commits") or {}).get("nodes") or []]
    verdicts = grades(comments, commits)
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
    recent = epoch(pr["mergedAt"]) >= live_since
    if deploys is None:
        if marker is None and recent:
            out.add("factory_pr_awaiting_live_timestamp_seconds", epoch(pr["mergedAt"]), **lab)
    elif loop is not None and recent:
        settled = marker is not None and (marker.result == "fail" or marker.host == "none")
        for host, t in loop.targets.items():
            key, rec = f"{repo}#{pr['number']}@{host}", deploys.get(host)
            if (key not in state.live and rec and loop.probes is not None
                    and not (loop.deploy_dir / f"{host}.boot").exists() and contained(clone, merge.lower(), rec[0])):
                at = passed_after(t, loop.probes, rec[1])
                if at is not None:
                    state.live[key] = at
            if key in state.live:
                out.add("factory_pr_verified_live_timestamp_seconds", state.live[key], **lab, host=host)
            elif t.scheduled and not settled:
                out.add("factory_pr_awaiting_live_timestamp_seconds", epoch(pr["mergedAt"]), **lab, host=host)
    for host, (sha, at) in (deploys or {}).items():
        key = f"{repo}#{pr['number']}@{host}"
        if key not in state.deployed and contained(clone, merge.lower(), sha):
            state.deployed[key] = at if host in state.hosts else None
        stamp = state.deployed.get(key)
        if stamp is not None:
            out.add("factory_pr_deployed_timestamp_seconds", stamp, **lab, host=host)


def main(argv: list[str] | None = None) -> int:
    if (sys.argv[1:] if argv is None else argv) == ["--list"]:
        print("\n".join(METRICS))
        return 0
    p = argparse.ArgumentParser()
    for opt in ("--out", "--state", "--deploy-dir", "--clone", "--owner", "--repos", "--deploy-repo", "--live-since"):
        p.add_argument(opt, required=True)
    p.add_argument("--prometheus", required=True)
    p.add_argument("--probes", required=True)
    p.add_argument("--remote")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--now")
    p.add_argument("--max-pages", type=int, default=20)
    a = p.parse_args(argv)
    now = datetime.fromisoformat(a.now) if a.now else datetime.now().astimezone()
    since = (now - timedelta(days=a.days)).timestamp()
    clone, state_file = pathlib.Path(a.clone), pathlib.Path(a.state) / "deployed.json"
    out, state = Out(), load_state(state_file)
    git_ok = refresh(clone, a.remote or f"https://github.com/{a.owner}/{a.deploy_repo}.git")
    out.add("factory_outcomes_source_failed", 0 if git_ok else 1, source="git")
    deploys = records(pathlib.Path(a.deploy_dir))
    loop: Loop | None = None
    try:
        hosts = targets(pathlib.Path(a.probes))
        out.add("factory_outcomes_source_failed", 0, source="probes")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"factory-outcomes: --probes {a.probes}: {e}", file=sys.stderr)
        out.add("factory_outcomes_source_failed", 1, source="probes")
    else:
        try:
            probes: Probes | None = readings(a.prometheus)
            out.add("factory_outcomes_source_failed", 0, source="prometheus")
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            print(f"factory-outcomes: prometheus {a.prometheus}: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source="prometheus")
            probes = None
        loop = Loop(hosts, probes, pathlib.Path(a.deploy_dir))
    for host, (sha, _) in deploys.items():
        out.add("factory_outcomes_deploy_unknown", 0 if has(clone, sha) else 1, host=host)
    for repo in a.repos.split(","):
        try:
            nodes, truncated = pulls(a.owner, repo, since, a.max_pages)
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            print(f"factory-outcomes: {repo}: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source=repo)
            continue
        out.add("factory_outcomes_source_failed", 0, source=repo)
        out.add("factory_outcomes_source_truncated", 1 if truncated else 0, source=repo)
        for pr in nodes:
            emit(out, repo, pr, deploys if repo == a.deploy_repo else None, clone, state, epoch(a.live_since), loop)
    state.hosts |= {h for h, (sha, _) in deploys.items() if has(clone, sha)}
    out.add("factory_outcomes_last_run_timestamp_seconds", now.timestamp())
    try:
        saved = {"deployed": state.deployed, "hosts": sorted(state.hosts), "live": state.live}
        write_atomic(state_file, json.dumps(saved, sort_keys=True))
        write_atomic(pathlib.Path(a.out), out.text())
    except OSError as e:
        print(f"factory-outcomes: cannot write: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
