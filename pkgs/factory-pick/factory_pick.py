#!/usr/bin/env python3
"""One stateless pass of the picker (#1688): read the open sammasak items of each --repo and the slot panes of each
host, reap the slots whose claimed job is finished and free them once their pane has exited, hold an item whose
closing comment is outside the grammar and free its exited slot, park PRs out of rounds, claim the oldest job per free
slot with a Slot: comment and a fresh session in the slot's Herdr workspace, and start scripts/prove-pr.py once per
head graded 9 or more and main in each --prove host's idle prove pane, one PR per pass (#2575): hotfix first, then
oldest passing grade first, that PR read open again just before, then post Prove: and Main: on it; a
proof whose prove-pr.py argv names a PR of a --repo that is no longer among the open items gets ctrl+c in its pane
when a read of that PR at once says it is not open (an unread state interrupts nothing, #2527), and each open member
of it whose Prove: on its head still counts gets Prove-retry:, so it is proved again; a proof
that found another one running on its host (prove-pr.py exit 7) posts Prove-retry:, and the head is proved again next
tick; a head whose proof passed is not proved again on a newer main (#1195), except a nixos-config head whose
`Live-check:` names moved, which gets `--carry <that main> --head <head>` before any other PR of its hotfix rank
(#2536), one with a failed proof none. With --merge (on in modules/homelab/factory-pick.nix's unit since rule 2
names the picker; without it no merge and no carry, a head is proved once) it squash-merges (#2101, #2320), one PR
per repo a tick, with --match-head-commit after re-reading head, labels, state, main, its newest proof, its comments
and its reviews, a linked open PR whose linked issue holds an implement claim closed by that slot's signed
`Done: PR #<n>`, whose last grade on its exact head by a slot that neither implemented nor fixed it is 9 or more,
inside a review claim whose comment id, slot and PR head the picker recorded in --reviews when it posted that
claim, the slot one of --slots, the recorded head the grade's head and the PR's head (a moved head is due a new
review), with no second Grade: inside that claim (a claim any other writer of the account posts counts for no merge; a
missing or unreadable file or a record with no head counts none), with no grade
under 9 on that head in or after its comment or in any of its PR reviews or review comments, with no review claim
without a later Done: (any slot's, as closing reads it) or Timeout: of its slot (read again before the merge, #2397),
with an Evidence: line naming a command and its result (`<command> -> <result>` or `<command>: <result>`) and ends in
exec-pool-push-filter's `-- <slot>` signature of its review claim's own slot, whose newest prove/pr-plus-main status
on that head is success on whatever main it names (a carry included) and names `hosts=n/m` with every host's toplevel
drvPath evaluated (#2352) and,
unless every file is PROSE, ends `live=ok:<digest>` with the digest of the body's `Live-check:` names, read again
before the merge (prove-pr found a check liveChecks declares on the tree for each host whose toplevel the PR changes,
else `no live check`, #2427; a body whose names moved since a passing proof is proved once
more on the current main), that
GitHub calls mergeable (behind main is no refusal; a conflict is handed to a fix, an uncomputed one waits), that
changes no PROTECTED file, that carries agent:no-auto-merge on neither it nor its issue, in a repo with no open issue
labelled agent:pool-pause, and, while delivery is unhealthy, at
night while a batch awaits live on a host that is up, or while factory.prom's last run is not newer than main's head
commit (so the picker's own last merge is not yet counted), only when every file is PROSE; then posts the merge
comment, the grade's Evidence: line quoted. An item labelled hotfix, or linked to one, goes first in every queue:
triage, implement, review, fix, prove and merge. Delivery is unhealthy, and no implement or fix job starts, while
factory.prom is unreadable, stale or has a failed source, while Prometheus' up is unread, or while a PR has awaited
live longer than --live-bound on a host whose --deploy-nodes are all up, counted from the latest of its merge and the
opening of each --deploy-window it is now inside (a live fail keeps it awaiting); a host that is off, outside a
--deploy-window (its deploy timer's hours, black-pi's builder window) or waits on a node that is off holds nothing.
A host whose MemAvailable is under --memory-floor, whose memory pressure rate is 0.2 or more, or whose either reading
is missing gets no new implement or fix job. A head
with no grade of its own whose parents, read by API, are a head graded 9 or more and a commit on main is proved first
and then credited with that grade when its newest `Grade survives: <graded> -> <head>` comment (prove-pr.py's, after a
clean merge of main) names both (rule 2, #2396). A slot whose guest has the
heavy-work lock open (worker_heavy_lock_open above 0: it waits for the lock or holds it) is busy like one with a pane,
so it is not reset under its build (#2073). A slot whose kinds hold light-review, too small for a host evaluation
(asus, #2624), takes a review alone, of a skills PR or of a nixos-config PR whose files, read for it each tick, are
each prove-pr's PROSE (NO_EVAL), so its proof evaluates no host; unread files give it none. While the Claude plan's
weekly spend in --plan-file runs more than PACE_BAND ahead of the linear line through its window (#2734), no implement
job starts except on an item that is hotfix or linked to one; an unknown reading holds nothing. Dry run unless
--apply."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, NamedTuple

AUTHOR = "sammasak"
USER = "lukas"
POOL = "agent:pool-"
READY, RUNNING, PARKED, HOLD = "agent:pool-ready", "agent:pool-running", "agent:pool-parked", "agent:pool-hold"
MANUAL = "agent:no-auto-merge"
PAUSE = "agent:pool-pause"
POOLS = {READY, RUNNING, PARKED, HOLD, PAUSE}
DROPS = ("closing_grammar", "unknown_pool_label", "swallowed_failed")
HOTFIX = "hotfix"
STOP = {HOLD, PARKED, "epic", "question", "needs-owner", "blocked", "tracking", "duplicate", "wontfix"}
LIMITED = {"implement", "fix"}
PACE_BAND = 0.10
WEEK = 7 * 24 * 3600
PLAN_FRESH = 30 * 60
DEPLOY = f"{AUTHOR}/nixos-config"
PROVEN = {f"{AUTHOR}/herman", DEPLOY}
SHELLS = {"fish", "bash", "zsh", "sh"}
VALUED = {"--check", "--remote", "--workdir", "--lock", "--proof-lock", "--timeout", "--total", "--carry", "--head"}
ROUNDS = 3
BOUND = 3
FRESH = 20 * 60
TIMEOUT = 90 * 60
WAKE_MIN = 15
OFF_MIN = 30
DEADLINE = 150
EXIT_SEC = 30
BACKGROUND = "Background work is running"
SHOWN = "ConditionResult,Result,ConditionTimestampMonotonic,InactiveExitTimestampMonotonic"
STOP_SEC, SSH_SEC, QUOTE = 90, 30, 300
RECORDS_MAX, RECORDS_PER_PR = 1 << 20, 20
COMMENTS_MAX = 16 << 20
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ISSUE = re.compile(r"[1-9][0-9]{0,9}")
TASK = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]{0,99})-([1-9][0-9]{0,9})")
GRADE = re.compile(r"^Grade: (10|[0-9])/10 \(head ([0-9a-f]{7,40})\)", re.MULTILINE)
EVIDENCE = re.compile(r"^Evidence: (?:\S[^\n]*?[ \t]*(?:->|→|:)[ \t]+\S|[^\n]*?`[^`\n]+`[^\n]*?\brc=\d)", re.MULTILINE)
SURVIVES = re.compile(r"Grade survives: ([0-9a-f]{40}) -> ([0-9a-f]{40})")
SIGNED = re.compile(r"\n\n-- \S+$")
PROOF = re.compile(r"(?:UNKNOWN )?main=([0-9a-f]{12}) (?:from=([0-9a-f]{12}) )?tree=[0-9a-f]{12} [0-9]+s"
                   r"(?: hosts=([0-9]+)/([0-9]+))?(?: live=(ok|no):([0-9a-f]{8})(?: fallback=[1-9][0-9]*)?)?"
                   r"(?: built=[0-9]+ reused=[0-9]+)?"
                   r"(?: failed=[A-Za-z0-9_.:,+-]+)?(?: batch=[1-9][0-9]*)?")
LIVE_LINE = re.compile(r"^Live-check:[ \t]*([a-z0-9][a-z0-9-]*)(?:\.(?:[ \t].*)?)?[ \t\r]*$", re.MULTILINE)
PROTECTED = re.compile(r"(?i)(?:.*/)?(?:CLAUDE\.md|AGENTS\.md|SKILL\.md|global-context\.md)"
                       r"|(?:.*/)?(?:\.claude|\.agents|\.codex|\.github|\.githooks|skills|agents|secrets)/.*"
                       r"|(?:.*/)?\.sops\.yaml"
                       r"|modules/programs/cli/(?:claude-code|codex|pi)/.*|modules/homelab/finding\.md"
                       r"|flake\.(?:nix|lock)|scripts/lint_ratchet\.py|scripts/glue-ratchet/.*"
                       r"|(?:scripts/glue-ratchet/)?(?:pkgs/(?:factory-pick|factory-outcomes|factory-machine"
                       r"|nixpkgs-weekly-lane)/.*"
                       r"|scripts/(?:test-factory-pick|test-factory-machine|prove-pr|test-prove-pr|gate_probe)\.py"
                       r"|pkgs/(?:exec-pool-push-filter|worker-start)/.*|modules/(?:workers|core)/.*|lib/users\.nix"
                       r"|devenv\.(?:nix|lock|yaml)|(?:.*/)?ssh_known_hosts"
                       r"|scripts/test-(?:exec-pool-push-filter|worker-start|workers-eval|worker-permissions)\.py"
                       r"|flake-modules/(?:exec-pool-push-filter|worker-start|factory-machine)-check\.nix"
                       r"|modules/homelab/factory-(?:pick|outcomes)\.nix"
                       r"|flake-modules/factory-pick-check\.nix)(?:\.allow)?")
FLOOR = re.compile(r"modules/homelab/(?:edge\.nix|authentik(?:\.nix|-offhost\.nix|/.*)|access/.*|adguardhome\.nix"
                   r"|tailscale\.nix|acme\.nix|ntfy(?:-topics)?\.nix|failure-pages\.nix|monitoring/alertmanager\.nix"
                   r"|postgresql\.nix|sqlite-backup\.(?:nix|py)|deploy-units\.nix)|pkgs/authentik/.*"
                   r"|modules/hardware/disko[^/]*\.nix|flake-modules/(?:hosts|deploy)\.nix|pkgs/patches/deploy-rs[^/]*\.patch"
                   r"|modules/roles/.*|scripts/rotate-secret\.py|Justfile"
                   r"|flake-modules/(?:[^/]*(?:checks?|test)|llm-bench|seventh-host)\.nix|modules/homelab/flake-check\.nix"
                   r"|pkgs/flake-check/.*|lib/python-check\.nix|scripts/(?:check-[^/]+|lint-[^/]+|path-pointers\.awk|gate-probe\.nix)"
                   r"|(?:.*/)?[^/]+\.allow|(?:.*/)?[^/]*baseline[^/]*\.json|statix\.toml|\.gitattributes")
PROSE = re.compile(r"README\.md|CHANGELOG\.md|docs/.*\.md")
LIGHT, SKILLS = "light-review", f"{AUTHOR}/skills"
NO_EVAL = re.compile(r"(?!(?:.*/)?(?:\.claude|skills|agents)/|(?:.*/)?(?:CLAUDE|AGENTS)\.md$|docs/factory-states\.md$)"
                     r"(?:README\.md|CHANGELOG\.md|docs/.*\.md|dashboards/.*\.json)")
CLAIM = re.compile(r"Slot: (\S+)\nJob: (triage|implement|review|fix)(?:\nTask: (" + TASK.pattern + r"))?\s*")
TRIAGE = re.compile(r"Triage: (duplicate|wontfix|tracking|needs-owner|epic|blocked|question|ready)")
NEXT = re.compile(r"Next: (review|hold|parked|none)")
TRY = re.compile(r"(Prove|Prove-retry): \S+ \(head ([0-9a-f]{40})\)[ \t]*(?:\nMain: (\S+)[ \t]*)?(?=\n|$)")
PANE = re.compile(r"Unmatched: (\S+)\nPane: [A-Za-z0-9][A-Za-z0-9._-]*/([A-Za-z0-9][A-Za-z0-9._-]*)"
                  r"#([1-9][0-9]{0,9})\s*")
DONE_PR = re.compile(r"Done: PR #([1-9][0-9]{0,9}) \(head ([0-9a-f]{40})\)")
LINK = re.compile(r"\b(?:closes|fixes|resolves|refs) #([0-9]+)\b", re.IGNORECASE)
AWAITING = re.compile(r'^factory_pr_awaiting_live_timestamp_seconds\{((?:[A-Za-z_]\w*="(?:[^"\\]|\\.)*",?)*)\} (\S+)$',
                      re.MULTILINE)
LAST_RUN = re.compile(r"^factory_outcomes_last_run_timestamp_seconds (\S+)$", re.MULTILINE)
CALENDAR = r"(\*-\*-\*|[A-Z][a-z]{2}(?:[-,][A-Z][a-z]{2})*) (\d\d|\*)(?:\.\.(\d\d))?:(\d\d)(?:/\d+)?(?::\d\d)?"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
SOURCE_FAILED = re.compile(r"^factory_outcomes_source_failed(?:\{.*\})? (\S+)$", re.MULTILINE)
PLAN_UP = re.compile(r"^claude_plan_reading_up (\S+)$", re.MULTILINE)
PLAN_READ = re.compile(r"^claude_plan_reading_timestamp_seconds (\S+)$", re.MULTILINE)
PLAN_USED = re.compile(r'^claude_plan_used_ratio\{window="seven_day"\} (\S+)$', re.MULTILINE)
PLAN_RESET = re.compile(r'^claude_plan_resets_at_timestamp_seconds\{window="seven_day"\} (\S+)$', re.MULTILINE)
PACE_SERIES = 'factory_pick_plan_pace{plan="claude"}'
HELD_SERIES = 'factory_pick_plan_held{plan="claude"}'
SHELL = ("bash -c 'HERDR_AGENT={agent} exec -a {agent} machinectl shell {user}@{slot} "
         "/run/current-system/sw/bin/fish -l -c ")
TRIAGE_LAUNCH = SHELL + "\"exec {cmd} \\$argv[3]\" \"$@\"' bash {repo} {n} 'work on {repo}#{m}'"
LAUNCH = SHELL + "\"exec worker-start {flag}\\$argv[1] \\$argv[2] -- {cmd}\" \"$@\"' bash {repo} {n}"
PROVE = ("bash -c 'd=$(mktemp -d) && trap \"rm -rf $d\" EXIT && "
         "git clone -q --depth 1 git@github.com:sammasak/nixos-config.git \"$d/src\" && "
         "python3 -I \"$d/src/scripts/prove-pr.py\" {carry}\"$0\" \"$1\"; rc=$?; [ $rc != 7 ] || "
         "gh api --silent -X POST \"repos/sammasak/$0/issues/$1/comments\" -f \"body=$(printf %b \"$2\")\"; exit $rc' "
         "{repo} {n} 'Prove-retry: {host} (head {sha})\\nMain: {main}'")
PROVE_BATCH = ("bash -c 'r=$0 h=$1 m=$2; shift 2; ns=(); for ((i=1; i<$#; i+=2)); do ns+=(\"${{!i}}\"); done; "
               "d=$(mktemp -d) && trap \"rm -rf $d\" EXIT && "
               "git clone -q --depth 1 git@github.com:sammasak/nixos-config.git \"$d/src\" && "
               "python3 -I \"$d/src/scripts/prove-pr.py\" --batch \"$r\" \"${{ns[@]}}\"; rc=$?; "
               "[ $rc != 7 ] || while [ $# -gt 1 ]; do "
               "gh api --silent -X POST \"repos/sammasak/$r/issues/$1/comments\" "
               "-f \"body=$(printf \"Prove-retry: %s (head %s)\\nMain: %s\" \"$h\" \"$2\" \"$m\")\"; shift 2; done; "
               "exit $rc' {repo} {host} {main} {members}")
CMD = {"claude": "claude --dangerously-skip-permissions", "pi": "pi --model homelab/local"}


class Failed(Exception):
    pass


class Stuck(Failed):
    pass


class Waits(Failed):
    pass


@dataclass
class Item:
    repo: str
    number: int
    created: str
    labels: set[str]
    pr: bool
    ref: str
    sha: str
    body: str
    comments: list[tuple[int, str]] = field(default_factory=list)
    times: dict[int, float] = field(default_factory=dict)
    main: str = ""
    main_at: float = math.inf
    proof: tuple[str, str] | None = None
    mergeable: bool | None = None
    current: bool = False
    files: list[str] | None = None
    reviewed: list[tuple[int, str]] = field(default_factory=list)
    base: str = ""

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


class Claim(NamedTuple):
    id: int
    slot: str
    job: str
    item: Item
    task: str = ""


@dataclass
class Host:
    runs: dict[str, list[str]] = field(default_factory=dict)
    tails: dict[str, list[str]] = field(default_factory=dict)
    idle: set[str] = field(default_factory=set)
    roots: dict[str, str] = field(default_factory=dict)
    machines: dict[str, str] = field(default_factory=dict)
    proving: dict[str, tuple[str, list[int]]] = field(default_factory=dict)


def log(msg: str) -> None:
    print(f"factory-pick: {msg}", file=sys.stderr)


GH_CALLS = [0]


def run(argv: list[str], timeout: int = 20) -> str:
    GH_CALLS[0] += argv[0] == "gh"
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{argv}: {e}") from e
    if done.returncode != 0:
        raise Failed(f"{argv} exited {done.returncode}: {done.stderr.strip()[:200]}")
    return done.stdout


def herdr_on(host: str) -> list[str]:
    return ["herdr"] if host == socket.gethostname() else ["herdr", "--machine", host]


def parse(argv: list[str]) -> Any:
    try:
        return json.loads(run(argv))
    except ValueError as e:
        raise Failed(f"{argv}: unparsable JSON ({e})") from e


def gh_list(path: str) -> list[dict[str, Any]]:
    got = parse(["gh", "api", "--paginate", path])
    if not isinstance(got, list) or not all(isinstance(i, dict) for i in got):
        raise Failed(f"gh api {path}: not a list of objects")
    return got


@dataclass
class Comments:
    old: dict[str, list[Any]] = field(default_factory=dict)
    new: dict[str, list[Any]] = field(default_factory=dict)
    reads: int = 0

    def of(self, repo: str, number: int, key: list[Any] | None) -> list[list[Any]]:
        k = f"{repo}#{number}"
        if key is not None and (hit := self.old.get(k)) is not None and hit[0] == key:
            self.new[k] = hit
            return list(hit[1])
        self.reads += 1
        rows = [[int(c["id"]), str(c.get("body") or ""), str(c["created_at"])]
                for c in gh_list(f"repos/{repo}/issues/{number}/comments?per_page=100") if author(c) == AUTHOR]
        if key is not None:
            self.new[k] = [key, rows]
        return rows


def key_of(r: dict[str, Any]) -> list[Any] | None:
    u, n = r.get("updated_at"), r.get("comments")
    return [u, n] if isinstance(u, str) and type(n) is int else None


def fill(it: Item, rows: list[list[Any]]) -> None:
    it.comments = [(int(i), str(b)) for i, b, _ in rows]
    it.times = {int(i): datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp() for i, _, t in rows}


def author(raw: Any) -> Any:
    user = raw.get("user") if isinstance(raw, dict) else None
    return user.get("login") if isinstance(user, dict) else None


def reviews(repo: str, number: int) -> list[tuple[int, str]]:
    return [(0, str(r.get("body") or "")) for kind in ("reviews", "comments")
            for r in gh_list(f"repos/{repo}/pulls/{number}/{kind}?per_page=100") if author(r) == AUTHOR]


def failing(comments: list[tuple[int, str]], sha: str, after: int) -> bool:
    return any(int(g) < 9 and sha.startswith(h) for i, b in comments if i >= after for g, h in GRADE.findall(b))


def survivor(comments: list[tuple[int, str]], sha: str) -> tuple[str, str]:
    proved = max((i for i, b in comments if (m := TRY.match(b)) and m.group(1) == "Prove" and m.group(2) == sha),
                 default=math.inf)
    return next(((m.group(1), b) for i, b in sorted(comments, reverse=True) if i > proved
                 and (m := SURVIVES.fullmatch(b.split("\n", 1)[0].rstrip())) and m.group(2) == sha
                 and not SIGNED.search(b.rstrip())), ("", ""))


def reviewing(comments: list[tuple[int, str]]) -> bool:
    """Whether a review claim has no later Done: (any slot's, as closing reads it) nor Timeout: of its slot (#2397)."""
    claimed: set[str] = set()
    for _, body in sorted(comments):
        first = body.split("\n", 1)[0].rstrip()
        if (m := CLAIM.fullmatch(body)) and m.group(2) == "review":
            claimed.add(m.group(1))
        elif first.startswith("Done:"):
            claimed.clear()
        elif first.startswith("Timeout: "):
            claimed.discard(first.removeprefix("Timeout: "))
    return bool(claimed)


def tries(it: Item, word: str) -> Counter[str]:
    return Counter(m.group(3) or "" for _, b in it.comments if (m := TRY.match(b)) and m.group(1) == word
                   and m.group(2) == it.sha)


def proved_on(it: Item) -> set[str]:
    started, busy = tries(it, "Prove"), tries(it, "Prove-retry")
    return {main for main, n in started.items() if n > busy[main]}


def started_on(it: Item) -> str | None:
    return next((m.group(3) or "" for _, b in sorted(it.comments, reverse=True)
                 if (m := TRY.match(b)) and m.group(1) == "Prove" and m.group(2) == it.sha), None)


def live_digest(body: str) -> str:
    return hashlib.sha256("\n".join(sorted(set(LIVE_LINE.findall(body)))).encode()).hexdigest()[:8]


def main_sha(repo: str) -> tuple[str, float]:
    got = parse(["gh", "api", f"repos/{repo}/commits/main"])
    return str(got["sha"]), datetime.fromisoformat(str(got["commit"]["committer"]["date"]).replace("Z", "+00:00")
                                                   ).timestamp()


def read(repo: str, light: bool = False, cache: Comments | None = None) -> list[Item]:
    cache = cache if cache is not None else Comments()
    listed = gh_list(f"repos/{repo}/issues?state=open&per_page=100")
    keys = {r.get("number"): key_of(r) for r in listed}
    raw = [r for r in listed if "pull_request" not in r]
    raw += [{**r, "pr": True} for r in gh_list(f"repos/{repo}/pulls?state=open&per_page=100")]
    items = []
    main: tuple[str, float] | None = None
    try:
        for r in raw:
            if author(r) == AUTHOR:
                head = r.get("head") or {}
                items.append(Item(repo, int(r["number"]), str(r["created_at"]), {str(lb["name"]) for lb in r["labels"]},
                                  "pr" in r, str(head.get("ref") or ""), str(head.get("sha") or ""),
                                  str(r.get("body") or "")))
        for it in items:
            fill(it, cache.of(repo, it.number, keys.get(it.number)))
            good = [h for _, b in it.comments for g, h in GRADE.findall(b) if int(g) >= 9]
            if it.pr and repo in PROVEN and re.fullmatch("[0-9a-f]{40}", it.sha) and good:
                try:
                    main = main or main_sha(repo)
                    base = ""
                    if not any(it.sha.startswith(h) for h in good):
                        got = parse(["gh", "api", f"repos/{repo}/commits/{it.sha}"])
                        parents = [str(c["sha"]) for c in got["parents"]]
                        if len(parents) == 2 and any(parents[0].startswith(h) for h in good) and parse(
                                ["gh", "api", f"repos/{repo}/compare/{parents[1]}...{main[0]}"]
                        )["status"] in ("ahead", "identical"):
                            base = parents[0]
                        else:
                            continue
                    pr = parse(["gh", "api", f"repos/{repo}/pulls/{it.number}"])
                    files = gh_list(f"repos/{repo}/pulls/{it.number}/files?per_page=100")
                    it.reviewed = reviews(repo, it.number)
                    proofs = [s for s in gh_list(f"repos/{repo}/commits/{it.sha}/statuses?per_page=100") if s.get(
                        "context") == "prove/pr-plus-main" and author({"user": s.get("creator")}) == AUTHOR]
                    it.files = [str(f[k]) for f in files for k in ("filename", "previous_filename") if f.get(k)] \
                        if len(files) == pr["changed_files"] else None
                    it.mergeable = None if pr["mergeable"] is None else (
                        pr["mergeable"] is True and pr.get("mergeable_state") != "dirty")
                    it.current = pr["draft"] is False and pr["state"] == "open" and pr["head"]["sha"] == it.sha
                    it.proof = (str(proofs[0]["state"]), str(proofs[0].get("description") or "")) if proofs else None
                    it.main, it.main_at = main
                    it.base = base
                except (Failed, KeyError, TypeError, ValueError) as e:
                    log(f"{it.key}: its merge reads failed ({e!r}), neither proved nor merged this tick")
            elif light and it.pr and repo == DEPLOY:
                try:
                    files = gh_list(f"repos/{repo}/pulls/{it.number}/files?per_page=100")
                    it.files = [str(f[k]) for f in files for k in ("filename", "previous_filename") if f.get(k)] \
                        if len(files) < 3000 else None
                except (Failed, KeyError, TypeError) as e:
                    log(f"{it.key}: its files are unread ({e!r}), no {LIGHT} slot takes it this tick")
    except (KeyError, TypeError, ValueError) as e:
        raise Failed(f"{repo}: an item or comment without its fields ({e})") from e
    return items


def read_ended(repo: str, sids: set[str], cache: Comments | None = None) -> list[Item]:
    cache = cache if cache is not None else Comments()
    raw = parse(["gh", "api", f"repos/{repo}/issues?state=closed&sort=updated&direction=desc&per_page=30"])
    out: list[Item] = []
    if not isinstance(raw, list):
        raise Failed(f"gh api repos/{repo}/issues?state=closed: not a list")
    try:
        for r in (r for r in raw if isinstance(r, dict) and author(r) == AUTHOR):
            mine = cache.of(repo, int(r["number"]), key_of(r))
            if not {m.group(1) for _, b, _ in mine if (m := CLAIM.fullmatch(str(b)))} & sids:
                continue
            pr = "pull_request" in r
            ref = str(parse(["gh", "api", f"repos/{repo}/pulls/{r['number']}"])["head"]["ref"]) if pr else ""
            it = Item(repo, int(r["number"]), str(r["created_at"]), {str(lb["name"]) for lb in r["labels"]}, pr, ref,
                      "", str(r.get("body") or ""))
            fill(it, mine)
            out.append(it)
    except (KeyError, TypeError, ValueError) as e:
        raise Failed(f"{repo}: a closed item or comment without its fields ({e})") from e
    return out


def proving(argv: list[str]) -> tuple[str, list[int]] | None:
    at = next((i for i, a in enumerate(argv) if a.rpartition("/")[2] == "prove-pr.py"), None)
    if at is None:
        return None
    rest, words = argv[at + 1:], list[str]()
    while rest:
        a = rest.pop(0)
        if a in VALUED:
            rest = rest[1:]
        elif not a.startswith("--"):
            words.append(a)
    if len(words) < 2 or not all(ISSUE.fullmatch(w) for w in words[1:]):
        return None
    return words[0], [int(w) for w in words[1:]]


def read_host(host: str, slots: list[str]) -> Host:
    out = Host()
    try:
        panes = parse([*herdr_on(host), "pane", "list"])["result"]["panes"]
        spaces = parse([*herdr_on(host), "workspace", "list"])["result"]["workspaces"]
        labels = {str(w["workspace_id"]): str(w["label"]) for w in spaces}
        for p in panes:
            pane = str(p["pane_id"])
            out.roots.setdefault(labels.get(str(p["workspace_id"]), ""), pane)
            procs = parse([*herdr_on(host), "pane", "process-info", "--pane", pane])
            procs = procs["result"]["process_info"]["foreground_processes"]
            if all(proc["name"] in SHELLS for proc in procs):
                out.idle.add(pane)
            for proc in procs:
                argv = [str(a) for a in proc.get("argv") or []]
                if (got := proving(argv)) is not None:
                    out.proving[pane] = got
                if proc["name"] == "machinectl" and "shell" in argv:
                    out.tails[pane] = argv[argv.index("-c") + 2:] if "-c" in argv else []
                    for a in argv:
                        if a.startswith(f"{USER}@"):
                            out.runs.setdefault(a.removeprefix(f"{USER}@"), []).append(pane)
    except (KeyError, TypeError, AttributeError) as e:
        raise Failed(f"herdr {host}: output without its fields ({e!r})") from e
    for slot in slots:
        try:
            out.machines[slot] = run(["ssh", host, "machinectl", "show", slot, "-p", "State", "--value"]).strip()
        except Failed as e:
            out.machines[slot] = str(e)
    return out


def samples(url: str, name: str) -> list[tuple[tuple[str, str], dict[str, Any], float]]:
    query = urllib.parse.urlencode({"query": name})
    try:
        with urllib.request.urlopen(f"{url}/api/v1/query?{query}", timeout=20) as r:
            return [((str(m["metric"]["node"]), str(m["metric"]["slot"])), m["metric"], float(m["value"][1]))
                    for m in json.loads(r.read())["data"]["result"]]
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        raise Failed(f"prometheus {url}: {name} ({e!r})") from e


def work_entries(url: str, name: str = "worker_work_entries") -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    for key, _, value in samples(url, name):
        out[key] = max(out[key], value) if key in out else value
    return out


def wip(path: str, now: datetime) -> tuple[list[tuple[str, str, float]], float] | None:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        log(f"WIP file {path}: {e}")
        return None
    last = LAST_RUN.search(text)
    try:
        ts = float(last.group(1)) if last else math.nan
    except ValueError:
        ts = math.nan
    if not math.isfinite(ts) or abs(now.timestamp() - ts) > FRESH:
        log(f"WIP file {path}: last run {last and last.group(1)} is not within {FRESH} s of now")
        return None
    if any(v != "0" for v in SOURCE_FAILED.findall(text)):
        log(f"WIP file {path}: a source failed its read, delivery is unknown")
        return None
    out: list[tuple[str, str, float]] = []
    for labels, value in AWAITING.findall(text):
        s = dict(re.findall(r'([A-Za-z_]\w*)="((?:[^"\\]|\\.)*)"', labels))
        try:
            at = float(value)
        except ValueError:
            at = math.nan
        if s.get("host") and not math.isfinite(at):
            log(f"WIP file {path}: awaiting live since {value} on {s['host']} is no time, delivery is unknown")
            return None
        if s.get("host"):
            out.append((s["host"], f"{s.get('repo')}#{s.get('pr')}", at))
    return out, ts


def by_node(url: str, query: str) -> dict[str, float]:
    q = urllib.parse.urlencode({"query": query})
    try:
        with urllib.request.urlopen(f"{url}/api/v1/query?{q}", timeout=20) as r:
            return {str(m["metric"]["node"]): float(m["value"][1]) for m in json.loads(r.read())["data"]["result"]}
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        raise Failed(f"prometheus {url}: {query} ({e!r})") from e


def opened(windows: list[str], now: datetime) -> float | None:
    local, starts = now.astimezone(), [-math.inf]
    for window in windows:
        alts = []
        for alt in window.split("|"):
            if not (m := re.fullmatch(CALENDAR, alt)):
                continue
            days, first, last, minute = m.groups()
            hi = 23 if first == "*" else int(last or first)
            start = local.replace(hour=0 if first == "*" else int(first), minute=int(minute), second=0, microsecond=0)
            if (days == "*-*-*" or any(DAYS.index(d[:3]) <= local.weekday() <= DAYS.index(d[-3:])
                                       for d in days.split(","))) and start <= local and local.hour <= hi:
                alts.append(start.timestamp())
        if not alts:
            return None
        starts.append(min(alts))
    return max(starts)


def delivery(counted: tuple[list[tuple[str, str, float]], float] | None, up: dict[str, float] | None,
             nodes: dict[str, list[str]], windows: dict[str, list[str]], now: datetime,
             bound: float) -> tuple[str | None, list[tuple[str, str, float]]]:
    if counted is None or up is None:
        return f"{'factory.prom' if counted is None else 'up'} unknown", []
    live = sorted((at, h, pr) for h, pr, at in counted[0] if all(up.get(n, 0) > 0 for n in nodes.get(h, [h])))
    due = sorted((max(at, start), h, pr) for at, h, pr in live
                 if (start := opened(windows.get(h, []), now)) is not None)
    if due and now.timestamp() - due[0][0] > bound:
        return f"{due[0][2]} awaits live on {due[0][1]} for {(now.timestamp() - due[0][0]) / 60:.0f} min of its " \
               f"deploy hours, over {bound / 60:.0f}", [(h, pr, at) for at, h, pr in live]
    return None, [(h, pr, at) for at, h, pr in live]


def value(rx: re.Pattern[str], text: str) -> float:
    m = rx.search(text)
    try:
        v = float(m.group(1)) if m else math.nan
    except ValueError:
        v = math.nan
    return v if math.isfinite(v) else math.nan


def pace(text: str, now: float) -> float | str:
    up, read_at, used, resets = (value(rx, text) for rx in (PLAN_UP, PLAN_READ, PLAN_USED, PLAN_RESET))
    if up != 1:
        return f"claude_plan_reading_up is {up:g}, not 1"
    if math.isnan(read_at) or now - read_at > PLAN_FRESH:
        return f"the reading at {read_at:g} is not within {PLAN_FRESH} s of now"
    if math.isnan(used):
        return "no seven_day used ratio"
    if math.isnan(resets) or not now < resets <= now + WEEK:
        return f"the seven_day reset {resets:g} is not within the week after now"
    return used - (1 - (resets - now) / WEEK)


def is_night(now: datetime, night: str) -> bool:
    start, end = night.split("-")
    hm = now.astimezone().strftime("%H:%M")
    return (start <= hm or hm < end) if start > end else start <= hm < end


Step = dict[str, Any]


def load_records(path: pathlib.Path | None) -> dict[str, list[list[Any]]] | None:
    if path is None:
        return {}
    try:
        if path.stat().st_size > RECORDS_MAX:
            return None
        got = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    ok = isinstance(got, dict) and all(
        isinstance(k, str) and isinstance(v, list) and all(
            isinstance(r, list) and len(r) in (2, 3) and type(r[0]) is int and all(isinstance(x, str) for x in r[1:])
            for r in v)
        for k, v in got.items())
    if not ok:
        return None
    out: dict[str, list[list[Any]]] = {str(k): [[int(r[0]), *map(str, r[1:])] for r in v] for k, v in got.items()}
    return out


def save_records(path: pathlib.Path, records: dict[str, list[list[Any]]]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({k: v[-RECORDS_PER_PR:] for k, v in sorted(records.items())}), encoding="utf-8")
    os.replace(tmp, path)


def load_comments(path: pathlib.Path | None) -> dict[str, list[Any]]:
    if path is None:
        return {}
    try:
        if path.stat().st_size > COMMENTS_MAX:
            raise ValueError(f"over {COMMENTS_MAX} bytes")
        got = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(got, dict) or not all(
                isinstance(k, str) and isinstance(v, list) and len(v) == 2 and isinstance(v[0], list)
                and len(v[0]) == 2 and isinstance(v[0][0], str) and type(v[0][1]) is int and isinstance(v[1], list)
                and all(isinstance(c, list) and len(c) == 3 and type(c[0]) is int and isinstance(c[1], str)
                        and isinstance(c[2], str) and datetime.fromisoformat(c[2].replace("Z", "+00:00"))
                        for c in v[1]) for k, v in got.items()):
            raise ValueError("not the expected shape")
    except (OSError, ValueError, RecursionError) as e:
        log(f"{path}: {e!r}; every comment is read this pass")
        return {}
    out: dict[str, list[Any]] = got
    return out


def save_comments(path: pathlib.Path, entries: dict[str, list[Any]]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(dict(sorted(entries.items()))), encoding="utf-8")
    os.replace(tmp, path)


def windowed(s: Step, now: datetime) -> Step | None:
    if not (w := s.get("window")):
        return s
    local = now.astimezone()
    for x in w if isinstance(w, list) else [w]:
        wake, off = (int(x[k][:2]) * 60 + int(x[k][3:]) for k in ("wake", "off"))
        left = (off - wake) % 1440 - (since := (local.hour * 60 + local.minute - wake) % 1440)
        if (local - timedelta(minutes=since)).isoweekday() in x["days"] and since >= WAKE_MIN and left > OFF_MIN:
            return {**s, "kinds": []} if left * 60 < TIMEOUT else s
    return None


def marked(it: Item, c: Claim, kinds: tuple[str, ...] = ("Freed", "Stuck")) -> int:
    return sum(i > c.id and b.split("\n", 1)[0] in {f"{k}: {c.slot}" for k in kinds} for i, b in it.comments)


def skipped(got: dict[str, str]) -> bool:
    began, checked = got.get("InactiveExitTimestampMonotonic", ""), got.get("ConditionTimestampMonotonic", "")
    return [got.get("ConditionResult"), got.get("Result")] == ["no", "exec-condition"] \
        and began.isdigit() and checked.isdigit() and int(began) >= int(checked) > 0


def free(ctx: Step, slot: str, task: str, full: bool, waits: bool = False, end: bool = False) -> list[Step]:
    idle = f"container-idle-restart-{slot}.service"
    units = ((f"worker-snapshot-{slot}@{task}.service", 360), (f"worker-reset@{slot}.service", 660),
             (f"worker-reset-keep@{slot}.service", 60), (idle, 90))[0 if full else 3:]
    steps: list[Step] = [*({**ctx, "do": "unit", "unit": u, "wait": start + STOP_SEC + SSH_SEC} for u, start in units),
                         {**ctx, "do": "emptied", "unit": idle, "waits": waits, "machine": slot}]
    if end and not full:
        steps[-1] |= {"end": True, "wait": steps[0]["wait"]}
    if full:
        steps[0]["edge"] = ["slot", "exiting", "pane_exited"]
        steps[1:] = [{**st, "stuck": True} for st in steps[1:]]
    return [*steps, {**ctx, "do": "comment", "body": f"Freed: {ctx['slot']}",
                     "edge": ["slot", "closing" if full else "exiting", "free"]}]


def closing(c: Claim, until: float = math.inf, issue: Item | None = None) -> str | None:
    return next((b for i, b in reversed(c.item.comments)
                 if c.id < i < until and b.startswith("Triage:" if c.job == "triage" else "Done:")), None) or next(
        (b for i, b in reversed(issue.comments if issue is not None and c.job == "fix" else []) if c.id < i < until
         and (b.split("\n", 1)[0].rstrip() == "Done: none"
              or (m := DONE_PR.fullmatch(b.split("\n", 1)[0].rstrip())) and int(m.group(1)) == c.item.number
              and (until < math.inf or m.group(2) == c.item.sha))), None)


def close(c: Claim, until: float = math.inf, issue: Item | None = None) -> tuple[list[str], list[str], str] | None:
    body = closing(c, until, issue)
    if body is None:
        return None
    lines = [line.rstrip() for line in body.split("\n")] + [""]
    if c.job == "triage":
        m = TRIAGE.fullmatch(lines[0])
        if m is None:
            raise Failed(f"{c.item.key}: closing comment {lines[0]!r} names no triage class")
        cls = m.group(1)
        return [cls] if cls in ("duplicate", "wontfix") else [READY] if cls == "ready" else [HOLD, cls], [], cls
    if DONE_PR.fullmatch(lines[0]):
        return [], [RUNNING] if c.job == "implement" else [], "review"
    if lines[0] == "Done: none":
        return [], [RUNNING] if c.job == "implement" else [], "none"
    m = NEXT.fullmatch(lines[1])
    if lines[0] != f"Done: {c.slot}" or m is None:
        raise Failed(f"{c.item.key}: closing comment {lines[:2]} is not Done: {c.slot} with a known Next:")
    nxt = m.group(1)
    return {"hold": [HOLD], "parked": [PARKED]}.get(nxt, []), [RUNNING] if c.job == "implement" else [], nxt


def plan(slots: list[Step], hosts: dict[str, Host], items: list[Item], limited: bool,
         work: dict[tuple[str, str], float] | None, repos: list[str], now: float,
         prove: tuple[str, ...] = (), locked: dict[tuple[str, str], float] | None = None,
         counted: float = -math.inf, merging: bool = False, ended: list[Item] | None = None,
         entry_names: dict[tuple[str, str], set[str]] | None = None,
         dispatched: dict[str, list[list[Any]]] | None = None,
         configured: set[str] | None = None, *, drops: dict[str, dict[str, str]],
         merge_hold: str = "", pace_held: bool = False) -> list[list[Step]]:
    issues = {it.key: it for it in items if not it.pr}
    paused = {it.repo for it in items if not it.pr and PAUSE in it.labels}
    linked: dict[str, Item] = {}
    prs: dict[str, list[Item]] = {}
    for pr in (it for it in items if it.pr):
        name = pr.repo.split("/")[1]
        ref = re.fullmatch(rf"pool/{re.escape(name)}-([0-9]+)", pr.ref)
        for n in ([ref.group(1)] if ref else []) + LINK.findall(pr.body):
            if f"{pr.repo}#{int(n)}" in issues:
                linked[pr.key] = issues[f"{pr.repo}#{int(n)}"]
                prs.setdefault(linked[pr.key].key, []).append(pr)
                break
    claims = [Claim(i, m.group(1), m.group(2), it, m.group(3) or "") for it in items for i, body in it.comments
              if (m := CLAIM.fullmatch(body))]
    named = {f"{s['host']}-{s['slot']}": s for s in slots}
    busy = {f"{s['host']}-{s['slot']}" for s in slots
            if s["host"] not in hosts or hosts[s["host"]].runs.get(s["slot"])
            or (locked or {}).get((s["host"], s["slot"]))}

    def drop(kind: str, what: str, text: str) -> None:
        drops.setdefault(kind, {}).setdefault(what, text)

    def expired(c: Claim) -> bool:
        return (c.job in LIMITED or c.slot not in busy) and c.slot in named and named[c.slot]["host"] in hosts \
            and now - c.item.times.get(c.id, math.inf) > TIMEOUT

    def emptied(c: Claim) -> bool:
        s, last = named[c.slot], max((x for x in claims if x.slot == c.slot), key=lambda x: x.id)
        return last is not c or marked(c.item, c, ("Freed",)) > 0 or (work or {}).get((s["host"], s["slot"])) == 0

    def group(it: Item) -> list[Item]:
        return [it, linked[it.key]] if it.key in linked else [it, *prs.get(it.key, [])]

    def latest(it: Item) -> Claim | None:
        return max((c for c in claims if c.item is it), key=lambda c: c.id, default=None)

    def names(c: Claim, pr: Item) -> bool:
        body = closing(c) if c.item.repo == pr.repo else None
        return bool(body and (m := DONE_PR.fullmatch(body.split("\n", 1)[0].rstrip())) and int(m.group(1)) == pr.number)

    def own(it: Item, before: float = math.inf) -> set[str]:
        return {c.slot for c in claims if c.job in LIMITED and c.id < before
                and (any(c.item is x for x in group(it)) or names(c, it))}

    def implemented(pr: Item) -> Claim | None:
        mine = [c for c in claims if c.item is linked.get(pr.key)]
        for k, c in enumerate(mine):
            body = closing(c, mine[k + 1].id if k + 1 < len(mine) else math.inf) if c.job == "implement" else None
            if body and (m := DONE_PR.fullmatch(body.split("\n", 1)[0].rstrip())) and int(m.group(1)) == pr.number \
                    and body.rstrip().endswith(f"\n\n-- {c.slot}"):
                return c
        return None

    def graded(c: Claim) -> list[tuple[int, str, bool, bool, str, int]]:
        if c.job != "review" or c.slot in own(c.item, c.id):
            return []
        end = next((i for i, b in c.item.comments if i > c.id and (b.startswith("Done:") or CLAIM.fullmatch(b))),
                   math.inf)
        return [(int(g), head, bool(EVIDENCE.search(b)), b.rstrip().endswith(f"\n\n-- {c.slot}"), c.slot, i)
                for i, b in c.item.comments if c.id < i < end for g, head in GRADE.findall(b)]

    def grades(pr: Item, before: float = math.inf) -> list[tuple[int, str, bool, bool, str, int]]:
        return [g for c in claims if c.item is pr and c.id < before for g in graded(c)]

    def credited(it: Item) -> str:
        if not it.base or any(it.sha.startswith(g[1]) for g in grades(it)) \
                or survivor(it.comments, it.sha)[0] != it.base:
            return it.sha
        return it.base

    def fruitless(it: Item) -> list[tuple[Claim, str | None]]:
        held = max((i for i, b in it.comments if b.startswith("Held: ")), default=0)
        mine = [c for c in claims if c.item is it and c.id > held]
        out = []
        for k, c in enumerate(mine):
            last = k + 1 == len(mine)
            said = closing(c, math.inf if last else mine[k + 1].id, linked.get(it.key))
            try:
                got = close(c, math.inf if last else mine[k + 1].id, linked.get(it.key))
            except Failed as e:
                drop("swallowed_failed", f"{it.key}@{c.id}", str(e))
                got = None
            if got is None:
                if not (last and (c.slot in busy or c.slot not in named) and not expired(c)):
                    out.append((c, said))
            elif c.job == "implement" and (got[2] == "none" or (got[2] == "review" and it.key not in prs)):
                out.append((c, said))
            elif c.job == "review" and not graded(c):
                out.append((c, said))
            elif c.job == "fix" and (before := grades(it, c.id)) and it.sha.startswith(before[-1][1]):
                out.append((c, said))
        return out

    def running(it: Item) -> bool:
        c = latest(it)
        try:
            return bool(c and c.slot in busy and (c is max((x for x in claims if x.slot == c.slot), key=lambda x: x.id)
                                                  or close(c, issue=linked.get(it.key)) is None))
        except Failed:
            return True

    def light(it: Item) -> bool:
        return it.repo == SKILLS or it.repo == DEPLOY and bool(it.files) and all(
            NO_EVAL.fullmatch(f) for f in it.files or [])

    def unmerged(it: Item) -> str:
        return next((w for w, bad in [("files unread", it.files is None),
                                      ("a protected file", any(PROTECTED.fullmatch(f) for f in it.files or [])),
                                      (f"the {MANUAL} label", any(MANUAL in x.labels for x in group(it))),
                                      ("not dispatched by the picker", implemented(it) is None)] if bad), "")

    def job(it: Item) -> str | None:
        if any(x.labels & STOP for x in group(it)) or any(running(x) for x in group(it)):
            return None
        if not it.pr:
            if it.key in prs:
                return None
            if RUNNING in it.labels and ((c := latest(it)) is None or c.slot in named and emptied(c)):
                return "ready"
            if not any(lb.startswith(POOL) for lb in it.labels):
                return "triage"
            if not {lb for lb in it.labels if lb.startswith(POOL)} & POOLS:
                drop("unknown_pool_label", it.key, " ".join(sorted(it.labels)))
            return "implement" if READY in it.labels else None
        if it.key not in linked:
            return None
        graded = grades(it)
        sha = credited(it)
        on_head = [(g, ev, head == sha, signed, slot, i) for g, head, ev, signed, slot, i in graded
                   if sha.startswith(head)]
        if not on_head:
            base = [g for g in graded if it.base and it.base.startswith(g[1])]
            if base and base[-1][0] >= 9 and it.repo in PROVEN:
                if it.main not in proved_on(it) and not (it.proof and it.proof[0] == "success" and PROOF.fullmatch(
                        it.proof[1]) and not it.proof[1].startswith("UNKNOWN")):
                    return "prove"
                if it.proof is None:
                    log(f"{it.key}: an ungraded merge of main into a graded head, its proof on main {it.main[:12]} "
                        "has posted no status yet")
                    return None
            return "review"
        if on_head[-1][0] >= 9:
            if it.repo not in PROVEN or not re.fullmatch("[0-9a-f]{40}", it.sha):
                return None
            if not merging:
                return None if proved_on(it) else "prove"
            if not it.main:
                return None
            if it.mergeable is not True:
                log(f"{it.key}: " + ("GitHub reports a conflict, refused and handed to a fix" if it.mergeable is False
                                     else "GitHub has not computed its mergeability, unknown this tick"))
                return None if it.mergeable is None else "fix"
            state, desc = it.proof or ("", "")
            m = PROOF.fullmatch(desc)
            passed = bool(m) and state == "success" and not desc.startswith("UNKNOWN")
            fresh, files, made = bool(m and it.main.startswith(m.group(1))), it.files or [], implemented(it)
            by = max((c for c in claims if c.item is it and c.id < on_head[-1][5]), key=lambda c: c.id, default=None)
            kept = (dispatched or {}).get(it.key, [])
            recorded = by is not None and by.slot in (configured or set()) and [by.id, by.slot] in [r[:2] for r in kept]
            moved = recorded and by is not None and [by.id, by.slot, sha] not in kept
            why = [w for w, bad in [("an open review claim", reviewing(it.comments)),
                                    ("no Evidence: line", not on_head[-1][1]), ("a short head", not on_head[-1][2]),
                                    ("not signed by its review slot", not on_head[-1][3]),
                                    ("a later or quoted grade under 9 on its head",
                                     any(failing(it.comments, s, on_head[-1][5]) for s in {it.sha, sha})),
                                    ("a grade under 9 on its head in a PR review",
                                     any(failing(it.reviewed, s, 0) for s in {it.sha, sha})),
                                    ("no implement claim on its linked issue closed by its Done: PR, left to the "
                                     "coordinator", made is None),
                                    ("review claim not dispatched by the picker", not recorded),
                                    ("review claim recorded on no head or another head, a new review is due", moved),
                                    ("more than one Grade: inside its review claim",
                                     by is not None and sum(by.id < g[5] and not any(
                                         by.id < c.id < g[5] for c in claims if c.item is it) for g in graded) > 1),
                                    ("graded by a slot that implemented or fixed it",
                                     on_head[-1][4] in own(it) | ({made.slot} if made else set())),
                                    ("no success proof", not passed), ("not mergeable", not it.current),
                                    ("its proof evaluated not every host's toplevel drvPath",
                                     passed and not (m and m.group(3) is not None and m.group(3) == m.group(4))),
                                    ("files unread", it.files is None),
                                    ("no live check", it.repo == DEPLOY and not all(PROSE.fullmatch(f) for f in files)
                                     and not (m and m.group(5) == "ok" and m.group(6) == live_digest(it.body))),
                                    (f"the {MANUAL} label, left to the coordinator",
                                     any(MANUAL in x.labels for x in group(it))),
                                    (f"its repo paused by {PAUSE}, left to the coordinator", it.repo in paused),
                                    ("a protected file", any(PROTECTED.fullmatch(f) for f in files)),
                                    (f"{merge_hold}, not prose-only",
                                     bool(merge_hold) and not all(PROSE.fullmatch(f) for f in files)),
                                    ("the WIP count is not newer than main's head commit, not prose-only",
                                     counted <= it.main_at and not all(PROSE.fullmatch(f) for f in files))] if bad]
            if not why:
                return "merge"
            log(f"{it.key}: graded {on_head[-1][0]}/10 on its head, not merged on main {it.main[:12]}: "
                + ", ".join(why))
            if moved:
                return "review"
            relive = bool(m and passed and it.repo == DEPLOY and m.group(6)
                          and m.group(6) != live_digest(it.body) and tries(it, "Prove")[it.main] < 2)
            proved = (passed or bool(m) and not passed and not ((desc.startswith("UNKNOWN") or state == "failure"
                                                         and " failed=" in desc) and tries(it, "Prove")[it.main] < 2)
                      or fresh or it.main in proved_on(it))
            return "prove" if relive else None if proved else "prove"
        return "park" if len(graded) >= ROUNDS else "fix"

    def release(it: Item, c: Claim, ctx: Step, reaped: bool = False,
                task: tuple[str, str] | None = None) -> list[Step]:
        s = named.get(c.slot)
        h, entries = (hosts.get(s["host"]), (work or {}).get((s["host"], s["slot"]))) if s else (None, None)
        if not (s and h and max((x for x in claims if x.slot == c.slot), key=lambda x: x.id) is c
                and (reaped or c.slot not in busy or not h.runs.get(s["slot"]) and entries == 0)
                and h.machines.get(s["slot"]) == "running"
                and entries is not None and not marked(it, c, ("Freed",)) and marked(it, c, ("Stuck",)) < 2):
            return []
        left = sorted((entry_names or {}).get((s["host"], s["slot"]), set()))
        one = TASK.fullmatch(left[0]) if len(left) == 1 and entries else None
        given = TASK.fullmatch(c.task)
        name, n = task or (one.groups() if one else given.groups() if given else (
            it.repo.split("/")[1], str(linked.get(it.key, it).number)))
        if all(NAME.fullmatch(x) for x in (s["host"], s["slot"], name)) and ISSUE.fullmatch(n):
            since = max([it.times.get(i, -math.inf) for i, _ in it.comments if i > c.id]
                        + [it.times.get(c.id, -math.inf)])
            return free({**ctx, "job": "free", "host": s["host"]}, s["slot"], f"{name}-{n}", entries > 0,
                        now - since <= TIMEOUT, marked(it, c, ("Lingering",)) > 0)
        log(f"{c.slot}: {it.key}'s host, slot or task {name}-{n} is no plain name, not freed")
        return []

    groups: list[list[Step]] = []
    bad: set[str] = set()
    for it in items:
        c = latest(it)
        try:
            got = close(c, issue=linked.get(it.key)) if c else None
        except Failed as e:
            bad.add(it.key)
            if c is None:
                continue
            drop("closing_grammar", f"{it.key}@{c.id}", str(e))
            ctx = {"slot": c.slot, "job": "unparsed", "item": it.key}
            unparsed = {**ctx, "do": "comment", "body": f"Unparsed: {c.slot}"}
            steps: list[Step] = [] if marked(it, c, ("Unparsed",)) else [unparsed]
            if steps:
                log(f"{e}; held, not reaped")
            steps += [{**ctx, "do": "label", "label": HOLD}] if HOLD not in it.labels else []
            steps += [{**ctx, "do": "unlabel", "label": RUNNING}] if RUNNING in it.labels else []
            it.labels = (it.labels | {HOLD}) - {RUNNING}
            steps += release(it, c, ctx)
            if steps:
                groups.append(steps)
            continue
        dead = fruitless(it)
        if len(dead) >= BOUND and not it.labels & STOP:
            log(f"{it.key}: {len(dead)} claims ended with no result, held")
            it.labels.add(HOLD)
            ctx = {"slot": "", "job": "hold", "item": it.key}
            groups.append([{**ctx, "do": "label", "label": HOLD},
                           {**ctx, "do": "comment", "body": f"Held: {len(dead)} claims ended with no result\n"
                                                            f"Slots: {', '.join(d.slot for d, _ in dead)}" + "".join(
                               f"\n- {d.slot} {d.job}: " + (" / ".join(
                                   [" ".join(x.split()) for x in said.split("\n") if x.strip()][:2]
                               )[:QUOTE].replace("Grade:", "Grade ") if said else "no closing comment")
                               for d, said in dead)}])
        timeout = bool(c and got is None and expired(c))
        if timeout:
            got = [] if it.labels & STOP or RUNNING not in it.labels else [READY], [RUNNING], "timeout"
        if c is None or got is None:
            continue
        adds, removes = [lb for lb in got[0] if lb not in it.labels], [lb for lb in got[1] if lb in it.labels]
        labels = (it.labels | set(adds)) - set(removes)
        it.labels = it.labels if timeout else labels
        ctx = {"slot": c.slot, "job": "timeout" if timeout else "close", "item": it.key}
        swap: list[Step] = [{**ctx, "do": "label", "label": lb} for lb in adds]
        swap += [{**ctx, "do": "unlabel", "label": lb} for lb in removes]
        if timeout and adds:
            swap[-1]["edge"] = ["work-item", "running", "timeout"]
        elif not timeout and swap and c.job in ("implement", "triage"):
            guard = {"ready": "triage_ready", "review": "done_pr" if it.key in prs else "", "hold": "next_hold",
                     "parked": "next_hold"}.get(got[2], "")
            swap[-1]["edge"] = ["work-item", "running" if c.job == "implement" else "untriaged", "close", guard]
        steps = [] if timeout else swap
        if timeout and not marked(it, c, ("Timeout",)):
            log(f"{c.slot}: {it.key}'s {c.job} claim is over {TIMEOUT // 60} min old with no Done:, timed out")
            steps.append({**ctx, "do": "comment", "body": f"Timeout: {c.slot}"})
        s, last = named.get(c.slot), max((x for x in claims if x.slot == c.slot), key=lambda x: x.id)
        h = hosts.get(s["host"]) if s else None
        reaped, task = False, None
        if s and h and c.slot in busy and last is c:
            on = h.runs.get(s["slot"], [])
            if len(on) != 1:
                log(f"{c.slot}: {it.key} is closed, but {len(on)} panes run it, not reaped")
            elif (tail := h.tails.get(on[0], [])[:2]) != [it.repo, str(linked.get(it.key, it).number)] and not (
                    len(tail) == 2 and NAME.fullmatch(tail[0].partition("/")[2]) and ISSUE.fullmatch(tail[1])):
                log(f"{c.slot}: {it.key} is closed, but its pane runs {tail}, no item, not reaped")
            elif tail != [it.repo, str(linked.get(it.key, it).number)] and not marked(it, c, ("Unmatched",)) and (
                    tail[0] not in {x.repo for x in items}
                    or any(x.repo == tail[0] and str(x.number) == tail[1] for x in items)):
                log(f"{c.slot}: {it.key} is closed, but its pane runs {tail[0]}#{tail[1]}, counted, reaped next tick")
                steps.append({**ctx, "do": "comment", "body": f"Unmatched: {c.slot}\nPane: {tail[0]}#{tail[1]}"})
            else:
                steps.append({**ctx, "do": "reap", "host": s["host"], "pane": on[0], "wait": EXIT_SEC,
                              "done": not timeout, "edge": ["slot", "working", "timeout" if timeout else "close"]})
                reaped = True
                task = (tail[0].partition("/")[2], tail[1])
        freed = release(it, c, ctx, reaped, task)
        steps += freed
        if timeout and (freed or emptied(c)):
            steps += swap
            it.labels = labels
        if steps:
            groups.append(steps)
            if timeout:
                bad.add(it.key)
    pool = sorted(((k, it) for it in items if it.key not in bad and (k := job(it))),
                  key=lambda c: (not any(HOTFIX in x.labels for x in group(c[1])), not c[1].pr,
                                 repos.index(c[1].repo), c[1].created, c[1].number))
    for _, it in (c for c in pool if c[0] == "ready"):
        log(f"{it.key} is {RUNNING} with no open linked PR and no busy slot, back to {READY}")
        groups.append([{"do": "label", "job": "ready", "item": it.key, "label": READY},
                       {"do": "unlabel", "job": "ready", "item": it.key, "label": RUNNING,
                        "edge": ["work-item", "running", "ready"]}])
    for _, it in (c for c in pool if c[0] == "park"):
        log(f"{it.key}: {ROUNDS} grades, the last under 9 on its head, parked")
        groups.append([{"do": "label", "job": "park", "item": it.key, "label": PARKED,
                        "edge": ["work-item", "fix", "park"]}])
    merged = set[str]()
    for _, it in (c for c in pool if c[0] == "merge"):
        if it.repo in merged:
            continue
        merged.add(it.repo)
        ctx = {"slot": "", "job": "merge", "item": it.key}
        sha = credited(it)
        base = sha if sha != it.sha else ""
        grade, *_, counted_at = [g for g in grades(it) if sha.startswith(g[1])][-1]
        evidence = next((m.group(1) for i, b in it.comments
                         if i == counted_at and (m := re.search(r"^Evidence: (.*)$", b, re.MULTILINE))), "")
        desc = (it.proof or ("", ""))[1]
        made = PROOF.fullmatch(desc)
        body = (f"Picker merge (#2101): head {it.sha}, graded {grade}/10 with Evidence: by an independent review on "
                f"this head, prove/pr-plus-main success ({desc}) made on main "
                + (f"{made.group(2)}, carried to main {made.group(1)}" if made and made.group(2) else
                   f"{made and made.group(1)}") + f", merged into main {it.main}; evidence {evidence.strip()[:QUOTE]}"
                + (f", grade survives from {base} (unsigned Grade survives: after its proof): "
                   + " / ".join(survivor(it.comments, it.sha)[1].strip().split("\n")[1:])[:QUOTE] if base else ""))
        groups.append([{**ctx, "do": "merge", "sha": it.sha, "main": it.main, "labels": sorted(it.labels),
                        "issue": linked[it.key].number, "issue_labels": sorted(linked[it.key].labels),
                        "proof": list(it.proof or ("", "")), "graded": counted_at, "base": base,
                        "live": live_digest(it.body),
                        "edge": ["work-item", "mergeable", "merge", *(["deploy_repo"] if it.repo == DEPLOY else [])],
                        **({"also": [["delivery", "[*]", "merge"]]} if it.repo == DEPLOY else {})},
                       {**ctx, "do": "comment", "body": body}])
    groups += [[{"slot": "", "job": "unlinked", "item": it.key, "do": "comment",
                 "body": f"Unlinked: no open issue\nAdd Refs #N to the PR body, or name the branch "
                         f"pool/{it.repo.split('/')[1]}-N, so the picker gives it a job",
                 "edge": ["work-item", "unlinked", "unlinked"]}]
               for it in items if it.pr and it.key not in linked and not it.labels & STOP
               and not any(b.startswith("Unlinked:") for _, b in it.comments)]
    emptying = {st["slot"] for g in groups for st in g if st["do"] == "emptied"}
    reaping = {st["slot"] for g in groups for st in g if st["do"] == "reap"}
    for s in slots:
        sid, h, entries = f"{s['host']}-{s['slot']}", hosts.get(s["host"]), (work or {}).get((s["host"], s["slot"]))
        if h is None or sid in emptying or not entries:
            continue
        if h.machines.get(s["slot"]) != "running":
            log(f"{sid}: {entries:g} entries in its work dir, its machine reads {h.machines.get(s['slot'])!r}, "
                "not freed")
            continue
        if (locked or {}).get((s["host"], s["slot"])):
            continue
        held = max((c for c in claims if c.slot == sid), key=lambda c: c.id, default=None)
        prior = max([*([held] if held else []), *(Claim(i, m.group(1), m.group(2), it, m.group(3) or "")
                                                   for it in ended or [] for i, b in it.comments
                                                   if (m := CLAIM.fullmatch(b)) and m.group(1) == sid)],
                    key=lambda c: c.id, default=None)
        on = h.runs.get(s["slot"], [])
        if prior is None:
            log(f"{sid}: {entries:g} entries in its work dir, {len(on)} panes in its session, no open claim and no "
                f"closed one to free it by")
            continue
        freed_at = max((i for i, b in prior.item.comments if i > prior.id and b.split("\n", 1)[0] == f"Freed: {sid}"),
                       default=0)
        if prior is held and not freed_at:
            continue
        if on and prior is held:
            log(f"{sid}: {entries:g} entries in its work dir, {len(on)} panes in its session after its freed claim on "
                f"the open {prior.item.key}, left to its Unmatched: count")
            continue
        if on:
            tail = h.tails.get(on[0], [])[:2]
            entry = f"{tail[0].partition('/')[2]}-{tail[1]}" if len(tail) == 2 else ""
            named_left = sorted((entry_names or {}).get((s["host"], s["slot"]), set()))
            stuck = sum(i > prior.id and b.split("\n", 1)[0] == f"Stuck: {sid}" for i, b in prior.item.comments)
            ref = re.fullmatch(rf"pool/{re.escape(prior.item.repo.split('/')[1])}-([0-9]+)", prior.item.ref)
            named_by = {str(prior.item.number), *([ref.group(1)] if ref else []),
                        *(LINK.findall(prior.item.body) if prior.item.pr else [])}
            if len(on) != 1 or freed_at or stuck >= 2 or not tail or tail[0] != prior.item.repo \
                    or tail[1] not in named_by or named_left != [entry] or sid in reaping \
                    or not (TASK.fullmatch(entry) and NAME.fullmatch(s["slot"])):
                log(f"{sid}: {entries:g} entries in its work dir, {len(on)} panes still in its session running {tail}, "
                    f"named entries {named_left}, after its last claim on the closed {prior.item.key}, not reaped")
                continue
            log(f"{sid}: its last claim on {prior.item.key} closed with its pane {on[0]} still in the session of "
                f"{tail[0]}#{tail[1]}: reaped, task {entry} freed")
            groups.append([{"slot": sid, "job": "free", "item": prior.item.key, "do": "reap", "host": s["host"],
                            "pane": on[0], "wait": EXIT_SEC,
                            "done": closing(prior, issue=linked.get(prior.item.key)) is not None,
                            "edge": ["slot", "working", "close"]},
                           *free({"slot": sid, "job": "free", "item": prior.item.key, "host": s["host"]}, s["slot"],
                                 entry, True)])
            continue
        since = max(prior.id, freed_at)
        seen = max(((i, m) for i, b in prior.item.comments
                    if i > since and (m := PANE.fullmatch(b)) and m.group(1) == sid), key=lambda x: x[0], default=None)
        left = sorted((entry_names or {}).get((s["host"], s["slot"]), set()))
        dirs = TASK.fullmatch(left[0]) if not seen and entries == 1 and len(left) == 1 else None
        given = TASK.fullmatch(prior.task) if not freed_at else None
        name = seen[1].group(2) if seen else dirs.group(1) if dirs else given.group(1) if given else \
            prior.item.repo.split("/")[1]
        ref = re.fullmatch(rf"pool/{re.escape(name)}-([0-9]+)", prior.item.ref)
        n = seen[1].group(3) if seen else dirs.group(2) if dirs else given.group(2) if given else "" if freed_at \
            else ref.group(1) if ref else (
                next(iter(LINK.findall(prior.item.body)), "") if prior.item.pr else str(prior.item.number))
        if sum(i > since and b.split("\n", 1)[0] == f"Stuck: {sid}" for i, b in prior.item.comments) >= 2 \
                or not (all(NAME.fullmatch(x) for x in (s["host"], s["slot"], name)) and ISSUE.fullmatch(n)):
            after = " after its Freed:, no Unmatched: pane and no one named work entry" if freed_at and not seen else ""
            log(f"{sid}: {entries:g} entries in its work dir, its last claim on {prior.item.key} names no plain "
                f"task{after} or is stuck twice, not freed")
            continue
        log(f"{sid}: {entries:g} entries in its work dir, its last claim on {prior.item.key}"
            f"{' freed' if freed_at else ''}: task {name}-{n} freed (#2298)")
        groups.append(free({"slot": sid, "job": "free", "item": prior.item.key, "host": s["host"]}, s["slot"],
                           f"{name}-{n}", True))
    taken, freeing = set[str](), {st["slot"] for g in groups for st in g if st["do"] == "emptied"} | {
        c.slot for c in claims if marked(c.item, c, ("Stuck",)) and not marked(c.item, c, ("Freed",))
        and c is max((x for x in claims if x.slot == c.slot), key=lambda x: x.id)}
    for s in sorted(slots, key=lambda s: (len(s["kinds"]), s["slot"])):
        sid, h = f"{s['host']}-{s['slot']}", hosts.get(s["host"])
        if h is None or sid in busy or sid in freeing or work is None:
            continue
        if (state := h.machines.get(s["slot"])) != "running":
            log(f"{sid}: machine {s['slot']} is not running ({state}), skipped")
            continue
        entries = work.get((s["host"], s["slot"]))
        if entries is None:
            log(f"{sid}: no worker_work_entries series for node {s['host']}, slot {s['slot']}: unknown, skipped")
            continue
        if entries != 0:
            log(f"{sid}: {entries:g} entries in its work dir, no job until worker-reset empties it")
            continue
        kinds = set(s["kinds"]) - (LIMITED if limited else set())
        pick = next(((k, it) for k, it in pool if (k in kinds or k == "review" and LIGHT in kinds and light(it))
                     and it.key not in taken and not (k == "review" and sid in own(it))
                     and not (pace_held and k == "implement" and not any(HOTFIX in x.labels for x in group(it)))), None)
        if pick is None:
            continue
        pane = h.roots.get(s["slot"])
        if pane is not None and pane not in h.idle:
            log(f"{sid}: workspace {s['slot']}'s pane {pane} runs no idle shell, skipped")
            continue
        kind, it = pick
        taken.add(it.key)
        ctx = {"slot": sid, "job": kind, "item": it.key}
        n = linked[it.key].number if it.pr else it.number
        body = f"Slot: {sid}\nJob: {kind}" + ("" if kind == "triage" else f"\nTask: {it.repo.split('/')[1]}-{n}")
        agent = "pi" if s["slot"].startswith("pi") else "claude"
        command = (TRIAGE_LAUNCH if kind == "triage" else LAUNCH).format(
            agent=agent, user=USER, slot=s["slot"], cmd=CMD[agent], repo=it.repo,
            flag="--review " if kind == "review" else "", n=n, m=it.number)
        swapped: list[Step] = [{**ctx, "do": "label", "label": RUNNING},
                               {**ctx, "do": "unlabel", "label": READY, "edge": ["work-item", "ready", "implement"]}]
        groups.append([{**ctx, "do": "comment", "body": body, **({"sha": it.sha} if kind == "review" else {})},
                       {**ctx, "do": "launch", "host": s["host"], "pane": pane, "command": command,
                        "edge": ["slot", "free", kind]},
                       *(swapped if kind == "implement" else [])])
    open_prs = {it.key: it for it in items if it.pr}

    def carried(it: Item) -> str | None:
        state, desc = it.proof or ("", "")
        m = PROOF.fullmatch(desc)
        return m.group(1) if m and state == "success" and not desc.startswith("UNKNOWN") and merging \
            and it.repo == DEPLOY and not it.main.startswith(m.group(1)) and not tries(it, "Prove-retry")[it.main] \
            else None

    def hot(it: Item) -> bool:
        return any(HOTFIX in x.labels for x in group(it))

    def passed_at(it: Item) -> float:
        return min((g[5] for g in grades(it) if g[0] >= 9 and credited(it).startswith(g[1])), default=math.inf)

    for host in prove:
        h, due = hosts.get(host), [it for k, it in pool if k == "prove" and it.key not in taken
                                   and it.repo not in merged]
        prove_ctx = {"slot": f"{host}-prove", "job": "prove"}
        if h is not None and (inflight := h.proving.get(h.roots.get("prove", ""))) and (
                slug := f"{AUTHOR}/{inflight[0]}") in repos and (
                gone := [n for n in inflight[1] if f"{slug}#{n}" not in open_prs]):
            ctx = {**prove_ctx, "item": f"{slug}#{gone[0]}"}
            kept = [(member, main) for n in inflight[1] if (member := open_prs.get(f"{slug}#{n}"))
                    and (main := started_on(member)) is not None and main in proved_on(member)]
            groups.append([{**ctx, "do": "interrupt", "host": host, "pane": h.roots.get("prove"), "prs": gone},
                           *({**ctx, "item": it.key, "do": "comment",
                              "body": f"Prove-retry: {host} (head {it.sha})\nMain: {main}"} for it, main in kept)])
            continue
        if h is None or not due:
            continue
        top = [it for it in due if hot(it) == hot(due[0])]
        same = sorted((it for it in top if it.repo == due[0].repo), key=passed_at)
        carry_first = [it for it in top if carried(it) and not unmerged(it)][:1]
        batch = carry_first or [it for it in same if not unmerged(it)] or same[:1]
        proof, pane = batch[0], h.roots.get("prove")
        if pane is not None and pane not in h.idle:
            log(f"{host}: prove pane {pane} runs no idle shell, {proof.key} waits")
            continue
        for it in (x for x in same if not carry_first and x not in batch):
            log(f"{it.key}: left out of the proof on {host}, the picker may not merge it: {unmerged(it)}")
        taken.add(proof.key)
        ctx = {**prove_ctx, "item": proof.key}
        carry = f"--carry {old} --head {proof.sha} " if (old := carried(proof)) else ""
        command = PROVE.format(repo=proof.repo.split("/")[1], n=proof.number, carry=carry, host=host, sha=proof.sha,
                               main=proof.main)
        groups.append([{**ctx, "do": "launch", "host": host, "pane": pane, "command": command, "prs": [proof.number]},
                       {**ctx, "do": "comment", "edge": ["work-item", "mergeable", "prove"],
                        "body": f"Prove: {host} (head {proof.sha})\nMain: {proof.main}"}])
    return groups


def pr_state(repo: str, n: int) -> str:
    got = parse(["gh", "api", f"repos/{repo}/pulls/{n}"])
    if not isinstance(got, dict) or not isinstance(got.get("state"), str):
        raise Failed(f"gh api repos/{repo}/pulls/{n}: no state")
    return str(got["state"])


def session(machine: list[str], pane: str) -> bool:
    got = parse([*machine, "pane", "process-info", "--pane", pane])
    try:
        return any(p["name"] == "machinectl" for p in got["result"]["process_info"]["foreground_processes"])
    except (KeyError, TypeError) as e:
        raise Failed(f"herdr process-info {pane}: output without its fields ({e!r})") from e


def shown(ssh: list[str], unit: str) -> dict[str, str]:
    return dict(f.partition("=")[::2] for f in run([*ssh, "systemctl", "show", "-p", SHOWN, unit]).split())


def apply(step: dict[str, Any], records: pathlib.Path | None = None) -> None:
    repo, _, number = step["item"].rpartition("#")
    issue = f"repos/{repo}/issues/{number}"
    machine = herdr_on(step.get("host", ""))
    if step["do"] == "reap":
        try:
            run([*machine, "pane", "run", step["pane"], "/exit"])
            end, answered = time.monotonic() + step["wait"], False
            while session(machine, step["pane"]):
                if time.monotonic() > end:
                    raise Waits(f"pane {step['pane']} still runs its session {step['wait']} s after /exit, "
                                "freed later")
                if not answered and BACKGROUND in run([*machine, "pane", "read", step["pane"], "--source",
                                                       "recent-unwrapped", "--lines", "40"]):
                    keys = ["enter"] if step.get("done") else ["down", "enter"]
                    run([*machine, "pane", "send-keys", step["pane"], *keys])
                    log(f"pane {step['pane']}: {BACKGROUND}, answered "
                        + ("1 (exit and stop tasks)" if step.get("done") else "2 (move to background and exit)"))
                    answered = True
                time.sleep(1)
        except Failed as e:
            if '"pane_not_found"' not in str(e):
                raise
            log(f"pane {step['pane']} is gone, counted as exited")
    elif step["do"] in ("unit", "emptied"):
        ssh = ["ssh", f"deploy@{step['host']}"]
        lingers, unit = False, step["unit"]
        try:
            if step["do"] == "unit":
                run([*ssh, "sudo", "-n", "systemctl", "start", step["unit"]], step["wait"])
            else:
                got = shown(ssh, step["unit"])
                if skipped(got) and step.get("end"):
                    unit = f"user.slice@{step['machine']}"
                    run([*ssh, "sudo", "-n", "systemctl", f"--machine={step['machine']}", "stop", "user.slice"],
                        STOP_SEC + SSH_SEC)
                    unit = step["unit"]
                    log(f"{step['unit']}: ~/work is empty and the session left in the guest outlived a pass, "
                        f"stopped user.slice in {step['machine']} (#2595)")
                    run([*ssh, "sudo", "-n", "systemctl", "start", step["unit"]], step["wait"])
                    got = shown(ssh, step["unit"])
                elif step.get("waits") and skipped(got):
                    lingers = True
                    raise Waits(f"{step['unit']}: ~/work is empty, but a session or unit still runs in the guest, "
                                "freed on a later tick")
                if [got.get("ConditionResult"), got.get("Result")] != ["yes", "success"]:
                    raise Failed(f"{step['unit']}: {got}, so the work dir stayed full or the home was not emptied")
        except Waits:
            if lingers:
                run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", f"body=Lingering: {step['slot']}"])
            raise
        except Failed as e:
            stuck = f"body=Stuck: {step['slot']}\nUnit: {unit}"
            run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", stuck])
            raise Stuck(str(e)) from e
    elif step["do"] == "interrupt":
        if not (shut := [n for n in step["prs"] if pr_state(repo, n) != "open"]):
            raise Waits(f"{step['host']}: the proof in {step['pane']} is of open PRs {step['prs']}, not interrupted")
        log(f"{step['host']}: {repo} {shut} not open, ctrl+c to the proof in {step['pane']}")
        run([*machine, "pane", "send-keys", step["pane"], "ctrl+c"])
    elif step["do"] == "launch":
        if step.get("job") == "prove" and (shut := [n for n in step["prs"] if pr_state(repo, n) != "open"]):
            raise Failed(f"{step['item']}: {repo} {shut} not open since the tick's read, no proof started")
        pane = step["pane"]
        if pane is None:
            created = parse([*machine, "workspace", "create", "--label", step["slot"].rpartition("-")[2],
                             "--cwd", f"/home/{USER}", "--no-focus"])
            try:
                pane = str(created["result"]["root_pane"]["pane_id"])
            except (KeyError, TypeError) as e:
                raise Failed(f"herdr workspace create: no result.root_pane.pane_id ({e!r})") from e
        run([*machine, "pane", "run", pane, step["command"]])
    elif step["do"] == "merge":
        pr = parse(["gh", "api", f"repos/{repo}/pulls/{number}"])
        linked = parse(["gh", "api", f"repos/{repo}/issues/{step['issue']}"])
        try:
            proofs = [[str(s["state"]), str(s.get("description") or "")] for s in gh_list(
                f"repos/{repo}/commits/{step['sha']}/statuses?per_page=100") if s.get("context") == "prove/pr-plus-main"
                and author({"user": s.get("creator")}) == AUTHOR]
            said = [(int(c["id"]), str(c.get("body") or "")) for c in gh_list(f"{issue}/comments?per_page=100")
                    if author(c) == AUTHOR]
            base, rv = step.get("base", ""), reviews(repo, int(number))
            seen = [pr["head"]["sha"], pr["state"], pr["mergeable"], pr["draft"],
                    sorted(lb["name"] for lb in pr["labels"]), linked["state"],
                    sorted(lb["name"] for lb in linked["labels"]), main_sha(repo)[0], proofs[:1],
                    failing(said, step["sha"], step["graded"]), failing(rv, step["sha"], 0), reviewing(said),
                    live_digest(str(pr.get("body") or "")),
                    *([survivor(said, step["sha"])[0] == base, failing(said, base, step["graded"]),
                       failing(rv, base, 0)]
                      if base else [])]
            paused = [r["number"] for r in gh_list(f"repos/{repo}/issues?state=open&labels={PAUSE}&per_page=100")
                      if "pull_request" not in r and PAUSE in {str(lb["name"]) for lb in r["labels"]}]
        except (KeyError, TypeError, ValueError) as e:
            raise Failed(f"{step['item']}: a merge re-read without its fields ({e!r})") from e
        want = [step["sha"], "open", True, False, step["labels"], "open", step["issue_labels"], step["main"],
                [step["proof"]], False, False, False, step["live"], *([True, False, False] if base else [])]
        if paused:
            raise Failed(f"{step['item']}: {repo} paused by {PAUSE} on {paused} since the tick's read, not merged")
        if seen != want:
            raise Failed(f"{step['item']} moved since the tick's read ({seen} against {want}), not merged")
        run(["gh", "pr", "merge", number, "-R", repo, "--squash", "--match-head-commit", step["sha"]], 60)
    elif step["do"] == "unlabel":
        try:
            run(["gh", "api", "-X", "DELETE", f"{issue}/labels/" + urllib.parse.quote(step["label"], safe="")])
        except Failed as e:
            if "(HTTP 404)" not in str(e):
                raise
    elif step["do"] == "label":
        run(["gh", "api", "-X", "POST", f"{issue}/labels", "-f", f"labels[]={step['label']}"])
    else:
        posted = run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", f"body={step['body']}"])
        if step.get("job") == "review" and (m := CLAIM.fullmatch(step["body"])) and m.group(1) == step["slot"] \
                and m.group(2) == "review" and records:
            try:
                cid = json.loads(posted)["id"]
                if type(cid) is not int:
                    raise TypeError(f"comment id {cid!r}")
                known = load_records(records) or {}
                known.setdefault(step["item"], []).append([cid, step["slot"], str(step["sha"])])
                save_records(records, known)
            except (OSError, ValueError, KeyError, TypeError) as e:
                log(f"{step['item']}: its review claim by {step['slot']} is not recorded in {records} ({e!r}), "
                    "so its grade merges nothing")


def pattern(regex: str) -> Any:
    def check(value: str) -> str:
        if not re.fullmatch(regex, value):
            raise argparse.ArgumentTypeError(f"{value!r} does not match {regex}")
        return value
    return check


def stamp(path: str, rc: int, seconds: float, plan_pace: float | None = None, held: bool = False) -> None:
    old: dict[str, float] = {}
    try:
        with open(path, encoding="utf-8") as f:
            old = {name: float(value) for name, value in (line.split() for line in f)}
    except (OSError, ValueError):
        pass
    late = old.get("factory_pick_ticks_past_deadline_total", 0) + (seconds > DEADLINE)
    new = {**old, "factory_pick_tick_duration_seconds": round(seconds, 3),
           "factory_pick_ticks_past_deadline_total": late,
           "factory_pick_ticks_past_deadline_in_a_row": (old.get("factory_pick_ticks_past_deadline_in_a_row", 0) + 1)
           * (seconds > DEADLINE), HELD_SERIES: int(held)}
    new.pop(PACE_SERIES, None)
    if plan_pace is not None:
        new[PACE_SERIES] = round(plan_pace, 4)
    if rc == 0:
        new["factory_pick_last_success_timestamp_seconds"] = round(time.time())
    with open(f"{path}.tmp", "w", encoding="utf-8") as f:
        f.write("".join(f"{name} {value}\n" for name, value in new.items()))
    os.replace(f"{path}.tmp", path)


def main() -> int:
    started, GH_CALLS[0] = time.monotonic(), 0
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the planned steps and change nothing (the default)")
    mode.add_argument("--apply", action="store_true", help="perform them")
    p.add_argument("--repo", action="append", required=True, type=pattern(r"[\w.-]+/[\w.-]+"), help="owner/name")
    p.add_argument("--slots", required=True,
                   help="JSON list of {host, slot, kinds, window}; a window slot (days, wake, off, or a list) is read "
                        "from 15 min after wake to 30 min before off, and gets no new job in the 90 min before off")
    p.add_argument("--wip-file", required=True, help="factory-outcomes' factory.prom")
    p.add_argument("--night", required=True, type=pattern(r"(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d"),
                   help="HH:MM-HH:MM, the fleet's night, when no host-changing PR merges while a batch awaits live "
                        "on a host that is up")
    p.add_argument("--live-bound", type=float, default=90, help="minutes a PR may await live on an up host")
    p.add_argument("--memory-floor", type=float, default=3, help="GiB of MemAvailable a host needs for a new job")
    p.add_argument("--deploy-nodes", action="append", default=[], type=pattern(r"[\w.-]+=[\w.-]+(?:,[\w.-]+)*"),
                   help="HOST=NODE[,NODE...]: the Prometheus nodes HOST's deploy needs up; a host not named needs "
                        "itself")
    p.add_argument("--deploy-window", action="append", default=[],
                   type=pattern(rf"[\w.-]+={CALENDAR}(?:\|{CALENDAR})*"),
                   help="HOST=CALENDAR[|CALENDAR...]: an OnCalendar HOST deploys in, such as its deploy timer's or its "
                        "builder's window; each one named must hold, and a PR awaits live only from its opening")
    p.add_argument("--prometheus", required=True, help="Prometheus URL, for worker_work_entries")
    p.add_argument("--prove", action="append", default=[], type=pattern(NAME.pattern),
                   help="a host whose Herdr workspace prove runs scripts/prove-pr.py on a head graded 9 or more")
    p.add_argument("--stamp", help="textfile for the tick's seconds, the counts of ticks past the deadline, in all "
                                   "and in a row, and, on exit 0, the time of success")
    p.add_argument("--merge", action="store_true",
                   help="merge a PR graded and proved on the current main, and carry a proof to a new main (#2101)")
    p.add_argument("--reviews", type=pathlib.Path, default=None,
                   help="the picker's own record of the review claims it posted; --merge counts only their grades")
    p.add_argument("--plan-file", help="usage-reset-pages' claude-plan.prom; while the weekly spend runs ahead of the "
                                       "linear line, implement waits for hotfix work alone")
    p.add_argument("--now", type=datetime.fromisoformat, default=None, help="ISO time, for tests")
    p.add_argument("--transitions", type=pathlib.Path, default=None,
                   help="a node-exporter textfile counting the transitions this pass made")
    p.add_argument("--hooks", type=pathlib.Path, default=None,
                   help="JSON list of {machine, from, to, unit}: the user unit each matching transition starts")
    a = p.parse_args()
    here = pathlib.Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent / "factory-machine")]
    import factory_machine
    now = a.now or datetime.now().astimezone()
    rc = 0
    cached = a.reviews.with_name("comments.json") if a.reviews else None
    cache = Comments(load_comments(cached))
    hooks: list[dict[str, str]] = []
    try:
        loaded = json.loads(a.hooks.read_text()) if a.hooks else []
        if not isinstance(loaded, list) or not all(
                isinstance(h, dict) and sorted(h) == ["from", "machine", "to", "unit"]
                and all(isinstance(v, str) for v in h.values()) for h in loaded):
            raise ValueError("not a list of {machine, from, to, unit} strings")
        hooks = loaded
    except (OSError, ValueError) as e:
        log(f"--hooks {a.hooks}: {e}; no hook starts this pass")
        rc = 1
    try:
        with open(a.slots, encoding="utf-8") as f:
            listed: list[dict[str, Any]] = json.load(f)
        slots: list[dict[str, Any]] = [w for s in listed if (w := windowed(s, now))]
        configured = {f"{s['host']}-{s['slot']}" for s in listed}
        names = sorted({str(s["host"]) for s in slots} | set(a.prove))
        got: list[list[Item]] = []
        read_ok: set[str] = set()
        for repo in a.repo:
            try:
                got.append(read(repo, any(LIGHT in s["kinds"] for s in listed), cache))
                read_ok.add(repo)
            except Failed as e:
                log(f"{e}; {repo} skipped this tick")
        if not got:
            raise Failed("no --repo could be read")
        items = [it for its in got for it in its]
    except (OSError, ValueError, KeyError, TypeError, Failed) as e:
        log(f"{e}; pass stopped after {GH_CALLS[0]} gh calls, {cache.reads} comment reads")
        return 1
    hosts: dict[str, Host] = {}
    for name in names:
        try:
            hosts[name] = read_host(name, [str(s["slot"]) for s in slots if s["host"] == name])
        except Failed as e:
            log(f"{e}; {name}'s slots skipped")
            rc = 1
    counted = wip(a.wip_file, now)
    try:
        up: dict[str, float] | None = by_node(a.prometheus, 'up{job="node-exporter"}')
    except Failed as e:
        log(str(e))
        up = None
    nodes = {h: n.split(",") for h, n in (d.split("=", 1) for d in a.deploy_nodes)}
    windows: dict[str, list[str]] = {}
    for d in a.deploy_window:
        windows.setdefault(d.split("=", 1)[0], []).append(d.split("=", 1)[1])
    why, live = delivery(counted, up, nodes, windows, now, a.live_bound * 60)
    limited = why is not None
    if limited:
        log(f"delivery unhealthy, {why}: implement and fix skipped this tick")
    else:
        log(f"delivery healthy: {len(live)} awaiting live, oldest "
            f"{(now.timestamp() - live[0][2]) / 60 if live else 0:.0f} min")
    merge_hold = f"delivery unhealthy, {why}" if limited else (
        f"night, {live[0][1]} awaits live on {live[0][0]}" if live and is_night(now, a.night) else "")
    try:
        free_mem = by_node(a.prometheus, "node_memory_MemAvailable_bytes")
        pressure = by_node(a.prometheus, "rate(node_pressure_memory_waiting_seconds_total[5m])")
    except Failed as e:
        log(str(e))
        free_mem, pressure = {}, {}
    short: set[str] = set()
    for h in sorted({s["host"] for s in slots if LIMITED & set(s["kinds"])}):
        mem, psi = free_mem.get(h), pressure.get(h)
        if mem is None or psi is None or mem < a.memory_floor * 2**30 or psi >= 0.2:
            log(f"{h}: MemAvailable {'unknown' if mem is None else f'{mem / 2**30:.1f} GiB'}, memory pressure "
                f"{'unknown' if psi is None else f'{psi:.2f}'}: no new implement or fix job this tick")
            short.add(h)
    slots = [{**s, "kinds": [k for k in s["kinds"] if k not in LIMITED]} if s["host"] in short else s for s in slots]
    plan_pace: float | None = None
    if a.plan_file:
        try:
            with open(a.plan_file, encoding="utf-8") as f:
                got_pace = pace(f.read(), now.timestamp())
        except OSError as e:
            got_pace = f"{a.plan_file}: {e.strerror or e}"
        if isinstance(got_pace, str):
            log(f"plan claude: unknown ({got_pace}), implement dispatched as usual")
        else:
            plan_pace = got_pace
    held = plan_pace is not None and plan_pace > PACE_BAND
    if plan_pace is not None:
        log(f"plan claude: pace {plan_pace:+.2f}, " + ("implement held (hotfix only)" if held else "implement open"))
    try:
        work: dict[tuple[str, str], float] | None = work_entries(a.prometheus)
        locked: dict[tuple[str, str], float] | None = work_entries(a.prometheus, "worker_heavy_lock_open")
    except Failed as e:
        log(f"{e}; every slot skipped")
        work, locked, rc = None, None, 1
    entry_names: dict[tuple[str, str], set[str]] = {}
    try:
        for key, labels, _ in samples(a.prometheus, "worker_work_entry_info") if work is not None else []:
            entry_names.setdefault(key, set()).add(str(labels.get("entry", "")))
    except Failed as e:
        log(f"{e}; no work entry is named this tick")
        entry_names = {}
    newest: dict[str, tuple[int, Item]] = {}
    for it in items:
        for i, b in it.comments:
            if (m := CLAIM.fullmatch(b)) and i > newest.get(m.group(1), (0, it))[0]:
                newest[m.group(1)] = (i, it)
    claimed = {sid for sid, (i, it) in newest.items()
               if not any(j > i and b.split("\n", 1)[0] == f"Freed: {sid}" for j, b in it.comments)}
    left = {sid for s in slots if len(got) == len(a.repo) and hosts.get(s["host"])
            and (work or {}).get((s["host"], s["slot"])) and not (locked or {}).get((s["host"], s["slot"]))
            and (sid := f"{s['host']}-{s['slot']}") not in claimed}
    ended: list[Item] = []
    for repo in a.repo if left else []:
        try:
            ended += read_ended(repo, left, cache)
        except Failed as e:
            log(f"{e}; no leftover work dir is freed this tick")
            ended = []
            break
    if a.apply and cached:
        try:
            save_comments(cached, {**{k: v for k, v in cache.old.items() if k.rpartition("#")[0] not in read_ok},
                                   **cache.new})
        except OSError as e:
            log(f"{cached}: comments not saved ({e!r})")
    dispatched = load_records(a.reviews)
    if dispatched is None:
        log(f"{a.reviews} is unreadable or over {RECORDS_MAX} bytes: no review counts for a merge this tick, "
            "the next recorded claim starts it afresh")
    elif a.apply and a.reviews:
        open_prs = {it.key for it in items if it.pr}
        kept = {k: v for k, v in dispatched.items() if k in open_prs or k.rpartition("#")[0] not in read_ok}
        if kept != dispatched:
            try:
                save_records(a.reviews, kept)
            except OSError as e:
                log(f"{a.reviews}: records of closed PRs not pruned ({e!r})")
            dispatched = kept
    drops: dict[str, dict[str, str]] = {}
    groups, applying = plan(slots, hosts, items, limited, work, a.repo, now.timestamp(), tuple(a.prove), locked,
                            counted[1] if counted else -math.inf, a.merge, ended, entry_names, dispatched,
                            configured, drops=drops, merge_hold=merge_hold, pace_held=held), time.monotonic()
    for kind, seen in drops.items():
        what, text = next(iter(seen.items()))
        log(f"unmatched {kind}: {len(seen)} this tick, first {what}: {text[:200]!r}")
    if a.apply and drops:
        factory_machine.unmatched("work-item", {k: len(drops.get(k, {})) for k in DROPS}, by="picker",
                                  prom=a.transitions)
    for steps in groups:
        if a.apply and time.monotonic() - applying > DEADLINE:
            log(f"past the {DEADLINE} s deadline, the remaining groups left to the next tick")
            break
        for step in steps:
            print(json.dumps(step, sort_keys=True), flush=True)
            if a.apply:
                try:
                    apply(step, a.reviews)
                except Failed as e:
                    log(f"{e}; {step['item']}'s {step.get('job', 'reap')} skipped")
                    rc = rc if isinstance(e, (Stuck, Waits)) else 1
                    if isinstance(e, Stuck) and step.get("stuck"):
                        factory_machine.fire("slot", "closing", "stuck", item=step["item"], slot=step["slot"],
                                             by="picker", prom=a.transitions, hooks=hooks)
                    break
                for edge in [step["edge"], *step.get("also", [])] if "edge" in step else []:
                    machine, state, event, *holds = edge
                    factory_machine.fire(machine, state, event, holds, item=step["item"], slot=step.get("slot", ""),
                                         by="picker", prom=a.transitions, hooks=hooks)
    log(f"{GH_CALLS[0]} gh calls this pass, {cache.reads} comment reads")
    if a.stamp:
        stamp(a.stamp, rc, time.monotonic() - started, plan_pace, held)
    return rc


if __name__ == "__main__":
    sys.exit(main())
