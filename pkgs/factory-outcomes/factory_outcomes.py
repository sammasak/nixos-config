#!/usr/bin/env python3
"""The dark factory's outcomes (nixos-config#1687, metric contract stages 4 to 8) as one node-exporter textfile.

Per pull request updated in the window (open, merged or closed, read page by page up to --max-pages), for each
repository: its open and merge times, the first `Grade: N/10 (head <sha>)` verdict and its time (the last one in an
issue comment or a submitted, undismissed PR review, in time order, naming one of the PR's commits, indented or
relayed inline, never quoted, its stage the lowest whole unquoted `Stage: N` line of the comment, bold or not, 4
without one or for one that is no stage of the factory-machine table, and a verdict only at or above the PR's stage:
its one `stage:N` label when it has exactly one closing issue and is not lower than that issue's, else 4, and 4 when a
label or issue list was not read whole), every PR's stage, the rounds to reach 9 and whether it did, the newest
verdict on an open PR's head while it is 9 or more, GitHub calls the PR MERGEABLE and the repository is read as not
paused (ready to merge), the newest `Live: PASS|FAIL (<sha>) <host>` marker, and for the deploy
repository the merge time of a PR merged since --await-since that awaits live on a host and the time a host's deploy
record first contained its merge commit (`git merge-base --is-ancestor` in a cached clone), not while
<deploy-dir>/<host>.boot exists (staged for the next boot, nixos-config#2151); a merge already in the
record when the host is first seen is unknown, not stamped. For each other repository the deploy repository's main
pins as a root input of its flake.lock, the age of the oldest merged PR read that is not the pinned commit and
merged after its lastModified, 0 when none. Labels: repo, task (closing issue or none), pr, harness and model (whole
`Harness:` and `Model:` lines of the PR body, else unknown), and host where one applies. A repository whose query
fails leaves its series out and is marked failed, one cut short by the page cap is marked truncated; a sha the clone
does not have is unknown, never a no. Comments, reviews, PRs and issues by any login but AUTHOR (factory-machine's)
are dropped as read, a deleted user's too (nixos-config#2412).

The deploy loop (nixos-config#1688 assignment 10): a deploy-repository merge since --live-since is live on a host of
--probes (read for its hosts and which are scheduled) only on its own reading: a `Live: PASS (<sha>) <host>` line in
its thread or a pass of the Live-check it names in the deploy unit's <deploy-dir>/<host>.live (nixos-config#1972),
after the newest fail for that host from either source (a Live: FAIL line or a .live fail, merged by time,
nixos-config#2137); the earliest such pass is the stamp. Generic probes passing prove nothing about one PR. Until then
a merge since --await-since awaits live on each scheduled host its files reach (nixos-config#2073): every one, or when
each file is hostless or under hosts/<dir>/ only the hosts of those dirs; a text-only `Live: PASS (<sha>) none`
marker settles it by hand. A host whose newest reading is a fail (failed_live) awaits live, scheduled or owed or not,
and only that host. A merge whose files no
host's closure reads (hostless, nixos-config#2026) awaits live nowhere and is complete at merge. Nor does it await a
host whose first deploy containing it kept the toplevel drvPath of the deploy just before, one without the merge
(<deploy-dir>/<host>.top), unless it may touch the deploy wrapper; any unknown leaves it owed.

The issue states (nixos-config#1688 PR 3) of each repository, from the issues --owner opened: source <repo>-issues is
their read, <repo>-issue-timeline truncated when an issue's timeline was cut and that issue left out.

The item states of nixos-config#1860, from the same reads: an open issue is ready, running or hold by its newest pool
label, since that label; a repository is paused while an open issue of it holds agent:pool-pause, unknown when its
issues are not read whole; its open, non-draft PR overrides it (review with no verdict on the head, since the PR, the
head commit or the last verdict; fix under 9 and mergeable at 9 or more on the head, since the first verdict of the
newest run on that side of 9, but fix while GitHub calls it CONFLICTING, since first read so, and UNKNOWN keeping
that fix), and a merged PR awaiting live is merged_not_live since its merge. LIMITS holds each
state's time limit. Per repository read whole: items and the oldest age per state, and as counters kept in the state
file a breach per entry into a state past its limit, the time an item spent in a state it left (dwell, its sum, count
and cumulative buckets of DWELL_LE seconds), and merged PRs whose closing issue's comments from its implement claim
to the merge are only Slot:, Job:, Grade:, Evidence:, Done:, Freed:, Timeout:, Prove:, Prove-retry:, Main: and Stage:
lines, a slot's comment signed `-- <slot>` by the push filter or a merge comment, and, for a PR holding a Picker merge
(#2101) comment, so are its own comments and reviews to the merge (unattended); a malformed state file is read as
empty, with one line on stderr. Slots of running workers (worker_work_entries on Prometheus) that the picker's --slots
list holds are busy with a worker_task_info naming a running or fix item, free when empty, busy while the guest's CPU
over 15 min (worker_cpu_usage_nanoseconds) is FLAT cores or more or a process in it has the
heavy-work lock open (worker_heavy_lock_open: it waits for the lock or holds it while the host's nix-daemon builds,
nixos-config#2073), else stuck: an idle claim's guest with no CPU reading is stuck, as before the reading existed.

Assignment (nixos-config#2054), only when Prometheus was read: per repository read whole and state but hold, the items
no worker_task_info names by repo and number (unassigned) and the age of the oldest; per job kind of --slots, the free
slots taking it, a windowed slot only as the picker serves it (nixos-config#2389); and per --slots host with a deploy
record its deployed sha, whatever Prometheus said.

Pool branches (nixos-config#2091), per repository: the refs/heads/pool/ branches, read page by page up to --max-pages
under refPrefix refs/heads/ (under refs/heads/pool/ GitHub finds no pull request, nixos-config#2250),
that hold commits its default branch lacks and are the head of no pull request (any state) at their tip commit, their
count and the age of the oldest head commit; source <repo>-branches, truncated when the page cap stopped the read. Ahead
is aheadBy of Ref.compare, the default branch as base and the branch as head, asked in aliased queries of up to 100
refs each for the refs with no such pull request: GitHub fails a query asking compare inside the refs connection.

Usage: factory-outcomes --out FILE --state DIR --deploy-dir DIR --clone DIR --owner OWNER --repos a,b
       --deploy-repo REPO --live-since ISO8601 --await-since ISO8601 --prometheus URL --probes FILE --slots FILE
       [--remote URL] [--days N] [--now ISO8601] [--max-pages N] [--deadline-seconds N]
       factory-outcomes --list   (the metric names it can write, one per line)"""

from __future__ import annotations

import argparse
import http.client
import itertools
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "factory-machine"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "factory-pick"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from factory_machine import AUTHOR, EDGE, TABLE, fire
from factory_pick import windowed

HARNESSES = ("claude", "codex", "pi")
UNKNOWN = "unknown"
GRADE = re.compile(r"Grade:[ \t]*(10|[0-9])/10[ \t]*\(head ([0-9a-fA-F]{7,40})\)")
STAGE = re.compile(r"[ \t]*\**Stage:\**[ \t]*([0-9]+)\**[ \t\r]*")
STAGES = tuple(str(s.number) for s in TABLE.stages)
TOP = int(STAGES[-1])
LIVE = re.compile(r"^Live:[ \t]+(PASS|FAIL)[ \t]+\(([0-9a-fA-F]{7,40})\)[ \t]+(\S+)", re.MULTILINE)
HARNESS = re.compile(r"^Harness:[ \t]*(\S+)[ \t\r]*$", re.MULTILINE)
MODEL = re.compile(r"^Model:[ \t]*(\S+)[ \t\r]*$", re.MULTILINE)
QUERY = """query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 50, after: $after, states: [OPEN, MERGED, CLOSED],
                 orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number state author { login } body createdAt updatedAt mergedAt closedAt headRefOid isDraft mergeable
        mergeCommit { oid }
        labels(first: 20) { totalCount nodes { name } }
        closingIssuesReferences(first: 1) {
          totalCount
          nodes {
            number author { login } createdAt labels(first: 20) { totalCount nodes { name } }
            comments(last: 100) { nodes { author { login } body createdAt } }
          }
        }
        commits(last: 100) { nodes { commit { oid committedDate } } }
        files(first: 100) { pageInfo { hasNextPage } nodes { path } }
        comments(last: 100) { nodes { author { login } body createdAt } }
        reviews(last: 100, states: [APPROVED, CHANGES_REQUESTED, COMMENTED]) {
          nodes { author { login } body createdAt: submittedAt }
        }
      }
    }
  }
}"""
HOSTLESS = re.compile(r"docs/.+|[^/]+\.md|scripts/(?:test[-_][^/]+|fixtures/.+|glue-ratchet/.+"
                      r"|path-pointers\.allow)|flake-modules/[^/]+-check\.nix|modules/homelab/monitoring/rules/tests/.+"
                      r"|comment-ban-baseline\.json|statix\.toml|devenv\.(?:nix|lock|yaml)")
WRAPPER = re.compile(r"flake\.(?:nix|lock)|flake-modules/deploy\.nix|pkgs/patches/deploy-rs[^/]*")
REACH = re.compile(rf"hosts/([^/]+)/(?!ssh_known_hosts$).+|{HOSTLESS.pattern}")
OWNED = ((re.compile(r"pkgs/(?:factory-pick|factory-outcomes|factory-machine|deploy-due)/.+"
                     r"|modules/homelab/(?:factory-pick|factory-outcomes|deploy-units|nixpkgs-weekly-lane)\.nix"),
          "lenovo-21CB001PMX"),
         (re.compile(r"pkgs/authentik/.+|modules/homelab/authentik/.+"
                     r"|modules/homelab/(?:edge|assistant|assistant-port|assistant-secrets|authentik)\.nix"),
          "acer-swift"))
POOL = "agent:pool-"
STATES = ("ready", "running", "hold", "parked")
POOLS = {f"{POOL}{s}" for s in STATES}
PAUSE = f"{POOL}pause"
CLASSES = ("epic", "question", "needs-owner", "blocked", "tracking")
ISSUES = """query($owner: String!, $name: String!, $states: [IssueState!], $since: DateTime, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 50, after: $after, states: $states, filterBy: {createdBy: $owner, since: $since}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number author { login } createdAt
        timelineItems(first: 100, itemTypes: [LABELED_EVENT, UNLABELED_EVENT, CLOSED_EVENT, REOPENED_EVENT]) {
          pageInfo { hasNextPage }
          nodes {
            __typename
            ... on LabeledEvent { createdAt label { name } }
            ... on UnlabeledEvent { createdAt label { name } }
            ... on ClosedEvent { createdAt }
            ... on ReopenedEvent { createdAt }
          }
        }
      }
    }
  }
}"""
BRANCHES = """query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    refs(refPrefix: "refs/heads/", query: "pool/", first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        target { ... on Commit { oid committedDate } }
        associatedPullRequests(first: 20) { nodes { headRefOid } }
      }
    }
  }
}"""
METRICS = {
    "factory_pr_opened_timestamp_seconds": "Unix time the pull request was opened (open, merged or closed).",
    "factory_pr_merged_timestamp_seconds": "Unix time the pull request was merged.",
    "factory_review_first_grade": "The first Grade: N/10 (head <sha>) verdict on the pull request.",
    "factory_review_first_grade_timestamp_seconds": "Unix time of the comment or review holding the first verdict.",
    "factory_review_rounds": "Verdicts up to the first grade of 9 or more, or all while none reached 9.",
    "factory_review_reached": "1 when a verdict reached 9 or more, else 0.",
    "factory_pr_stage": "The PR's review stage: its one stage:N label with one closing issue whose label is not "
    "higher, else 4; a grade counts as a verdict only at a Stage: N at or above it.",
    "factory_pr_live_timestamp_seconds": "Unix time of the newest Live: marker on the PR, by host and result.",
    "factory_pr_ready_timestamp_seconds": "Time of the newest verdict on an open PR's head, while it is 9 or more "
    "and no review claim on the PR is open.",
    "factory_pr_awaiting_live_timestamp_seconds": "Merge time of a deploy-repository PR merged since --await-since and "
    "not yet live on a scheduled host its files reach, or on any host whose newest live reading is a fail.",
    "factory_wip_batches": "Unread deploy batches owed on the host: each deployed prev..sha range holding a merge that "
    "awaits live there, plus one for such merges no deploy has brought yet.",
    "factory_wip_batches_total": "factory_wip_batches summed over the hosts, the rule 7 WIP count.",
    "factory_review_head_wait_seconds": "Seconds from the commit time of the head the newest verdict names to that "
    "verdict: how long a ready head waited for its grade.",
    "factory_pr_merged_by": "Legacy (#2320): 1 per merged PR, by picker when a Picker merge comment is on it, else "
    "coordinator; a copied comment counts. Who merged: factory_pr_merge_actor.",
    "factory_pr_merge_actor": "1 per merged PR: picker only on the picker unit's own journal merge of the PR's head "
    "and its matching Picker merge receipt, coordinator when the journal covers the merge and holds neither, else "
    "unknown.",
    "factory_merges": "PRs merged in the --days window, by merge actor.",
    "factory_deliveries": "Deploy-repository PRs merged in the --days window, one per PR and landed sha: unattended "
    "(picker merge, no intervention, every source read, each target's own Live-check passed on a revision holding the "
    "merge), assisted (an intervention seen), unverified, unknown (a source missing) or excluded (before "
    "--live-since).",
    "factory_delivery_interventions": "factory_deliveries PRs with an intervention of the kind before their delivery.",
    "factory_delivery_gaps": "factory_deliveries PRs whose hands-off claim lacks the source.",
    "factory_pr_hand_live_markers": "Live: PASS|FAIL lines on a deploy-repository PR merged since --live-since: each "
    "a reading posted by hand.",
    "factory_pr_merge_to_live_seconds": "Seconds from the merge to the host's verified live reading.",
    "factory_prs_merged_24h": "PRs of the repository merged in the 24 h before the run, of those read.",
    "factory_prs_delivered_24h": "Deploy-repository PRs merged since --live-since whose delivery finished in the 24 h "
    "before the run: the last verified live reading, or the merge when no host awaited it.",
    "factory_pr_verified_live_timestamp_seconds": "Sample time at which the host was first found live with the merge.",
    "factory_pr_deployed_timestamp_seconds": "Record time of the first deploy of the host seen containing the merge.",
    "factory_pin_behind_seconds": "Age of the oldest merged PR of a repository the deploy repository's flake.lock "
    "on main does not pin yet, 0 when it pins them all.",
    "factory_issues": "Open issues by current class and state.",
    "factory_issue_state_seconds": "Seconds the issues spent open in each class and state in the last --days days.",
    "factory_issue_rework_rounds": "Returns from ready to running after the first run, in the last --days days, for an "
    "issue that ran (not review fix rounds).",
    "factory_triage_relabels": "Triage verdicts corrected in the last --days days: a class label swapped for another "
    "after a pool label, or ready to hold before running.",
    "factory_pr_tokens": "Tokens of a merged PR's Session: lines' api_request events in Loki up to its merge, by type.",
    "factory_pr_cost_usd": "Estimated USD cost of a merged PR's Session: lines' api_request events in Loki.",
    "factory_pr_tokens_unknown": "1 when a merged PR's Session: lines' tokens or cost are not all known, else 0.",
    "factory_state_items": "Items in each state now.",
    "factory_state_oldest_seconds": "Age in its state of the oldest item in each state, 0 when none.",
    "factory_state_breaches_total": "Entries into a state that passed its limit.",
    "factory_state_dwell_seconds_sum": "Seconds items spent in a state they left.",
    "factory_state_dwell_seconds_count": "Items that left the state.",
    "factory_state_dwell_seconds_bucket": "Items that left the state after at most le seconds in it.",
    "factory_slots": "Worker slots by host and busy, free or stuck.",
    "factory_state_unassigned_items": "Items in each state but hold that no worker_task_info names (no open claim).",
    "factory_state_unassigned_oldest_seconds": "Age in its state of the oldest unassigned item in each state, 0 when "
    "none.",
    "factory_free_slots": "Free picker slots that take each job kind.",
    "factory_slot_host_deployed_info": "1 per picker slot host with a deploy record, labelled with its deployed sha.",
    "factory_pool_branches_without_pr": "Branches under refs/heads/pool/ with commits the default branch lacks and "
    "no pull request (any state) at their tip commit.",
    "factory_pool_branch_without_pr_oldest_seconds": "Age of the oldest such branch's head commit, 0 when none.",
    "factory_pool_recent_branch_without_pr_oldest_seconds": "Age of the oldest such branch whose head commit is "
    "younger than 14 days, 0 when none.",
    "factory_repo_paused": "1 while an open issue of the repository holds agent:pool-pause, else 0.",
    "factory_unattended_merges_total": "Legacy (#2285), not who merged nor a delivery (factory_deliveries): merged PRs "
    "whose closing issue has only Slot:, Job:, Grade:, Evidence:, "
    "Done:, Freed:, Timeout:, Prove:, Prove-retry:, Main: and Stage: lines, slot-signed comments or merge comments "
    "from its implement claim to the merge, and, for a PR holding a Picker merge (#2101) comment, whose own comments "
    "and reviews to the merge are such comments too.",
    "factory_outcomes_source_failed": "1 when the source failed this run, else 0.",
    "factory_outcomes_source_truncated": "1 when the page cap stopped before the window's end or, for "
    "<repo>-issue-timeline, an issue's timeline passed 100 items and was left out, else 0.",
    "factory_outcomes_deploy_unknown": "1 when the host's deploy record names a commit the clone lacks, else 0.",
    "factory_outcomes_last_run_timestamp_seconds": "Unix time of the run that wrote this file.",
}

COUNTERS = {"factory_state_breaches_total", "factory_state_dwell_seconds_sum", "factory_state_dwell_seconds_count",
            "factory_state_dwell_seconds_bucket", "factory_unattended_merges_total"}
DWELL_LE = ("300", "900", "1800", "3600", "7200", "14400", "28800", "86400", "+Inf")
ITEM_STATES = tuple(dict.fromkeys(
    r.state for r in TABLE.rows if r.machine == "work-item"
    and r.state in {s.name for s in TABLE.states if s.machine == "work-item" and s.limit}
    and r.state not in {e.next for e in TABLE.rows if e.machine == "work-item" and e.state == EDGE}))
LIMITS = {**{(s.name, ""): s.limit for s in TABLE.states if s.machine == "work-item" and s.name in ITEM_STATES
             and s.limit}, **{(s, size): n for m, s, size, n in TABLE.sizes if m == "work-item"}}
EXEMPT = {"needs-owner", "tracking", "epic"}
SLOT_STATES = ("busy", "free", "stuck")
ASSIGNABLE = tuple(s for s in ITEM_STATES if s != "hold")
FOREIGN = ("picker", "timer")
UNSEEN = (("review", "merge"),)
ROWS = [r for r in TABLE.rows if r.machine == "work-item" and (r.state, r.event) not in UNSEEN]
PAIRS = [(r.state, r.next) for r in ROWS]
OBSERVED = {(r.state, r.next): r for r in ROWS if r.owner not in FOREIGN
            and r.state != r.next and {r.state, r.next} <= set(ITEM_STATES) and PAIRS.count((r.state, r.next)) == 1}
CAUSED = {(r.state, r.event, r.next): r for r in ROWS
          if r.state != r.next and r.next in ("fix", "mergeable") and PAIRS.count((r.state, r.next)) > 1}
SILENT = set(PAIRS) - {(r.state, r.next) for r in ROWS if r.owner not in FOREIGN}
SEEN = TABLE._replace(rows=tuple(r._replace(owner="exporter") if r in (*OBSERVED.values(), *CAUSED.values()) else r
                                 for r in TABLE.rows))
FLAT = 0.05
MACHINE = re.compile(
    rf"[ \t]*(?:(?:Slot|Job|Grade|Evidence|Done|Freed|Timeout|Prove|Prove-retry|Main):.*|Stage: (?:{'|'.join(STAGES)}))"
)
PICKED = "Picker merge (#2101)"
SIGNED = re.compile(r"-- [a-z0-9]+(?:-[a-z0-9]+)*-(?:dev|pi)[0-9]+[ \t]*")
CLAIMED = re.compile(r"^Slot: \S+\nJob: implement\b", re.MULTILINE)
REVIEWING = re.compile(r"Slot: (\S+)\nJob: review\s*")
PICKER_UNIT = "factory-pick.service"
PICKER_GREP = r'^factory-transition machine=work-item .* event=merge |"do": "(?:merge|comment)"'
MERGED = re.compile(r"factory-transition machine=work-item from=\S+ to=\S+ event=merge item=(\S+#[0-9]+) by=picker "
                    r"result=transition")
RECEIPT = re.compile(rf"{re.escape(PICKED)}: head ([0-9a-f]{{40}}),")
HAND_MERGE = re.compile(r"(?:Coordinator merge|Merged by the coordinator)\b")
PROVED = re.compile(r"(Prove|Prove-retry): \S+ \(head ([0-9a-f]{40})\)")
SUDO_QUERY = '{job="host-journal"} |= "COMMAND="'
SUDO = re.compile(r"\s*(\S+) : .*?\bCOMMAND=(.*)")
SUDO_LIMIT = 5000
AUTOMATED = frozenset({"deploy"})
ACTIONS = (("slot_reset", re.compile(r".*(?:worker-reset|\bsystemctl\b.*\b"
                                     r"(?:worker-|dev-env|container@|systemd-nspawn@)).*")),
           ("recovery", re.compile(r".*(?:nixos-rebuild|switch-to-configuration|--rollback"
                                   r"|\bsystemctl\b.*\b(?:start|restart)\b.*\bdeploy-).*")),
           ("gate_stop", re.compile(r".*\bsystemctl\b.*\b(?:stop|kill|restart|disable|mask)\b"
                                    r".*(?:flake-check|prove|factory-pick|check-commit|gate).*")))
KINDS = ("hand_merge", "hand_proof", "hand_reading", "hand_commit", "steering", "gate_stop", "slot_reset", "recovery",
         "privileged")
GAPS = ("actor", "picker_journal", "sudo_journal", "deploy_journal", "thread", "claim", "targets")
DONE = re.compile(r"Done: PR #[0-9]+ \(head ([0-9a-f]{40})\)")
VERDICTS = ("unattended", "assisted", "unverified", "unknown", "excluded")
ACTORS = ("picker", "coordinator", UNKNOWN)
MERGE_GAP = 900.0
SUDO_STEP, SUDO_LAG = 6 * 3600.0, 900.0


@dataclass(frozen=True)
class Grade:
    grade: int
    head: str
    at: str
    stage: int = TOP


@dataclass(frozen=True)
class Review:
    first: int
    rounds: int
    reached: bool


@dataclass(frozen=True)
class Timeline:
    seconds: dict[tuple[str, str], float]
    now: tuple[str, str]
    open: bool
    rework: int | None
    relabels: int
    since: float
    labels: frozenset[str]


@dataclass(frozen=True)
class Item:
    repo: str
    state: str
    since: float
    limit: float | None
    cause: str = ""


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
            kind = "counter" if name in COUNTERS else "gauge"
            body += [f"# HELP {name} {METRICS[name]}", f"# TYPE {name} {kind}", *rows]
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
        lines = [line for line in (c.get("body") or "").splitlines() if not line.lstrip().startswith(">")]
        ours = [m for line in lines for m in GRADE.finditer(line)
                if any(o.startswith(m.group(2).lower()) for o in oids)]
        if ours:
            found.append(Grade(int(ours[-1].group(1)), ours[-1].group(2).lower(), c.get("createdAt") or "",
                               min((stage([m.group(1)]) for line in lines if (m := STAGE.fullmatch(line))),
                                   default=TOP)))
    return found


def stage(named: list[str]) -> int:
    return int(named[0]) if len(named) == 1 and named[0] in STAGES else TOP


def whole(conn: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    nodes: list[dict[str, Any]] = (conn or {}).get("nodes") or []
    return nodes if (conn or {}).get("totalCount") == len(nodes) else None


def labelled(node: dict[str, Any]) -> int:
    names = whole(node.get("labels"))
    return TOP if names is None else stage([n["name"][6:] for n in names if (n.get("name") or "").startswith("stage:")])


def pr_stage(pr: dict[str, Any]) -> int:
    issues, own = whole(pr.get("closingIssuesReferences")), labelled(pr)
    return own if issues is not None and len(issues) == 1 and own >= labelled(issues[0]) else TOP


def review(verdicts: list[Grade]) -> Review | None:
    """First grade, rounds to reach 9 (all rounds while none did), and whether it did; None without a verdict."""
    if not verdicts:
        return None
    reached = next((i for i, g in enumerate(verdicts) if g.grade >= 9), None)
    rounds = len(verdicts) if reached is None else reached + 1
    return Review(verdicts[0].grade, rounds, reached is not None)


def lives(comments: list[dict[str, Any]]) -> list[Live]:
    """Every whole Live: PASS|FAIL (<sha>) <host> line across the comments."""
    return [Live(m.group(1).lower(), m.group(2).lower(), m.group(3), c.get("createdAt") or "")
            for c in comments for m in LIVE.finditer(c.get("body") or "")]


def live(comments: list[dict[str, Any]]) -> Live | None:
    """The newest whole Live: PASS|FAIL (<sha>) <host> line across the comments."""
    markers = lives(comments)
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
DRV = re.compile(r"/nix/store/[^ ]+\.drv")
DEADLINE = [float("inf")]


def budget(cmd: list[str], cap: float) -> float:
    left = min(cap, DEADLINE[0] - time.monotonic())
    if left <= 0:
        raise subprocess.TimeoutExpired(cmd, 0)
    return left


def git(cwd: pathlib.Path, *argv: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(cwd), *argv]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=budget(cmd, timeout),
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


PIN_URL = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")


def pins(clone: pathlib.Path, owner: str) -> dict[str, tuple[str, float]] | None:
    """(rev, lastModified) of each of `owner`'s repositories a root input of flake.lock on main pins, the older when two
    do; None when the lock is unread."""
    r = git(clone, "show", "main:flake.lock")
    if r.returncode != 0:
        return None
    try:
        nodes = json.loads(r.stdout)["nodes"]
        found: dict[str, tuple[str, float]] = {}
        for ref in nodes["root"]["inputs"].values():
            lock = nodes[ref]["locked"] if isinstance(ref, str) else {}
            m = PIN_URL.search(lock.get("url", ""))
            who, repo = m.groups() if m else ("", "")
            if lock.get("type") == "github":
                who, repo = lock.get("owner"), lock.get("repo")
            if who == owner and repo and lock.get("rev"):
                pin = (lock["rev"].lower(), float(lock["lastModified"]))
                found[repo] = min(found.get(repo, pin), pin, key=lambda x: x[1])
        return found
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"factory-outcomes: flake.lock: {e!r}", file=sys.stderr)
        return None


def behind(pin: tuple[str, float], merges: list[tuple[str, float]], now: float) -> float:
    """Seconds since the oldest merge after the pinned commit's time that is not that commit, 0 when there is none."""
    late = [t for oid, t in merges if t > pin[1] and oid.lower() != pin[0]]
    return now - min(late) if late else 0.0


def graphql(query: str, owner: str, repo: str, after: str | None, *fields: str) -> dict[str, Any]:
    argv = ["gh", "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={repo}"]
    for f in (*fields, *([f"after={after}"] if after else [])):
        argv += ["-f", f]
    r = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=budget(argv, 120))
    if r.returncode != 0:
        raise RuntimeError(f"gh api graphql {repo}: rc {r.returncode}: {r.stderr.strip()[-300:]}")
    repository: dict[str, Any] = json.loads(r.stdout)["data"]["repository"]
    return repository


def mine(nodes: list[dict[str, Any]], login: str) -> list[dict[str, Any]]:
    """The nodes `login` opened, each with only the comments and reviews `login` wrote, its closing issues' too."""
    def by(n: dict[str, Any]) -> bool:
        return bool((n.get("author") or {}).get("login") == login)

    def said(n: dict[str, Any]) -> dict[str, Any]:
        return n | {k: n[k] | {"nodes": [c for c in n[k].get("nodes") or [] if by(c)]}
                    for k in ("comments", "reviews") if n.get(k)}

    def closing(n: dict[str, Any]) -> dict[str, Any]:
        refs = n.get("closingIssuesReferences")
        return {"closingIssuesReferences": refs | {"nodes": [said(i) for i in refs.get("nodes") or []]}} if refs else {}

    return [said(n) | closing(n) for n in nodes if by(n)]


def pulls(owner: str, repo: str, since: float, max_pages: int) -> tuple[list[dict[str, Any]], bool]:
    """The PRs updated since `since`, newest first, page by page; True when the page cap stopped short of it."""
    nodes: list[dict[str, Any]] = []
    after: str | None = None
    for _ in range(max_pages):
        page = graphql(QUERY, owner, repo, after)["pullRequests"]
        nodes += mine(page["nodes"], AUTHOR)
        recent = [n for n in nodes if epoch(n["updatedAt"]) >= since]
        past = any(epoch(n["updatedAt"]) < since for n in page["nodes"])
        if not page["pageInfo"]["hasNextPage"] or past or not page["nodes"]:
            return recent, False
        after = page["pageInfo"]["endCursor"]
    return [n for n in nodes if epoch(n["updatedAt"]) >= since], True


def issues(owner: str, repo: str, since: str, max_pages: int) -> tuple[list[dict[str, Any]], bool]:
    """Every open issue `owner` opened, then the open and closed ones updated since `since` (filterBy.since alone drops
    an open issue not updated since), page by page, the later read winning so that one closed or reopened between the
    passes is read as it is now; True when the page cap stopped short."""
    found: dict[int, dict[str, Any]] = {}
    truncated = False
    for fields in (["states[]=OPEN"], ["states[]=OPEN", "states[]=CLOSED", f"since={since}"]):
        after: str | None = None
        for _ in range(max_pages):
            page = graphql(ISSUES, owner, repo, after, *fields)["issues"]
            found |= {n["number"]: n for n in mine(page["nodes"], AUTHOR)}
            if not page["pageInfo"]["hasNextPage"]:
                break
            after = page["pageInfo"]["endCursor"]
        else:
            truncated = True
    return list(found.values()), truncated


def unopened(owner: str, repo: str, max_pages: int) -> tuple[list[float], bool]:
    """The head commit times of the pool branches ahead of the default branch with no pull request, the refs read page
    by page; True when the page cap stopped short of the last page."""
    nodes: list[dict[str, Any]] = []
    after: str | None = None
    truncated = True
    for _ in range(max_pages):
        refs = graphql(BRANCHES, owner, repo, after)["refs"]
        nodes += refs["nodes"]
        if not refs["pageInfo"]["hasNextPage"] or not refs["nodes"]:
            truncated = False
            break
        after = refs["pageInfo"]["endCursor"]
    tips = [n for n in nodes if n["name"].startswith("pool/")
            and n["target"]["oid"] not in {pr["headRefOid"] for pr in n["associatedPullRequests"]["nodes"]}]
    heads: list[float] = []
    for batch in (tips[k:k + 100] for k in range(0, len(tips), 100)):
        asked = " ".join(f"r{i}: compare(headRef: {json.dumps('refs/heads/' + n['name'])}) {{ aheadBy }}"
                         for i, n in enumerate(batch))
        ahead = graphql("query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { "
                        "defaultBranchRef { " + asked + " } } }", owner, repo, None)["defaultBranchRef"]
        heads += [epoch(n["target"]["committedDate"]) for i, n in enumerate(batch) if ahead[f"r{i}"]["aheadBy"] > 0]
    return heads, truncated


def timeline(issue: dict[str, Any], start: float, now: float) -> Timeline:
    """The issue's label timeline replayed from its creation, the events of one timestamp applied together as a group.
    Its state is the most recently added agent:pool-* label it holds, else unlabelled; its class the first of CLASSES it
    holds, else none. Each interval while open counts to the (class, state) of its start, clipped to [start, now]; `now`
    is the (class, state) at the end. Only groups at or after `start` count rework and relabels, each comparing with the
    last pool state before the group, unlabelled gaps skipped. Rework is an entry into running from ready after the
    first entry into running (a resume from hold is none), None when it was not running inside [start, now]. A
    relabel is triage's verdict corrected: once a pool label was held, one group taking a class label off and adding a
    different one, or the state going from ready to hold before the first entry into running."""
    held: list[str] = []
    seconds: dict[tuple[str, str], float] = {}
    at, is_open, ran, rework, relabels = epoch(issue["createdAt"]), True, False, 0, 0
    cls, state, last, since = "none", "unlabelled", "", at
    for stamp, group in itertools.groupby(issue["timelineItems"]["nodes"], key=lambda e: e["createdAt"]):
        t = epoch(stamp)
        span = min(t, now) - max(at, start)
        if is_open and span > 0:
            seconds[cls, state] = seconds.get((cls, state), 0.0) + span
        at = max(at, t)
        came: set[str] = set()
        gone: set[str] = set()
        for e in group:
            kind, name = e["__typename"], (e.get("label") or {}).get("name", "")
            if name in held:
                held.remove(name)
            if kind == "LabeledEvent":
                held.append(name)
            if name in CLASSES:
                (came if kind == "LabeledEvent" else gone).add(name)
            is_open = kind != "ClosedEvent" and (is_open or kind == "ReopenedEvent")
        cls, was = next((c for c in CLASSES if c in held), "none"), state
        state = next((n.removeprefix(POOL) for n in reversed(held) if n in POOLS), "unlabelled")
        since = since if state == was else t
        if t >= start:
            relabels += bool(last and gone and came - gone) + (last == "ready" and state == "hold" and not ran)
            rework += ran and last == "ready" and state == "running"
        ran = ran or state == "running"
        last = last if state == "unlabelled" else state
    span = now - max(at, start)
    if is_open and span > 0:
        seconds[cls, state] = seconds.get((cls, state), 0.0) + span
    return Timeline(seconds, (cls, state), is_open, rework if any(s == "running" for _, s in seconds) else None,
                    relabels, since, frozenset(held))


def emit_issues(out: Out, repo: str, nodes: list[dict[str, Any]], start: float, now: float
                ) -> tuple[bool, dict[int, Timeline]]:
    """The issue series of one repository, written only once all are read; True when an issue's timeline was cut short
    (that issue left out), and each issue's timeline."""
    counts = {(c, s): 0 for c in (*CLASSES, "none") for s in (*STATES, "unlabelled")}
    seconds: dict[tuple[str, str], float] = {}
    rework: list[tuple[str, int]] = []
    relabels, cut, read = 0, False, {}
    for issue in nodes:
        if issue["timelineItems"]["pageInfo"]["hasNextPage"]:
            cut = True
            continue
        tl = read[issue["number"]] = timeline(issue, start, now)
        for k, v in tl.seconds.items():
            seconds[k] = seconds.get(k, 0.0) + v
        counts[tl.now] += tl.open
        if tl.rework is not None:
            rework.append((str(issue["number"]), tl.rework))
        relabels += tl.relabels
    for (c, s), n in counts.items():
        out.add("factory_issues", n, repo=repo, state=s, **{"class": c})
    for (c, s), v in seconds.items():
        out.add("factory_issue_state_seconds", v, repo=repo, state=s, **{"class": c})
    for number, rounds in rework:
        out.add("factory_issue_rework_rounds", rounds, repo=repo, issue=number)
    out.add("factory_triage_relabels", relabels, repo=repo)
    return cut, read


def limit(state: str, labels: frozenset[str]) -> float | None:
    """The state's limit in seconds, by size label where LIMITS has one; None for a hold of an exempt class."""
    if state == "hold" and labels & EXEMPT:
        return None
    return LIMITS[state, next((x for x in sorted(labels) if (state, x) in LIMITS), "")] * 60.0


def item_key(repo: str, pr: dict[str, Any]) -> str:
    refs = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    return f"{repo}#{refs[0]['number']}" if refs else f"{repo}!{pr['number']}"


def pr_state(pr: dict[str, Any], verdicts: list[Grade], awaiting: bool, before: tuple[str, float] | None = None,
             now: float | None = None) -> tuple[str, float, str] | None:
    """A 9 or more on the head is fix while GitHub calls the PR CONFLICTING, since the kept fix or else now; UNKNOWN
    keeps a kept fix of the same run of grades, so GitHub's recomputing moves nothing. The third field is the event that
    caused a graded state: conflict for a 9 or more held as fix, else grade."""
    if pr.get("mergedAt"):
        return ("merged_not_live", epoch(pr["mergedAt"]), "") if awaiting else None
    if pr.get("state", "OPEN") != "OPEN" or pr.get("isDraft"):
        return None
    head = (pr.get("headRefOid") or "").lower()
    on_head = [g for g in verdicts if head and head.startswith(g.head)]
    if on_head:
        ok = on_head[-1].grade >= 9
        run = list(itertools.takewhile(lambda g: (g.grade >= 9) == ok, reversed(on_head)))
        start = epoch(run[-1].at)
        kept = (*before, "conflict") if before is not None and before[0] == "fix" and before[1] >= start else None
        if ok and pr.get("mergeable") == "CONFLICTING":
            return kept or ("fix", start if now is None else max(start, now), "conflict")
        if ok and pr.get("mergeable") == "UNKNOWN" and kept:
            return kept
        return "mergeable" if ok else "fix", start, "grade"
    pushed = [epoch(n["commit"]["committedDate"]) for n in (pr.get("commits") or {}).get("nodes") or []
              if n["commit"]["oid"].lower() == head and n["commit"].get("committedDate")]
    return "review", max([epoch(pr["createdAt"]), *pushed, *(epoch(g.at) for g in verdicts if g.at)]), ""


def items(repo: str, timelines: dict[int, Timeline], prs: list[tuple[dict[str, Any], tuple[str, float, str] | None]]
          ) -> dict[str, Item]:
    """Each item of one repository in its one state: an issue (repo#N) by its pool label, overridden by its PR's state
    (the later when several), a PR without a closing issue as repo!N."""
    found = {f"{repo}#{n}": Item(repo, tl.now[1], tl.since, limit(tl.now[1], tl.labels))
             for n, tl in timelines.items() if tl.open and tl.now[1] in ("ready", "running", "hold")}
    taken: dict[str, float] = {}
    for pr, st in prs:
        if st is None:
            continue
        key = item_key(repo, pr)
        if st[1] >= taken.get(key, -1.0):
            taken[key] = st[1]
            found[key] = Item(repo, st[0], st[1], limit(st[0], frozenset()), st[2])
    return found


def settle(state: State, current: dict[str, Item], read: set[str], now: float
           ) -> list[tuple[str, str, list[str], str]]:
    """Fold this run's items of the repositories read into the kept ones: an item that left its state adds the time
    to its next state's start (now when none) to the dwell sum and count and one to each bucket it fits, an item past
    its limit one breach per entry, each marked so no later run counts it again. An unread repository's items stay as
    they were. Returned to fire once the state is saved: a kept item seen in another state as the CAUSED row of its
    cause, else its OBSERVED row, or an
    unmatched `<from>-><to>` unless only the picker or the timer has rows for that pair, the rows of UNSEEN left out;
    a first-seen or vanished item and a moved since give nothing."""
    c, fired = state.counters, list[tuple[str, str, list[str], str]]()
    for key, (repo, was, since) in state.items.items():
        new = current.get(key)
        if repo in read and (new is None or (new.state, new.since) != (was, since)):
            left = new.since if new and since <= new.since <= now else now
            c[f"dwell_sum\t{repo}\t{was}"] = c.get(f"dwell_sum\t{repo}\t{was}", 0.0) + left - since
            c[f"dwell_count\t{repo}\t{was}"] = c.get(f"dwell_count\t{repo}\t{was}", 0.0) + 1
            for le in (b for b in DWELL_LE if left - since <= float(b)):
                c[f"dwell_bucket\t{repo}\t{was}\t{le}"] = c.get(f"dwell_bucket\t{repo}\t{was}\t{le}", 0.0) + 1
        if repo in read and new is not None and new.state != was:
            r = CAUSED.get((was, new.cause, new.state)) or OBSERVED.get((was, new.state))
            if r or (was, new.state) not in SILENT:
                fired.append((was, r.event if r else f"{was}->{new.state}", [r.guard] if r else [], key))
    for key, it in current.items():
        mark = f"{key}\t{it.state}\t{it.since!r}"
        if it.limit is not None and now - it.since > it.limit and mark not in state.breached:
            state.breached.add(mark)
            c[f"breaches\t{it.repo}\t{it.state}"] = c.get(f"breaches\t{it.repo}\t{it.state}", 0.0) + 1
    state.items = {k: v for k, v in state.items.items() if v[0] not in read}
    state.items |= {k: (it.repo, it.state, it.since) for k, it in current.items()}
    state.breached &= {f"{k}\t{s}\t{t!r}" for k, (_, s, t) in state.items.items()}
    return fired


def emit_fired(fired: list[tuple[str, str, list[str], str]], prom: pathlib.Path | None) -> None:
    for was, event, holds, key in fired:
        fire("work-item", was, event, holds, item=key, by="exporter", prom=prom, table=SEEN)


def claims(kept: dict[str, tuple[str, str, float]]) -> set[tuple[str, str]]:
    return {(repo, key.split("#", 1)[1]) for key, (repo, s, _) in kept.items()
            if "#" in key and s in ("running", "fix")}


def slot_states(work: list[tuple[dict[str, str], float]], tasks: list[dict[str, str]], live: set[tuple[str, str]],
                listed: set[tuple[str, str]], cpu: dict[tuple[str, str], float],
                locked: frozenset[tuple[str, str]] = frozenset()) -> dict[tuple[str, str], str]:
    busy = {(t.get("node"), t.get("slot")) for t in tasks if (t.get("repo", ""), t.get("issue", "")) in live}
    found: dict[tuple[str, str], str] = {}
    for m, entries in work:
        host, slot = m.get("node", ""), m.get("slot", "")
        if (host, slot) not in listed:
            continue
        working = (host, slot) in busy or cpu.get((host, slot), 0.0) >= FLAT or (host, slot) in locked
        found[host, slot] = "free" if entries == 0 and (host, slot) not in busy else "busy" if working else "stuck"
    return found


def slots(work: list[tuple[dict[str, str], float]], tasks: list[dict[str, str]], live: set[tuple[str, str]],
          listed: set[tuple[str, str]], cpu: dict[tuple[str, str], float],
          locked: frozenset[tuple[str, str]] = frozenset()) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for (host, _), st in slot_states(work, tasks, live, listed, cpu, locked).items():
        found |= {(host, s): found.get((host, s), 0) for s in SLOT_STATES}
        found[host, st] += 1
    return found


def free_by_kind(states: dict[tuple[str, str], str], picked: list[dict[str, Any]], now: datetime) -> dict[str, int]:
    """Per job kind of the --slots list, the free slots that take it at `now`, 0 when none: a windowed slot takes the
    kinds the picker's windowed() leaves it, none outside its window or in the 90 min before its off."""
    return {k: sum(k in e.get("kinds", []) and states.get((e["host"], e["slot"])) == "free"
                   for e in filter(None, (windowed(s, now) for s in picked)))
            for k in dict.fromkeys(k for e in picked for k in e.get("kinds", []))}


def unassigned(current: dict[str, Item], tasks: list[dict[str, str]]) -> dict[str, Item]:
    """The items not on hold that no worker_task_info names: repo#N or repo!N by its repo and number N."""
    named = {(t.get("repo", ""), t.get("issue", "")) for t in tasks}
    return {k: it for k, it in current.items()
            if it.state in ASSIGNABLE and (it.repo, re.split("[#!]", k, maxsplit=1)[1]) not in named}


def paused(timelines: dict[int, Timeline], cut: bool) -> bool | None:
    """Whether an open issue holds agent:pool-pause; None when the read stopped short or an issue's timeline was cut."""
    if cut:
        return None
    return any(tl.open and PAUSE in tl.labels for tl in timelines.values())


def thread(pr: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(((pr.get("comments") or {}).get("nodes") or []) + ((pr.get("reviews") or {}).get("nodes") or []),
                  key=lambda c: c.get("createdAt") or "")


def unattended(pr: dict[str, Any]) -> bool:
    refs = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    if not pr.get("mergedAt") or not refs:
        return False
    merged = epoch(pr["mergedAt"])

    def said(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted((c for c in nodes if (c.get("body") or "").strip() and c.get("createdAt")
                       and epoch(c["createdAt"]) <= merged), key=lambda c: c["createdAt"])

    def quiet(cs: list[dict[str, Any]]) -> bool:
        return all(c["body"].startswith("Coordinator merge") or SIGNED.fullmatch(c["body"].rstrip().split("\n")[-1])
                   or all(MACHINE.fullmatch(line) for line in c["body"].splitlines() if line.strip()) for c in cs)

    issue = said((refs[0].get("comments") or {}).get("nodes") or [])
    own = thread(pr)
    claim = next((i for i, c in enumerate(issue) if CLAIMED.search(c["body"])), None)
    return claim is not None and quiet(issue[claim:]) and (
        not any((c.get("body") or "").startswith(PICKED) for c in own) or quiet(said(own)))


def records(deploy_dir: pathlib.Path) -> dict[str, tuple[str, float]]:
    found = {}
    for f in sorted(deploy_dir.glob("*.sha")):
        try:
            found[f.name.removesuffix(".sha")] = (f.read_text().strip().lower(), f.stat().st_mtime)
        except OSError as e:
            print(f"factory-outcomes: {f} unread: {e}", file=sys.stderr)
    return found


def closures(deploy_dir: pathlib.Path, deploys: dict[str, tuple[str, float]]) -> dict[str, str]:
    """Host -> the sha of the deploy before its recorded one when both have the same toplevel drvPath, from <host>.top
    ("SHA DRV PREV PREVDRV", deploy-due --record); a host whose .top names another rev, an unknown or other drvPath,
    no previous sha, or is missing or unread has none."""
    found = {}
    for host, (sha, _) in deploys.items():
        f = deploy_dir / f"{host}.top"
        try:
            got = f.read_text().split() if f.exists() else []
        except OSError as e:
            print(f"factory-outcomes: {f} unread: {e}", file=sys.stderr)
            got = []
        if len(got) == 4 and got[0].lower() == sha and DRV.fullmatch(got[1]) and got[1] == got[3] \
                and SHA.fullmatch(got[2].lower()):
            found[host] = got[2].lower()
    return found


@dataclass
class State:
    deployed: dict[str, float | None]
    hosts: set[str]
    items: dict[str, tuple[str, str, float]] = field(default_factory=dict)
    breached: set[str] = field(default_factory=set)
    counters: dict[str, float] = field(default_factory=dict)
    unattended: dict[str, float] = field(default_factory=dict)
    same: set[str] = field(default_factory=set)
    sudo: list[tuple[float, str, str, str]] = field(default_factory=list)
    sudo_from: float | None = None
    sudo_through: float | None = None


@dataclass(frozen=True)
class Batch:
    at: float
    sha: str
    live: str
    same: bool
    reach: frozenset[str]
    span: frozenset[str]


@dataclass(frozen=True)
class Loop:
    targets: dict[str, Any]
    checks: dict[str, dict[str, Any]]
    since: float = 0.0
    batches: dict[str, list[Batch]] = field(default_factory=dict)
    owing: dict[str, set[str]] = field(default_factory=dict)
    delivered: list[float] = field(default_factory=list)


NUM = (int, float)


def typed(v: Any, kind: type | tuple[type, ...]) -> Any:
    """v itself when it is a `kind` and not a bool, else TypeError."""
    if isinstance(v, bool) or not isinstance(v, kind):
        raise TypeError(f"{type(v).__name__} is not {kind}")
    return v


def load_state(path: pathlib.Path) -> State:
    """Deploy times by repo#pr@host (None: already deployed when the host was first seen) and the hosts seen; empty when
    missing, and empty with one line on stderr when malformed (a part or stamp of the wrong type)."""
    try:
        text = path.read_text()
    except OSError:
        return State({}, set())
    try:
        data = typed(json.loads(text), dict)
        if "deployed" not in data:
            return State({k: float(typed(v, NUM)) for k, v in data.items()}, {k.rsplit("@", 1)[-1] for k in data})
        return State({k: None if v is None else float(typed(v, NUM)) for k, v in typed(data["deployed"], dict).items()},
                     {typed(h, str) for h in typed(data.get("hosts") or [], list)},
                     {k: (typed(r, str), typed(s, str), float(typed(t, NUM))) for k, (r, s, t) in
                      ((k, typed(v, list)) for k, v in typed(data.get("items") or {}, dict).items())},
                     {typed(m, str) for m in typed(data.get("breached") or [], list)},
                     {k: float(typed(v, NUM)) for k, v in typed(data.get("counters") or {}, dict).items()},
                     {k: float(typed(v, NUM)) for k, v in typed(data.get("unattended") or {}, dict).items()},
                     {typed(k, str) for k in typed(data.get("same") or [], list)},
                     [(float(typed(t, NUM)), typed(h, str), typed(k, str), typed(c, str))
                      for t, h, k, c in (typed(x, list) for x in typed(data.get("sudo") or [], list))],
                     *(None if v is None else float(typed(v, NUM)) for v in (data.get("sudo_from"),
                                                                              data.get("sudo_through"))))
    except (TypeError, ValueError, OverflowError):
        print(f"factory-outcomes: {path} malformed, read as empty", file=sys.stderr)
        return State({}, set())


def dump(state: State) -> str:
    return json.dumps({"deployed": state.deployed, "hosts": sorted(state.hosts),
                       "items": state.items, "breached": sorted(state.breached), "counters": state.counters,
                       "unattended": state.unattended, "same": sorted(state.same), "sudo": state.sudo,
                       "sudo_from": state.sudo_from, "sudo_through": state.sudo_through}, sort_keys=True)


CPU = "max by (node, slot) (rate(worker_cpu_usage_nanoseconds[15m])) / 1e9"
WORK = "worker_work_entries and on (node, slot) (worker_up == 1)"
TASKS, LOCKED = "worker_task_info", "worker_heavy_lock_open == 1"


def vector(url: str, promql: str) -> list[tuple[dict[str, str], float]]:
    with urllib.request.urlopen(f"{url}/api/v1/query?{urllib.parse.urlencode({'query': promql})}",
                                timeout=budget([url, promql], 20)) as r:
        return [(s["metric"], float(s["value"][1])) for s in json.loads(r.read())["data"]["result"]]


def live_checks(deploy_dir: pathlib.Path, hosts: list[str]) -> dict[str, dict[str, Any]]:
    """Each host's <host>.live (deploy-due --live: {"<pr>": {"sha", "check", "result", "at"}}), {} when missing or
    unreadable, with one stderr line when unreadable."""
    found: dict[str, dict[str, Any]] = {}
    for host in hosts:
        f = deploy_dir / f"{host}.live"
        try:
            got = json.loads(f.read_text()) if f.exists() else {}
        except (OSError, ValueError) as e:
            print(f"factory-outcomes: {f} unread: {e}", file=sys.stderr)
            got = {}
        found[host] = got if isinstance(got, dict) else {}
    return found


def journal(since: float) -> list[str] | None:
    """The MESSAGE of each platform-deploy journal entry since `since` with its time, one "AT MESSAGE" string each;
    None when journalctl fails or prints what is not JSON."""
    cmd = ["journalctl", "-q", "--no-pager", "-o", "json", "-t", "platform-deploy", f"--since=@{int(since)}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=budget(cmd, 30))
        if r.returncode != 0:
            raise OSError(f"rc {r.returncode}: {r.stderr.strip()[-300:]}")
        entries = [typed(json.loads(line), dict) for line in r.stdout.splitlines() if line.strip()]
        return [f"{int(e['__REALTIME_TIMESTAMP']) / 1e6} {e['MESSAGE']}" for e in entries
                if isinstance(e.get("MESSAGE"), str)]
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError) as e:
        print(f"factory-outcomes: deploy journal: {e}", file=sys.stderr)
        return None


def batches(clone: pathlib.Path, lines: list[str]) -> dict[str, list[Batch]]:
    """Host -> its deployed batches in time order, from the platform-deploy records (`node=H result=ok sha=S prev=P
    mode=M live=L`, nixos-config#2320): reach is the first-parent commits of S, span those not in P's
    (every one when P is none); a record that is not ok, or whose S or P the clone lacks, is left out."""
    found: dict[str, list[Batch]] = {}
    seen: dict[str, frozenset[str] | None] = {}

    def revs(sha: str) -> frozenset[str] | None:
        if sha not in seen:
            r = git(clone, "rev-list", "--first-parent", sha) if has(clone, sha) else None
            seen[sha] = frozenset(r.stdout.split()) if r and r.returncode == 0 else None
        return seen[sha]

    for line in lines:
        at, _, msg = line.partition(" ")
        f = dict(kv.split("=", 1) for kv in msg.split() if "=" in kv)
        if f.get("result") != "ok" or "node" not in f:
            continue
        reach, prev = revs(f.get("sha", "")), f.get("prev", "")
        before = frozenset() if prev == "none" else revs(prev)
        if reach is not None and before is not None:
            found.setdefault(f["node"], []).append(Batch(float(at), f["sha"], f.get("live", "unknown"),
                                                         f.get("mode") == "same", reach, reach - before))
    return found


def live_on(pr: dict[str, Any], markers: list[Live], host: str, loop: Loop) -> tuple[float | None, bool]:
    """(stamp, failing) from this PR's readings on the host, its Live: PASS|FAIL lines naming the host, the pass or
    fail of its own Live-check in the host's .live record and the deployed batches (a live=pass of one whose reach has
    the merge, a live=fail or mode=same of one whose span has it), merged by time: the stamp is the earliest pass after
    the newest fail, None without one; failing is whether a fail is the newest reading (a pass at the same time
    loses)."""
    entry = loop.checks.get(host, {}).get(str(pr["number"]))
    mine = [(epoch(m.at), m.result) for m in markers if m.host == host and m.at]
    merge = ((pr.get("mergeCommit") or {}).get("oid") or "").lower()
    for b in loop.batches.get(host, []):
        if b.live == "pass" and merge in b.reach or b.same and b.live != "fail" and merge in b.span:
            mine.append((b.at, "pass"))
        elif b.live == "fail" and merge in b.span:
            mine.append((b.at, "fail"))
    if isinstance(entry, dict) and entry.get("result") in ("pass", "fail") and isinstance(entry.get("at"), NUM) \
            and not isinstance(entry.get("at"), bool):
        mine.append((float(entry["at"]), entry["result"]))
    failed = max((t for t, r in mine if r == "fail"), default=None)
    stamp = min((t for t, r in mine if r == "pass" and (failed is None or t > failed)), default=None)
    return stamp, stamp is None and failed is not None


@dataclass(frozen=True)
class Picker:
    first: float | None
    merges: dict[str, list[tuple[float, str]]]
    comments: dict[str, set[str]]


def picker_journal(since: float) -> list[tuple[float, str]] | None:
    """(time, MESSAGE) of the picker unit's merge and comment steps and merge transitions since `since`, kept only when
    journald's trusted _SYSTEMD_USER_UNIT and _UID, which no client sets, are the picker unit's and this user's; None
    when journalctl fails or prints what is not JSON."""
    uid = str(os.getuid())
    cmd = ["journalctl", "-q", "--no-pager", "-o", "json", "--output-fields=MESSAGE,_SYSTEMD_USER_UNIT,_UID",
           f"_SYSTEMD_USER_UNIT={PICKER_UNIT}", f"_UID={uid}", "--case-sensitive=true", f"--grep={PICKER_GREP}",
           f"--since=@{int(since)}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=budget(cmd, 30))
        if r.returncode != 0 and (r.stdout.strip() or r.stderr.strip()):
            raise OSError(f"rc {r.returncode}: {r.stderr.strip()[-300:]}")
        entries = [typed(json.loads(line), dict) for line in r.stdout.splitlines() if line.strip()]
        return [(int(e["__REALTIME_TIMESTAMP"]) / 1e6, e["MESSAGE"]) for e in entries
                if e.get("_SYSTEMD_USER_UNIT") == PICKER_UNIT and e.get("_UID") == uid
                and isinstance(e.get("MESSAGE"), str)]
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError) as e:
        print(f"factory-outcomes: picker journal: {e}", file=sys.stderr)
        return None


def picker(lines: list[tuple[float, str]]) -> Picker:
    """A merge is a merge step (do=merge, its item and sha) whose picker transition (event=merge, the same item)
    follows within MERGE_GAP s, at the step's time; a comment is a comment step's body; first is the oldest line."""
    merges: dict[str, list[tuple[float, str]]] = {}
    comments: dict[str, set[str]] = {}
    pending: dict[str, tuple[float, str]] = {}
    for at, msg in sorted(lines):
        if m := MERGED.fullmatch(msg.strip()):
            step = pending.pop(m.group(1), None)
            if step and 0 <= at - step[0] <= MERGE_GAP:
                merges.setdefault(m.group(1), []).append(step)
            continue
        try:
            s = json.loads(msg)
        except (ValueError, RecursionError):
            continue
        if not isinstance(s, dict) or not isinstance(s.get("item"), str):
            continue
        if s.get("do") == "merge" and isinstance(s.get("sha"), str):
            pending[s["item"]] = (at, s["sha"].lower())
        elif s.get("do") == "comment" and isinstance(s.get("body"), str):
            comments.setdefault(s["item"], set()).add(s["body"].strip())
    return Picker(min((at for at, _ in lines), default=None), merges, comments)


def merge_actor(pr: dict[str, Any], key: str, pk: Picker | None) -> tuple[str, str]:
    """picker when the picker journal reaches back to the merge, holds the picker's merge of the PR's head within
    MERGE_GAP s of GitHub's merge time, and every Picker merge receipt on the PR is one the picker posted naming that
    head; coordinator when the journal reaches back and the PR has neither; else unknown, with the reason."""
    merged, head = epoch(pr["mergedAt"]), (pr.get("headRefOid") or "").lower()
    if pk is None:
        return UNKNOWN, "picker journal unread"
    if pk.first is None or pk.first > merged:
        return UNKNOWN, "picker journal does not reach back to the merge"
    bodies = [(c.get("body") or "").strip() for c in thread(pr) if (c.get("body") or "").startswith(PICKED)]
    events = pk.merges.get(key, [])
    if not bodies and not events:
        return "coordinator", "no picker merge in the journal and no receipt"
    sent = pk.comments.get(key, set())
    on_head = [at for at, sha in events if head and sha == head and abs(at - merged) <= MERGE_GAP]
    posted = [b for b in bodies if b in sent and (m := RECEIPT.match(b)) and m.group(1) == head]
    if on_head and bodies and len(posted) == len(bodies):
        return "picker", f"picker journal merge of {head} at {on_head[0]:.0f}, its receipt posted by the picker"
    return UNKNOWN, (f"conflicting: {len(on_head)} of {len(events)} journal merges on the head at the merge, "
                     f"{len(posted)} of {len(bodies)} receipts posted by the picker")


def sudo_actions(loki: str, start: float, end: float) -> list[tuple[float, str, str, str]] | None:
    """(time, host, kind, command) of each sudo COMMAND= line in Loki's host journals from `start` to `end` by a user
    not in AUTOMATED: its kind in ACTIONS, else privileged; None when Loki fails, answers what is not streams or
    answers SUDO_LIMIT lines (cut)."""
    q = urllib.parse.urlencode({"query": SUDO_QUERY, "start": str(int(start * 1e9)), "end": str(int(end * 1e9)),
                                "limit": str(SUDO_LIMIT), "direction": "forward"})
    try:
        with urllib.request.urlopen(f"{loki}/loki/api/v1/query_range?{q}", timeout=budget([loki, q], 10)) as r:
            streams = json.loads(r.read())["data"]["result"]
        rows = [(int(ts) / 1e9, str(typed(s["stream"], dict).get("host", "")), str(line))
                for s in typed(streams, list) for ts, line in s["values"]]
    except (OSError, ValueError, KeyError, TypeError, OverflowError, http.client.HTTPException,
            subprocess.TimeoutExpired) as e:
        print(f"factory-outcomes: sudo journal {loki}: {e}", file=sys.stderr)
        return None
    if len(rows) >= SUDO_LIMIT:
        print(f"factory-outcomes: sudo journal {loki}: {len(rows)} lines, cut at {SUDO_LIMIT}", file=sys.stderr)
        return None
    found = []
    for at, host, line in rows:
        m = SUDO.match(line)
        if m and m.group(1) not in AUTOMATED:
            kind = next((k for k, rx in ACTIONS if rx.fullmatch(m.group(2))), "privileged")
            found.append((at, host, kind, m.group(2).strip()))
    return found


def read_sudo(state: State, loki: str | None, now: float) -> bool:
    """Read the next SUDO_STEP s of sudo lines after state.sudo_through (the first read starts SUDO_STEP s before now)
    up to SUDO_LAG s before now into state.sudo, the covered span [sudo_from, sudo_through] moved on only by a whole
    read. False when Loki is not given (--sudo-loki) or the read failed."""
    if not loki:
        return False
    stop = now - SUDO_LAG
    start = state.sudo_through if state.sudo_through is not None else stop - SUDO_STEP
    end = min(stop, start + SUDO_STEP)
    if end <= start:
        return True
    got = sudo_actions(loki, start, end)
    if got is None:
        return False
    state.sudo_from = start if state.sudo_from is None else state.sudo_from
    state.sudo = sorted({*state.sudo, *got})
    state.sudo_through = end
    return True


def prune_sudo(state: State, since: float) -> None:
    """Drop the sudo lines before since and move the covered span's start up to it, so a span start older than the
    kept lines never reads as covered."""
    state.sudo = [x for x in state.sudo if x[0] >= since]
    if state.sudo_from is not None:
        state.sudo_from = max(state.sudo_from, since)


def reading(pr: dict[str, Any], host: str, loop: Loop, clone: pathlib.Path) -> dict[str, Any]:
    """The host's own reading of the merge from its .live entry for the PR: pass only for an entry naming its own
    Live-check (not the batch's), result pass, at or after the merge, on a sha holding the merge, with no live=fail of a
    batch holding the merge in its span after it; with the first batch whose span holds the merge."""
    merge, merged = ((pr.get("mergeCommit") or {}).get("oid") or "").lower(), epoch(pr["mergedAt"])
    spans = [b for b in loop.batches.get(host, []) if merge in b.span]
    row: dict[str, Any] = {"batch": spans[0].sha if spans else None}
    entry = loop.checks.get(host, {}).get(str(pr["number"]))
    if not isinstance(entry, dict):
        return row | {"result": "missing"}
    at, sha, check = entry.get("at"), str(entry.get("sha") or "").lower(), entry.get("check")
    row |= {"sha": sha, "check": check, "at": at, "reading": entry.get("result")}
    if not isinstance(at, NUM) or isinstance(at, bool) or not -1e12 < at < 1e12 \
            or entry.get("result") not in ("pass", "fail", "unknown"):
        return row | {"result": "unknown"}
    if entry["result"] != "pass":
        return row | {"result": "fail" if entry["result"] == "fail" else "unverified"}
    if not isinstance(check, str) or check in ("", "batch"):
        return row | {"result": "no_check"}
    held = contained(clone, merge, sha)
    if held is None:
        return row | {"result": "unknown"}
    if not held or float(at) < merged:
        return row | {"result": "stale"}
    if any(b.live == "fail" and b.at > float(at) for b in spans):
        return row | {"result": "fail"}
    return row | {"result": "pass"}


def interventions(pr: dict[str, Any], issue: list[dict[str, Any]], keys: tuple[str, ...], pk: Picker | None,
                  actions: list[tuple[float, str, str, str]], start: float, end: float) -> dict[str, list[str]]:
    """The interventions of KINDS up to `end`: on the PR and on the closing issue from its claim (`issue`), a Live: line
    is a hand reading, a Prove: line the picker journal reaches and does not hold or a Prove-retry: without one for its
    head a hand proof, a
    coordinator merge comment a hand merge, and any other comment that is neither one the picker posted, a Picker merge
    receipt (merge_actor reads it) nor slot-signed (machine lines alone prove nothing: every comment is the owner's) a
    steer, the last two only where the picker journal reaches (before it is the picker_journal gap); a sudo action from
    `start` its kind."""
    found: dict[str, list[str]] = {}
    sent = set() if pk is None else set().union(*(pk.comments.get(k, set()) for k in keys))
    proved: set[str] = set()
    for c in sorted([*thread(pr), *issue], key=lambda c: c.get("createdAt") or ""):
        body, at = (c.get("body") or "").strip(), c.get("createdAt") or ""
        if not body or not at or epoch(at) > end:
            continue
        told = pk is not None and pk.first is not None and pk.first <= epoch(at)
        kind = None
        if LIVE.search(body):
            kind = "hand_reading"
        elif m := PROVED.match(body):
            if m.group(1) == "Prove" and body in sent or m.group(1) == "Prove-retry" and m.group(2) in proved:
                proved.add(m.group(2))
            elif told:
                kind = "hand_proof"
        elif HAND_MERGE.match(body):
            kind = "hand_merge"
        elif told and not (body in sent or body.startswith(PICKED) or SIGNED.fullmatch(body.split("\n")[-1])):
            kind = "steering"
        if kind:
            found.setdefault(kind, []).append(at)
    for at_s, host, kind, cmd in actions:
        if start <= at_s <= end:
            found.setdefault(kind, []).append(f"{host} {at_s:.0f} {cmd[:160]}")
    return found


def delivery(repo: str, owner: str, pr: dict[str, Any], pk: Picker | None, state: State, loop: Loop,
             clone: pathlib.Path, live_since: float, deploy_read: bool, now: float) -> dict[str, Any]:
    """One evidence row of a merged deploy-repository PR and its verdict: excluded when merged before --live-since,
    assisted on any intervention (a merged head no slot-signed Done: names is a hand commit), unknown when a source of
    GAPS is missing (a file reaching no tracked target is the targets gap), unattended when the picker merged it and
    every target its files reach (but one whose deploy kept the toplevel drvPath) has its own passing reading, else
    unverified."""
    number, merged = str(pr["number"]), epoch(pr["mergedAt"])
    key = f"{owner}/{repo}#{number}"
    who, why = merge_actor(pr, key, pk)
    refs = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    said = sorted(((refs[0].get("comments") or {}).get("nodes") or []) if refs else [],
                  key=lambda c: c.get("createdAt") or "")
    claim = next((i for i, c in enumerate(said) if CLAIMED.search(c.get("body") or "") and c.get("createdAt")), None)
    start = epoch(said[claim]["createdAt"]) if claim is not None else epoch(pr["createdAt"])
    files = pr.get("files") or {}
    owners = [owns(n.get("path") or "") for n in files.get("nodes") or []]
    hostless = (files.get("pageInfo") or {}).get("hasNextPage") is False and bool(owners) \
        and all(o == set() for o in owners)
    touched = reached(pr, loop.targets)
    owed = sorted(h for h in touched if f"{repo}#{number}@{h}" not in state.same)
    hosts = {h: reading(pr, h, loop, clone) for h in owed}
    passed = [float(r["at"]) for r in hosts.values() if r["result"] == "pass"]
    done = max(passed, default=merged) if len(passed) == len(hosts) else None
    keys = (key, *([f"{owner}/{repo}#{refs[0]['number']}"] if refs else []))
    kinds = interventions(pr, said[claim:] if claim is not None else [], keys, pk, state.sudo, start,
                          now if done is None else done)
    if who == "coordinator":
        kinds.setdefault("hand_merge", []).insert(0, why)
    head = (pr.get("headRefOid") or "").lower()
    if not any((m := DONE.match((c.get("body") or "").strip())) and m.group(1) == head
               and SIGNED.fullmatch((c.get("body") or "").rstrip().split("\n")[-1]) for c in [*thread(pr), *said]):
        kinds.setdefault("hand_commit", []).append(head)
    gaps = [g for g, missing in (
        ("actor", who == UNKNOWN), ("picker_journal", pk is None or pk.first is None or pk.first > start),
        ("sudo_journal", state.sudo_from is None or state.sudo_through is None or start < state.sudo_from
         or (start if done is None else done) > state.sudo_through),
        ("deploy_journal", not deploy_read),
        ("thread", any(len(n) >= 100 for n in ((pr.get("comments") or {}).get("nodes") or [],
                                                (pr.get("reviews") or {}).get("nodes") or [], said))),
        ("claim", claim is None), ("targets", not hostless and not touched)) if missing]
    verdict = ("excluded" if merged < live_since else "assisted" if kinds else "unknown" if gaps
               else "unattended" if done is not None and who == "picker" else "unverified")
    was = state.items.get(item_key(repo, pr))
    return {"repo": repo, "pr": int(number), "sha": ((pr.get("mergeCommit") or {}).get("oid") or "").lower(),
            "merged": merged, "item": item_key(repo, pr), "item_state": was[1] if was else None, "actor": who,
            "actor_evidence": why, "claimed": start, "hosts": hosts, "delivered": done, "interventions": kinds,
            "gaps": gaps, "verdict": verdict}


def write_atomic(path: pathlib.Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def reached(pr: dict[str, Any], targets: dict[str, Any]) -> set[str]:
    """The targets a merge's files reach. Every one, unless the files were read whole (100 or fewer, one or more) and
    each has a known owner (owns): then the targets whose node owns a file, none when every file is hostless."""
    files = pr.get("files") or {}
    owners = [owns(n.get("path") or "") for n in files.get("nodes") or []]
    narrow = (files.get("pageInfo") or {}).get("hasNextPage") is False and owners and None not in owners
    return {h for h, t in targets.items() if not narrow or any(t["node"] in o for o in owners if o is not None)}


def owns(path: str) -> set[str] | None:
    """The host nodes whose closure a merged file can change: none for a HOSTLESS path, the dir of hosts/<dir>/, the
    one host that imports an OWNED module or package, None (every host) for anything else."""
    if m := REACH.fullmatch(path):
        return {m[1]} if m[1] else set()
    return next(({node} for rx, node in OWNED if rx.fullmatch(path)), None)


def wraps(pr: dict[str, Any]) -> bool:
    """Whether a merge may change a host's deploy profile beyond its toplevel: its files were not read whole, or one
    is a file the activate wrapper of flake-modules/deploy.nix reads (WRAPPER)."""
    files = pr.get("files") or {}
    return (files.get("pageInfo") or {}).get("hasNextPage") is not False \
        or any(WRAPPER.fullmatch(n.get("path") or "") for n in files.get("nodes") or [])


def reviewing(comments: list[dict[str, Any]]) -> bool:
    """Whether a review claim (Slot: <slot> / Job: review) has no later Done: (any slot's) nor Timeout: <slot>
    (#2397)."""
    claimed: set[str] = set()
    for c in comments:
        body = c.get("body") or ""
        first = body.split("\n", 1)[0].rstrip()
        if m := REVIEWING.fullmatch(body):
            claimed.add(m.group(1))
        elif first.startswith("Done:"):
            claimed.clear()
        elif first.startswith("Timeout: "):
            claimed.discard(first.removeprefix("Timeout: "))
    return bool(claimed)


def ready(pr: dict[str, Any], verdicts: list[Grade], held: bool | None) -> float | None:
    """The time of the newest verdict on an open, non-draft PR's head (a short sha matches), when it is 9 or more,
    GitHub calls the PR MERGEABLE (not CONFLICTING or UNKNOWN), its repository is read as not paused and no review
    claim on it is open (reviewing)."""
    head = (pr.get("headRefOid") or "").lower()
    on_head = [g for g in verdicts if head and head.startswith(g.head)]
    if pr.get("state", "OPEN") != "OPEN" or pr.get("isDraft") or not on_head or on_head[-1].grade < 9 \
            or pr.get("mergeable") != "MERGEABLE" or held is not False or reviewing(thread(pr)):
        return None
    return epoch(on_head[-1].at)


def emit(out: Out, repo: str, pr: dict[str, Any], deploys: dict[str, tuple[str, float]] | None,
         clone: pathlib.Path, state: State, live_since: float, loop: Loop, held: bool | None = None,
         kept: dict[str, str] | None = None, now: float | None = None,
         staged: frozenset[str] = frozenset(), actor: str | None = None) -> tuple[str, float, str] | None:
    harness, model = labels(pr.get("body"))
    issues = (pr.get("closingIssuesReferences") or {}).get("nodes") or []
    lab = {"repo": repo, "task": str(issues[0]["number"]) if issues else "none", "pr": str(pr["number"]),
           "harness": harness, "model": model}
    out.add("factory_pr_opened_timestamp_seconds", epoch(pr["createdAt"]), **lab)
    comments = thread(pr)
    commits = [n["commit"]["oid"] for n in (pr.get("commits") or {}).get("nodes") or []]
    at_stage = pr_stage(pr)
    verdicts = [g for g in grades(comments, commits) if g.stage >= at_stage]
    out.add("factory_pr_stage", at_stage, **lab)
    r = review(verdicts)
    if r:
        out.add("factory_review_first_grade", r.first, **lab)
        out.add("factory_review_rounds", r.rounds, **lab)
        out.add("factory_review_reached", 1 if r.reached else 0, **lab)
        if verdicts[0].at:
            out.add("factory_review_first_grade_timestamp_seconds", epoch(verdicts[0].at), **lab)
        dated = [(n["commit"]["oid"].lower(), n["commit"].get("committedDate"))
                 for n in (pr.get("commits") or {}).get("nodes") or []]
        pushed = next((d for o, d in dated if o.startswith(verdicts[-1].head) and d), None)
        if pushed and verdicts[-1].at:
            out.add("factory_review_head_wait_seconds", max(0.0, epoch(verdicts[-1].at) - epoch(pushed)), **lab)
    at = ready(pr, verdicts, held)
    if at is not None:
        out.add("factory_pr_ready_timestamp_seconds", at, **lab)
    markers, marker = lives(comments), live(comments)
    if marker:
        out.add("factory_pr_live_timestamp_seconds", epoch(marker.at), **lab, host=marker.host, result=marker.result)
    merge = (pr.get("mergeCommit") or {}).get("oid")
    was = state.items.get(item_key(repo, pr))
    before = None if was is None else (was[1], was[2])
    if not pr.get("mergedAt") or not merge:
        return pr_state(pr, verdicts, False, before, now)
    out.add("factory_pr_merged_timestamp_seconds", epoch(pr["mergedAt"]), **lab)
    picked = any((c.get("body") or "").startswith("Picker merge (") for c in comments)
    out.add("factory_pr_merged_by", 1, **lab, by="picker" if picked else "coordinator")
    if actor is not None:
        out.add("factory_pr_merge_actor", 1, **lab, actor=actor)
    for host, (sha, at) in (deploys or {}).items():
        key = f"{repo}#{pr['number']}@{host}"
        if key not in state.deployed and host not in staged and contained(clone, merge.lower(), sha):
            state.deployed[key] = at if host in state.hosts else None
            prev = (kept or {}).get(host)
            if host in state.hosts and prev and not wraps(pr) and contained(clone, merge.lower(), prev) is False:
                state.same.add(key)
        stamp = state.deployed.get(key)
        if stamp is not None:
            out.add("factory_pr_deployed_timestamp_seconds", stamp, **lab, host=host)
    recent, awaiting, done = epoch(pr["mergedAt"]) >= live_since, False, [epoch(pr["mergedAt"])]
    if deploys is not None and recent:
        out.add("factory_pr_hand_live_markers", len(markers), **lab)
        owed = set() if marker is not None and marker.host == "none" \
            or epoch(pr["mergedAt"]) <= loop.since else reached(pr, loop.targets)
        owed -= {h for h in owed if f"{repo}#{pr['number']}@{h}" in state.same}
        for host, t in loop.targets.items():
            at, failing = live_on(pr, markers, host, loop)
            if at is not None:
                out.add("factory_pr_verified_live_timestamp_seconds", at, **lab, host=host)
                out.add("factory_pr_merge_to_live_seconds", max(0.0, at - epoch(pr["mergedAt"])), **lab, host=host)
                done.append(at)
            elif failing or t["scheduled"] and host in owed:
                awaiting = True
                out.add("factory_pr_awaiting_live_timestamp_seconds", epoch(pr["mergedAt"]), **lab, host=host)
                into = next((b.sha for b in loop.batches.get(host, []) if merge.lower() in b.span), "pending")
                loop.owing.setdefault(host, set()).add(into)
        if not awaiting:
            loop.delivered.append(max(done))
    return pr_state(pr, verdicts, awaiting)


def main(argv: list[str] | None = None) -> int:
    import pr_tokens

    started = time.monotonic()

    if (sys.argv[1:] if argv is None else argv) == ["--list"]:
        print("\n".join(METRICS))
        return 0
    p = argparse.ArgumentParser()
    for opt in ("--out", "--state", "--deploy-dir", "--clone", "--owner", "--repos", "--deploy-repo", "--live-since",
                "--await-since"):
        p.add_argument(opt, required=True)
    p.add_argument("--prometheus", required=True)
    p.add_argument("--probes", required=True)
    p.add_argument("--slots", required=True)
    p.add_argument("--remote")
    p.add_argument("--loki")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--now")
    p.add_argument("--transitions", type=pathlib.Path)
    p.add_argument("--evidence", type=pathlib.Path)
    p.add_argument("--sudo-loki")
    p.add_argument("--max-pages", type=int, default=20)
    p.add_argument("--deadline-seconds", type=float, default=220)
    a = p.parse_args(argv)
    DEADLINE[0] = started + a.deadline_seconds
    now = datetime.fromisoformat(a.now) if a.now else datetime.now().astimezone()
    since = (now - timedelta(days=a.days)).timestamp()
    clone, state_file = pathlib.Path(a.clone), pathlib.Path(a.state) / "deployed.json"
    out, state = Out(), load_state(state_file)
    git_ok = refresh(clone, a.remote or f"https://github.com/{a.owner}/{a.deploy_repo}.git")
    out.add("factory_outcomes_source_failed", 0 if git_ok else 1, source="git")
    deploys = records(pathlib.Path(a.deploy_dir))
    hosts = json.loads(pathlib.Path(a.probes).read_text())
    try:
        work, tasks = vector(a.prometheus, WORK), [m for m, _ in vector(a.prometheus, TASKS)]
        cpu, waiting, whole = {(m.get("node", ""), m.get("slot", "")): v for m, v in vector(a.prometheus, CPU)}, \
            frozenset((m.get("node", ""), m.get("slot", "")) for m, _ in vector(a.prometheus, LOCKED)), True
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.TimeoutExpired) as e:
        print(f"factory-outcomes: prometheus {a.prometheus}: {e}", file=sys.stderr)
        work, tasks, cpu, waiting, whole = [], [], {}, frozenset(), False
    out.add("factory_outcomes_source_failed", 0 if whole else 1, source="prometheus")
    lines = journal(epoch(a.await_since))
    out.add("factory_outcomes_source_failed", 0 if lines is not None else 1, source="deploy-journal")
    loop = Loop(hosts, live_checks(pathlib.Path(a.deploy_dir), sorted(hosts)), epoch(a.await_since),
                batches(clone, lines or []))
    told = picker_journal(since)
    pk = None if told is None else picker(told)
    out.add("factory_outcomes_source_failed", 0 if pk is not None else 1, source="picker-journal")
    if a.sudo_loki:
        out.add("factory_outcomes_source_failed", 0 if read_sudo(state, a.sudo_loki, now.timestamp()) else 1,
                source="sudo-journal")
    prune_sudo(state, since)
    rows: dict[tuple[str, int, str], dict[str, Any]] = {}
    actors: dict[str, dict[str, int]] = {}
    merged: list[tuple[str, str, float, list[str]]] = []
    unpinned: dict[str, list[tuple[str, float]]] = {}
    for host, (sha, _) in deploys.items():
        out.add("factory_outcomes_deploy_unknown", 0 if has(clone, sha) else 1, host=host)
    kept = closures(pathlib.Path(a.deploy_dir), deploys)
    staged = frozenset(h for h in deploys if (pathlib.Path(a.deploy_dir) / f"{h}.boot").exists())
    window = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    current: dict[str, Item] = {}
    read: set[str] = set()
    pulled: set[str] = set()
    for repo in a.repos.split(","):
        timelines: dict[int, Timeline] | None = None
        cut = False
        try:
            found, capped = issues(a.owner, repo, window, a.max_pages)
            cut, timelines = emit_issues(out, repo, found, since, now.timestamp())
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            print(f"factory-outcomes: {repo} issues: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source=f"{repo}-issues")
        else:
            out.add("factory_outcomes_source_failed", 0, source=f"{repo}-issues")
            out.add("factory_outcomes_source_truncated", 1 if capped else 0, source=f"{repo}-issues")
            out.add("factory_outcomes_source_truncated", 1 if cut else 0, source=f"{repo}-issue-timeline")
        held = None if timelines is None else paused(timelines, cut or capped)
        if held is not None:
            out.add("factory_repo_paused", 1 if held else 0, repo=repo)
        try:
            nodes, truncated = pulls(a.owner, repo, since, a.max_pages)
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            print(f"factory-outcomes: {repo}: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source=repo)
            continue
        out.add("factory_outcomes_source_failed", 0, source=repo)
        out.add("factory_outcomes_source_truncated", 1 if truncated else 0, source=repo)
        pulled.add(repo)
        if repo != a.deploy_repo:
            unpinned[repo] = [((n.get("mergeCommit") or {}).get("oid") or "", epoch(n["mergedAt"]))
                              for n in nodes if n.get("mergedAt")]
        prs = []
        actors[repo] = dict.fromkeys(ACTORS, 0)
        for pr in nodes:
            landed = pr.get("mergedAt") and (pr.get("mergeCommit") or {}).get("oid") and epoch(pr["mergedAt"]) >= since
            who = merge_actor(pr, f"{a.owner}/{repo}#{pr['number']}", pk)[0] if landed else None
            prs.append((pr, emit(out, repo, pr, deploys if repo == a.deploy_repo else None, clone, state,
                                 epoch(a.live_since), loop, held, kept=kept, now=now.timestamp(), staged=staged,
                                 actor=who)))
            if who is not None:
                actors[repo][who] += 1
            if landed and repo == a.deploy_repo:
                row = delivery(repo, a.owner, pr, pk, state, loop, clone, epoch(a.live_since),
                               lines is not None and git_ok, now.timestamp())
                rows[repo, row["pr"], row["sha"]] = row
            k = f"{repo}#{pr['number']}"
            if unattended(pr) and epoch(pr["mergedAt"]) >= since and k not in state.unattended:
                state.unattended[k] = epoch(pr["mergedAt"])
                state.counters[f"unattended\t{repo}"] = state.counters.get(f"unattended\t{repo}", 0.0) + 1
            if pr.get("mergedAt"):
                merged.append((repo, str(pr["number"]), epoch(pr["mergedAt"]), pr_tokens.sessions(pr.get("body"))))
        if timelines is not None and not capped and not truncated:
            read.add(repo)
            current |= items(repo, timelines, prs)
    fired = settle(state, current, read, now.timestamp())
    state.unattended = {k: t for k, t in state.unattended.items() if t >= since}
    for repo in sorted(read):
        for s in ITEM_STATES:
            ages = [now.timestamp() - it.since for it in current.values() if (it.repo, it.state) == (repo, s)]
            out.add("factory_state_items", len(ages), repo=repo, state=s)
            out.add("factory_state_oldest_seconds", max(ages, default=0.0), repo=repo, state=s)
            for name, counter in (("factory_state_breaches_total", "breaches"),
                                  ("factory_state_dwell_seconds_sum", "dwell_sum"),
                                  ("factory_state_dwell_seconds_count", "dwell_count")):
                out.add(name, state.counters.get(f"{counter}\t{repo}\t{s}", 0.0), repo=repo, state=s)
            for le in DWELL_LE:
                n = state.counters.get(f"dwell_bucket\t{repo}\t{s}\t{le}", 0.0)
                out.add("factory_state_dwell_seconds_bucket", n, repo=repo, state=s, le=le)
        out.add("factory_unattended_merges_total", state.counters.get(f"unattended\t{repo}", 0.0), repo=repo)
    for repo in a.repos.split(","):
        try:
            heads, capped = unopened(a.owner, repo, a.max_pages)
        except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            print(f"factory-outcomes: {repo} branches: {e}", file=sys.stderr)
            out.add("factory_outcomes_source_failed", 1, source=f"{repo}-branches")
            continue
        out.add("factory_outcomes_source_failed", 0, source=f"{repo}-branches")
        out.add("factory_outcomes_source_truncated", 1 if capped else 0, source=f"{repo}-branches")
        for name, value in (("factory_pool_branches_without_pr", len(heads)),
                            ("factory_pool_branch_without_pr_oldest_seconds",
                             now.timestamp() - min(heads, default=now.timestamp())),
                            ("factory_pool_recent_branch_without_pr_oldest_seconds", now.timestamp() - min(
                                (h for h in heads if now.timestamp() - h < 14 * 24 * 3600), default=now.timestamp()))):
            out.add(name, value, repo=repo)
    picked = json.loads(pathlib.Path(a.slots).read_text())
    listed = {(e["host"], e["slot"]) for e in picked}
    for (host, s), n in sorted(slots(work, tasks, claims(state.items), listed, cpu, waiting).items()):
        out.add("factory_slots", n, host=host, state=s)
    if whole:
        for kind, n in sorted(free_by_kind(slot_states(work, tasks, claims(state.items), listed, cpu), picked,
                                           now).items()):
            out.add("factory_free_slots", n, kind=kind)
        loose = unassigned(current, tasks)
        for repo in sorted(read):
            for s in ASSIGNABLE:
                ages = [now.timestamp() - it.since for it in loose.values() if (it.repo, it.state) == (repo, s)]
                out.add("factory_state_unassigned_items", len(ages), repo=repo, state=s)
                out.add("factory_state_unassigned_oldest_seconds", max(ages, default=0.0), repo=repo, state=s)
    for host in sorted({e["host"] for e in picked} & deploys.keys()):
        out.add("factory_slot_host_deployed_info", 1, host=host, sha=deploys[host][0])
    if unpinned:
        locked = pins(clone, a.owner)
        out.add("factory_outcomes_source_failed", 0 if locked is not None else 1, source="flake-lock")
        for repo, done in unpinned.items():
            if locked and repo in locked:
                out.add("factory_pin_behind_seconds", behind(locked[repo], done, now.timestamp()), repo=repo)
    if a.loki:
        whole = pr_tokens.export(out.add, a.loki, merged, a.days, DEADLINE[0] - 20,
                                 pathlib.Path(a.state) / "pr-tokens.txt", now.timestamp())
        out.add("factory_outcomes_source_failed", 0 if whole else 1, source="loki")
    for repo, by in sorted(actors.items()):
        for who in ACTORS:
            out.add("factory_merges", by[who], repo=repo, actor=who)
    if a.deploy_repo in pulled:
        counted = [r for r in rows.values() if r["verdict"] != "excluded"]
        for v in VERDICTS:
            out.add("factory_deliveries", sum(r["verdict"] == v for r in rows.values()), repo=a.deploy_repo, verdict=v)
        for k in KINDS:
            out.add("factory_delivery_interventions", sum(k in r["interventions"] for r in counted),
                    repo=a.deploy_repo, kind=k)
        for g in GAPS:
            out.add("factory_delivery_gaps", sum(g in r["gaps"] for r in counted), repo=a.deploy_repo, gap=g)
    day = now.timestamp() - 86400
    for repo in sorted(pulled):
        out.add("factory_prs_merged_24h", sum(1 for r, _, t, _ in merged if r == repo and t >= day), repo=repo)
    if lines is not None and git_ok and a.deploy_repo in pulled:
        out.add("factory_prs_delivered_24h", sum(1 for t in loop.delivered if t >= day), repo=a.deploy_repo)
        for host in sorted(hosts):
            out.add("factory_wip_batches", len(loop.owing.get(host, ())), host=host)
        out.add("factory_wip_batches_total", sum(len(v) for v in loop.owing.values()))
    state.hosts |= {h for h, (sha, _) in deploys.items() if has(clone, sha)}
    out.add("factory_outcomes_last_run_timestamp_seconds", now.timestamp())
    try:
        write_atomic(state_file, dump(state))
        emit_fired(fired, a.transitions)
        write_atomic(pathlib.Path(a.out), out.text())
    except OSError as e:
        print(f"factory-outcomes: cannot write: {e}", file=sys.stderr)
        return 1
    try:
        if a.evidence and a.deploy_repo in pulled:
            write_atomic(a.evidence, json.dumps([rows[k] for k in sorted(rows)], indent=1, sort_keys=True) + "\n")
        elif a.evidence:
            a.evidence.unlink(missing_ok=True)
    except OSError as e:
        print(f"factory-outcomes: evidence {a.evidence}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
