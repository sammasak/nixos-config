#!/usr/bin/env python3
"""One stateless pass of the picker (#1688): read the open sammasak items of each --repo and the slot panes of each
host, reap the slots whose claimed job is finished and free them once their pane has exited, hold an item whose
closing comment is outside the grammar and free its exited slot, park PRs out of rounds, claim the oldest job per
free slot with a Slot: comment and a fresh session in the slot's Herdr workspace, and start scripts/prove-pr.py once per
head graded 9 or more and main in each --prove host's idle prove pane, then post Prove: and Main: on the PR; a head
whose proof passed on an older main gets `--carry <that main> --head <head>` (needs proof on new main), one with a
failed proof none. With --merge (off in modules/homelab/factory-pick.nix's unit until rule 2 names the picker; without
it no merge and no carry, a head is proved once) it merges (#2101), one PR per repo a tick, with --match-head-commit
after re-reading head, labels, state, main, its newest proof and its comments, a linked open PR whose linked issue
holds an implement claim closed by that slot's signed `Done: PR #<n>`, whose last grade on its exact head by a slot
that neither implemented nor fixed it is 9 or more, with no grade under 9 on that head in or after its comment, with
an Evidence: line and ends in exec-pool-push-filter's `-- <slot>` signature of its review claim's own slot, whose newest
prove/pr-plus-main status on that head is success on the current main (a carry included), that GitHub calls mergeable
(behind main is no refusal; a conflict is handed to a fix, an uncomputed one waits), that changes no PROTECTED file,
and, under the WIP limit or while factory.prom's last run is not newer than main's head commit (so the picker's own
last merge is not yet counted), only when every file is PROSE; then posts the merge comment. A slot whose guest has the
heavy-work lock open (worker_heavy_lock_open above 0: it waits for the lock or holds it) is busy like one with a pane,
so it is not reset under its build (#2073). Dry run unless --apply.

With --apply and --unmatched PATH it also counts what it read that fits no transition (#2098), as
factory_unmatched_total{machine="work_item",kind}: done_none, a claim whose closing comment's first line is Done: none,
and closing_unparsed, a closing comment held with Unparsed:, each counted once per item and claim comment across passes.
PATH.json keeps the counts, the dedupe keys and the first example of each kind, PATH.prom the textfile; both are
rewritten after the plan, before any step is applied, and every kind is written, 0 when never seen."""

from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

AUTHOR = "sammasak"
USER = "lukas"
POOL = "agent:pool-"
READY, RUNNING, PARKED, HOLD = "agent:pool-ready", "agent:pool-running", "agent:pool-parked", "agent:pool-hold"
STOP = {HOLD, PARKED, "epic", "question", "needs-owner", "blocked", "tracking", "duplicate", "wontfix"}
LIMITED = {"implement", "fix"}
PROVEN = {f"{AUTHOR}/herman", f"{AUTHOR}/nixos-config"}
SHELLS = {"fish", "bash", "zsh", "sh"}
ROUNDS = 3
BOUND = 3
FRESH = 20 * 60
TIMEOUT = 90 * 60
DEADLINE = 150
EXIT_SEC = 30
STOP_SEC, SSH_SEC, QUOTE = 90, 30, 300
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ISSUE = re.compile(r"[1-9][0-9]{0,9}")
GRADE = re.compile(r"^Grade: (10|[0-9])/10 \(head ([0-9a-f]{7,40})\)", re.MULTILINE)
EVIDENCE = re.compile(r"^Evidence: \S", re.MULTILINE)
PROOF = re.compile(r"(?:UNKNOWN )?main=([0-9a-f]{12}) (?:from=([0-9a-f]{12}) )?tree=[0-9a-f]{12} [0-9]+s")
PROTECTED = re.compile(r"(?i)(?:.*/)?(?:CLAUDE\.md|AGENTS\.md|SKILL\.md|global-context\.md)"
                       r"|(?:.*/)?(?:\.claude|\.agents|\.codex|\.github|\.githooks|skills|agents|secrets)/.*"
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
PROSE = re.compile(r"README\.md|CHANGELOG\.md|docs/.*\.md")
CLAIM = re.compile(r"Slot: (\S+)\nJob: (triage|implement|review|fix)\s*")
TRIAGE = re.compile(r"Triage: (duplicate|wontfix|tracking|needs-owner|epic|blocked|question|ready)")
NEXT = re.compile(r"Next: (review|hold|parked|none)")
DONE_PR = re.compile(r"Done: PR #([1-9][0-9]{0,9}) \(head ([0-9a-f]{40})\)")
LINK = re.compile(r"\b(?:closes|fixes|resolves|refs) #([0-9]+)\b", re.IGNORECASE)
AWAITING = re.compile(r'^factory_pr_awaiting_live_timestamp_seconds\{((?:[A-Za-z_]\w*="(?:[^"\\]|\\.)*",?)*)\}',
                      re.MULTILINE)
LAST_RUN = re.compile(r"^factory_outcomes_last_run_timestamp_seconds (\S+)$", re.MULTILINE)
SOURCE_FAILED = re.compile(r"^factory_outcomes_source_failed(?:\{.*\})? (\S+)$", re.MULTILINE)
SHELL = "bash -c 'exec -a {agent} machinectl shell {user}@{slot} /run/current-system/sw/bin/fish -l -c "
TRIAGE_LAUNCH = SHELL + "\"exec {cmd} \\$argv[3]\" \"$@\"' bash {repo} {n} 'work on {repo}#{m}'"
LAUNCH = SHELL + "\"exec worker-start {flag}\\$argv[1] \\$argv[2] -- {cmd}\" \"$@\"' bash {repo} {n}"
PROVE = ("flock -n /tmp/factory-prove.lock bash -c 'd=$(mktemp -d) && "
         "git clone -q --depth 1 git@github.com:sammasak/nixos-config.git \"$d/src\" && "
         "python3 -I \"$d/src/scripts/prove-pr.py\" {carry}\"$0\" \"$1\"; rc=$?; rm -rf \"$d\"; exit $rc' {repo} {n}")
KINDS = ("done_none", "closing_unparsed")
HELP = ("Observations that fit no state or transition of docs/factory-states.md, by machine and kind; the first "
        "example of each is kept in the writer's unmatched file.")
CMD = {"claude": "claude --dangerously-skip-permissions", "pi": "pi --model homelab/local"}


class Failed(Exception):
    pass


class Stuck(Failed):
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

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


class Claim(NamedTuple):
    id: int
    slot: str
    job: str
    item: Item


@dataclass
class Host:
    runs: dict[str, list[str]] = field(default_factory=dict)
    tails: dict[str, list[str]] = field(default_factory=dict)
    idle: set[str] = field(default_factory=set)
    roots: dict[str, str] = field(default_factory=dict)
    machines: dict[str, str] = field(default_factory=dict)


def log(msg: str) -> None:
    print(f"factory-pick: {msg}", file=sys.stderr)


def run(argv: list[str], timeout: int = 20) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{argv}: {e}") from e
    if done.returncode != 0:
        raise Failed(f"{argv} exited {done.returncode}: {done.stderr.strip()[:200]}")
    return done.stdout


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


def author(raw: Any) -> Any:
    user = raw.get("user") if isinstance(raw, dict) else None
    return user.get("login") if isinstance(user, dict) else None


def failing(comments: list[tuple[int, str]], sha: str, after: int) -> bool:
    return any(int(g) < 9 and sha.startswith(h) for i, b in comments if i >= after for g, h in GRADE.findall(b))


def main_sha(repo: str) -> tuple[str, float]:
    got = parse(["gh", "api", f"repos/{repo}/commits/main"])
    return str(got["sha"]), datetime.fromisoformat(str(got["commit"]["committer"]["date"]).replace("Z", "+00:00")
                                                   ).timestamp()


def read(repo: str) -> list[Item]:
    raw = [r for r in gh_list(f"repos/{repo}/issues?state=open&per_page=100") if "pull_request" not in r]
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
            mine = [c for c in gh_list(f"repos/{repo}/issues/{it.number}/comments?per_page=100") if author(c) == AUTHOR]
            it.comments = [(int(c["id"]), str(c.get("body") or "")) for c in mine]
            it.times = {int(c["id"]): datetime.fromisoformat(str(c["created_at"]).replace("Z", "+00:00")).timestamp()
                        for c in mine}
            if it.pr and repo in PROVEN and re.fullmatch("[0-9a-f]{40}", it.sha) and any(
                    int(g) >= 9 and it.sha.startswith(h) for _, b in it.comments for g, h in GRADE.findall(b)):
                try:
                    main = main or main_sha(repo)
                    pr = parse(["gh", "api", f"repos/{repo}/pulls/{it.number}"])
                    files = gh_list(f"repos/{repo}/pulls/{it.number}/files?per_page=100")
                    proofs = [s for s in gh_list(f"repos/{repo}/commits/{it.sha}/statuses?per_page=100") if s.get(
                        "context") == "prove/pr-plus-main" and author({"user": s.get("creator")}) == AUTHOR]
                    it.files = [str(f[k]) for f in files for k in ("filename", "previous_filename") if f.get(k)] \
                        if len(files) == pr["changed_files"] else None
                    it.mergeable = None if pr["mergeable"] is None else (
                        pr["mergeable"] is True and pr.get("mergeable_state") != "dirty")
                    it.current = pr["draft"] is False and pr["state"] == "open" and pr["head"]["sha"] == it.sha
                    it.proof = (str(proofs[0]["state"]), str(proofs[0].get("description") or "")) if proofs else None
                    it.main, it.main_at = main
                except (Failed, KeyError, TypeError, ValueError) as e:
                    log(f"{it.key}: its merge reads failed ({e!r}), neither proved nor merged this tick")
    except (KeyError, TypeError, ValueError) as e:
        raise Failed(f"{repo}: an item or comment without its fields ({e})") from e
    return items


def read_host(host: str, slots: list[str]) -> Host:
    out = Host()
    try:
        panes = parse(["herdr", "--machine", host, "pane", "list"])["result"]["panes"]
        spaces = parse(["herdr", "--machine", host, "workspace", "list"])["result"]["workspaces"]
        labels = {str(w["workspace_id"]): str(w["label"]) for w in spaces}
        for p in panes:
            pane = str(p["pane_id"])
            out.roots.setdefault(labels.get(str(p["workspace_id"]), ""), pane)
            procs = parse(["herdr", "--machine", host, "pane", "process-info", "--pane", pane])
            procs = procs["result"]["process_info"]["foreground_processes"]
            if all(proc["name"] in SHELLS for proc in procs):
                out.idle.add(pane)
            for proc in procs:
                argv = [str(a) for a in proc.get("argv") or []]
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


def work_entries(url: str, name: str = "worker_work_entries") -> dict[tuple[str, str], float]:
    query = urllib.parse.urlencode({"query": name})
    out: dict[tuple[str, str], float] = {}
    try:
        with urllib.request.urlopen(f"{url}/api/v1/query?{query}", timeout=20) as r:
            for sample in json.loads(r.read())["data"]["result"]:
                key, value = (str(sample["metric"]["node"]), str(sample["metric"]["slot"])), float(sample["value"][1])
                out[key] = max(out[key], value) if key in out else value
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        raise Failed(f"prometheus {url}: {name} ({e!r})") from e
    return out


def wip(path: str, now: datetime) -> tuple[int, float] | None:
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
        log(f"WIP file {path}: a source failed its read, the count is unknown")
        return None
    return len({(s.get("repo"), s.get("pr")) for s in (dict(re.findall(r'([A-Za-z_]\w*)="((?:[^"\\]|\\.)*)"', m))
                                                     for m in AWAITING.findall(text)) if s.get("host")}), ts


def is_night(now: datetime, night: str) -> bool:
    start, end = night.split("-")
    hm = now.astimezone().strftime("%H:%M")
    return (start <= hm or hm < end) if start > end else start <= hm < end


Step = dict[str, Any]


def marked(it: Item, c: Claim, kinds: tuple[str, ...] = ("Freed", "Stuck")) -> int:
    return sum(i > c.id and b.split("\n", 1)[0] in {f"{k}: {c.slot}" for k in kinds} for i, b in it.comments)


def free(ctx: Step, slot: str, task: str, full: bool) -> list[Step]:
    idle = f"container-idle-restart-{slot}.service"
    units = ((f"worker-snapshot-{slot}@{task}.service", 360), (f"worker-reset@{slot}.service", 660),
             (f"worker-reset-keep@{slot}.service", 60), (idle, 90))[0 if full else 3:]
    steps: list[Step] = [*({**ctx, "do": "unit", "unit": u, "wait": start + STOP_SEC + SSH_SEC} for u, start in units),
                         {**ctx, "do": "emptied", "unit": idle}]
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
         counted: float = -math.inf, merging: bool = False,
         odd: list[tuple[str, str, str]] | None = None) -> list[list[Step]]:
    found = odd if odd is not None else []
    issues = {it.key: it for it in items if not it.pr}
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
    claims = [Claim(i, m.group(1), m.group(2), it) for it in items for i, body in it.comments
              if (m := CLAIM.fullmatch(body))]
    named = {f"{s['host']}-{s['slot']}": s for s in slots}
    busy = {f"{s['host']}-{s['slot']}" for s in slots
            if s["host"] not in hosts or hosts[s["host"]].runs.get(s["slot"])
            or (locked or {}).get((s["host"], s["slot"]))}

    def expired(c: Claim) -> bool:
        return c.job in LIMITED and c.slot in named and named[c.slot]["host"] in hosts \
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

    def fruitless(it: Item) -> list[tuple[Claim, str | None]]:
        held = max((i for i, b in it.comments if b.startswith("Held: ")), default=0)
        mine = [c for c in claims if c.item is it and c.id > held]
        out = []
        for k, c in enumerate(mine):
            last = k + 1 == len(mine)
            said = closing(c, math.inf if last else mine[k + 1].id, linked.get(it.key))
            try:
                got = close(c, math.inf if last else mine[k + 1].id, linked.get(it.key))
            except Failed:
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
            return "implement" if READY in it.labels else None
        if it.key not in linked:
            return None
        graded = grades(it)
        on_head = [(g, ev, head == it.sha, signed, slot, i) for g, head, ev, signed, slot, i in graded
                   if it.sha.startswith(head)]
        if not on_head:
            return "review"
        if on_head[-1][0] >= 9:
            if it.repo not in PROVEN or not re.fullmatch("[0-9a-f]{40}", it.sha):
                return None
            if not merging:
                return None if any(re.fullmatch(rf"Prove: \S+ \(head {it.sha}\)", b.split("\n", 1)[0].rstrip())
                                   for _, b in it.comments) else "prove"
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
            why = [w for w, bad in [("no Evidence: line", not on_head[-1][1]), ("a short head", not on_head[-1][2]),
                                    ("not signed by its review slot", not on_head[-1][3]),
                                    ("a later or quoted grade under 9 on its head",
                                     failing(it.comments, it.sha, on_head[-1][5])),
                                    ("no implement claim on its linked issue closed by its Done: PR, left to the "
                                     "coordinator", made is None),
                                    ("graded by a slot that implemented or fixed it",
                                     on_head[-1][4] in own(it) | ({made.slot} if made else set())),
                                    ("needs proof on new main", passed and not fresh),
                                    ("no success proof", not passed), ("not mergeable", not it.current),
                                    ("files unread", it.files is None),
                                    ("a protected file", any(PROTECTED.fullmatch(f) for f in files)),
                                    ("WIP-limited, not prose-only",
                                     limited and not all(PROSE.fullmatch(f) for f in files)),
                                    ("the WIP count is not newer than main's head commit, not prose-only",
                                     counted <= it.main_at and not all(PROSE.fullmatch(f) for f in files))] if bad]
            if not why:
                return "merge"
            log(f"{it.key}: graded {on_head[-1][0]}/10 on its head, not merged on main {it.main[:12]}: "
                + ", ".join(why))
            proved = bool(m) and not passed or fresh or any(
                re.match(rf"Prove: \S+ \(head {it.sha}\)[ \t]*\nMain: {it.main}[ \t]*(?:\n|$)", b)
                for _, b in it.comments)
            return None if proved else "prove"
        return "park" if len(graded) >= ROUNDS else "fix"

    def release(it: Item, c: Claim, ctx: Step, reaped: bool = False) -> list[Step]:
        s = named.get(c.slot)
        h, entries = (hosts.get(s["host"]), (work or {}).get((s["host"], s["slot"]))) if s else (None, None)
        if not (s and h and max((x for x in claims if x.slot == c.slot), key=lambda x: x.id) is c
                and (reaped or c.slot not in busy) and h.machines.get(s["slot"]) == "running"
                and entries is not None and not marked(it, c, ("Freed",)) and marked(it, c, ("Stuck",)) < 2):
            return []
        name, n = it.repo.split("/")[1], str(linked.get(it.key, it).number)
        if all(NAME.fullmatch(x) for x in (s["host"], s["slot"], name)) and ISSUE.fullmatch(n):
            return free({**ctx, "job": "free", "host": s["host"]}, s["slot"], f"{name}-{n}", entries > 0)
        log(f"{c.slot}: {it.key}'s host, slot or task {name}-{n} is no plain name, not freed")
        return []

    groups: list[list[Step]] = []
    bad: set[str] = set()
    for it in items:
        c = latest(it)
        said = (closing(c, issue=linked.get(it.key)) or "") if c else ""
        lines = [*said.split("\n"), ""]
        try:
            got = close(c, issue=linked.get(it.key)) if c else None
        except Failed as e:
            bad.add(it.key)
            if c is None:
                continue
            found.append(("closing_unparsed", f"{it.key} {c.id}", f"{it.key} {c.slot} {lines[0].rstrip()[:150]}"))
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
        if c and got and got[2] == "none" and lines[0].rstrip() == "Done: none":
            found.append(("done_none", f"{it.key} {c.id}", f"{it.key} {c.slot} Done: none {lines[1].strip()[:150]}"))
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
        reaped = False
        if s and h and c.slot in busy and last is c:
            on = h.runs.get(s["slot"], [])
            if len(on) != 1:
                log(f"{c.slot}: {it.key} is closed, but {len(on)} panes run it, not reaped")
            elif (tail := h.tails.get(on[0], [])[:2]) != [it.repo, str(linked.get(it.key, it).number)]:
                log(f"{c.slot}: {it.key} is closed, but its pane runs {tail}, not reaped")
            else:
                steps.append({**ctx, "do": "reap", "host": s["host"], "pane": on[0], "wait": EXIT_SEC,
                              "edge": ["slot", "working", "timeout" if timeout else "close"]})
                reaped = True
        freed = release(it, c, ctx, reaped)
        steps += freed
        if timeout and (freed or emptied(c)):
            steps += swap
            it.labels = labels
        if steps:
            groups.append(steps)
            if timeout:
                bad.add(it.key)
    pool = sorted(((k, it) for it in items if it.key not in bad and (k := job(it))),
                  key=lambda c: (not c[1].pr, repos.index(c[1].repo), c[1].created, c[1].number))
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
        grade, *_, counted_at = [g for g in grades(it) if it.sha.startswith(g[1])][-1]
        desc = (it.proof or ("", ""))[1]
        made = PROOF.fullmatch(desc)
        body = (f"Picker merge (#2101): head {it.sha}, graded {grade}/10 with Evidence: by an independent review on "
                f"this head, prove/pr-plus-main success ({desc}) made on main "
                + (f"{made.group(2)}, carried to main {made.group(1)}" if made and made.group(2) else
                   f"{made and made.group(1)}") + f", merged into main {it.main}")
        groups.append([{**ctx, "do": "merge", "sha": it.sha, "main": it.main, "labels": sorted(it.labels),
                        "issue": linked[it.key].number, "issue_labels": sorted(linked[it.key].labels),
                        "proof": list(it.proof or ("", "")), "graded": counted_at},
                       {**ctx, "do": "comment", "body": body}])
    groups += [[{"slot": "", "job": "unlinked", "item": it.key, "do": "comment",
                 "body": f"Unlinked: no open issue\nAdd Refs #N to the PR body, or name the branch "
                         f"pool/{it.repo.split('/')[1]}-N, so the picker gives it a job",
                 "edge": ["work-item", "unlinked", "unlinked"]}]
               for it in items if it.pr and it.key not in linked and not it.labels & STOP
               and not any(b.startswith("Unlinked:") for _, b in it.comments)]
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
        pick = next(((k, it) for k, it in pool if k in kinds and it.key not in taken and not (
            k == "review" and sid in own(it))), None)
        if pick is None:
            continue
        pane = h.roots.get(s["slot"])
        if pane is not None and pane not in h.idle:
            log(f"{sid}: workspace {s['slot']}'s pane {pane} runs no idle shell, skipped")
            continue
        kind, it = pick
        taken.add(it.key)
        ctx = {"slot": sid, "job": kind, "item": it.key}
        body = f"Slot: {sid}\nJob: {kind}"
        agent = "pi" if s["slot"].startswith("pi") else "claude"
        command = (TRIAGE_LAUNCH if kind == "triage" else LAUNCH).format(
            agent=agent, user=USER, slot=s["slot"], cmd=CMD[agent], repo=it.repo,
            flag="--review " if kind == "review" else "", n=linked[it.key].number if it.pr else it.number, m=it.number)
        swapped: list[Step] = [{**ctx, "do": "label", "label": RUNNING},
                               {**ctx, "do": "unlabel", "label": READY, "edge": ["work-item", "ready", "implement"]}]
        groups.append([{**ctx, "do": "comment", "body": body},
                       {**ctx, "do": "launch", "host": s["host"], "pane": pane, "command": command,
                        "edge": ["slot", "free", kind]},
                       *(swapped if kind == "implement" else [])])
    for host in prove:
        h = hosts.get(host)
        proof = next((it for k, it in pool if k == "prove" and it.key not in taken and it.repo not in merged), None)
        if h is None or proof is None:
            continue
        pane = h.roots.get("prove")
        if pane is not None and pane not in h.idle:
            log(f"{host}: prove pane {pane} runs no idle shell, {proof.key} waits")
            continue
        taken.add(proof.key)
        ctx = {"slot": f"{host}-prove", "job": "prove", "item": proof.key}
        old = PROOF.fullmatch((proof.proof or ("", ""))[1])
        carry = f"--carry {old.group(1)} --head {proof.sha} " if old and merging else ""
        groups.append([{**ctx, "do": "launch", "host": host, "pane": pane,
                        "command": PROVE.format(repo=proof.repo.split("/")[1], n=proof.number, carry=carry)},
                       {**ctx, "do": "comment", "body": f"Prove: {host} (head {proof.sha})\nMain: {proof.main}"}])
    return groups


def record(path: str, found: list[tuple[str, str, str]], now: float) -> None:
    try:
        with open(f"{path}.json", encoding="utf-8") as f:
            store = json.load(f)
        if not isinstance(store, dict) or not all(isinstance(v, dict) and isinstance(v.get("count"), int)
                                                  and isinstance(v.get("seen"), list) for v in store.values()):
            raise ValueError("not an object of {count, first, at, seen}")
    except FileNotFoundError:
        store = {}
    except (OSError, ValueError) as e:
        log(f"{path}.json: {e}; the unmatched counts restart")
        store = {}
    for kind, key, example in found:
        entry = store.setdefault(f"work_item/{kind}", {"count": 0, "first": example[:200], "at": now, "seen": []})
        if key not in entry["seen"]:
            entry["count"] += 1
            entry["seen"] = [*entry["seen"], key][-1000:]
    prom = [f"# HELP factory_unmatched_total {HELP}", "# TYPE factory_unmatched_total counter", *(
        f'factory_unmatched_total{{machine="work_item",kind="{k}"}} {store.get(f"work_item/{k}", {}).get("count", 0)}'
        for k in KINDS)]
    for suffix, text in ((".json", json.dumps(store, sort_keys=True)), (".prom", "\n".join(prom) + "\n")):
        with open(f"{path}{suffix}.tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(f"{path}{suffix}.tmp", f"{path}{suffix}")


def session(machine: list[str], pane: str) -> bool:
    got = parse([*machine, "pane", "process-info", "--pane", pane])
    try:
        return any(p["name"] == "machinectl" for p in got["result"]["process_info"]["foreground_processes"])
    except (KeyError, TypeError) as e:
        raise Failed(f"herdr process-info {pane}: output without its fields ({e!r})") from e


def apply(step: dict[str, Any]) -> None:
    repo, _, number = step["item"].rpartition("#")
    issue = f"repos/{repo}/issues/{number}"
    machine = ["herdr", "--machine", step.get("host", "")]
    if step["do"] == "reap":
        run([*machine, "pane", "run", step["pane"], "/exit"])
        end = time.monotonic() + step["wait"]
        while session(machine, step["pane"]):
            if time.monotonic() > end:
                raise Failed(f"pane {step['pane']} still runs its session {step['wait']} s after /exit, freed later")
            time.sleep(1)
    elif step["do"] in ("unit", "emptied"):
        ssh = ["ssh", f"deploy@{step['host']}"]
        try:
            if step["do"] == "unit":
                run([*ssh, "sudo", "-n", "systemctl", "start", step["unit"]], step["wait"])
            elif (got := run([*ssh, "systemctl", "show", "-p", "ConditionResult,Result", step["unit"]])).split() != [
                    "ConditionResult=yes", "Result=success"]:
                raise Failed(f"{step['unit']}: {got.split()}, so the work dir stayed full or the home was not emptied")
        except Failed as e:
            stuck = f"body=Stuck: {step['slot']}\nUnit: {step['unit']}"
            run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", stuck])
            raise Stuck(str(e)) from e
    elif step["do"] == "launch":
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
            seen = [pr["head"]["sha"], pr["state"], pr["mergeable"], pr["draft"],
                    sorted(lb["name"] for lb in pr["labels"]), linked["state"],
                    sorted(lb["name"] for lb in linked["labels"]), main_sha(repo)[0], proofs[:1],
                    failing(said, step["sha"], step["graded"])]
        except (KeyError, TypeError, ValueError) as e:
            raise Failed(f"{step['item']}: a merge re-read without its fields ({e!r})") from e
        want = [step["sha"], "open", True, False, step["labels"], "open", step["issue_labels"], step["main"],
                [step["proof"]], False]
        if seen != want:
            raise Failed(f"{step['item']} moved since the tick's read ({seen} against {want}), not merged")
        run(["gh", "pr", "merge", number, "-R", repo, "--merge", "--match-head-commit", step["sha"]], 60)
    elif step["do"] == "unlabel":
        run(["gh", "api", "-X", "DELETE", f"{issue}/labels/" + urllib.parse.quote(step["label"], safe="")])
    elif step["do"] == "label":
        run(["gh", "api", "-X", "POST", f"{issue}/labels", "-f", f"labels[]={step['label']}"])
    else:
        run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", f"body={step['body']}"])


def pattern(regex: str) -> Any:
    def check(value: str) -> str:
        if not re.fullmatch(regex, value):
            raise argparse.ArgumentTypeError(f"{value!r} does not match {regex}")
        return value
    return check


def main() -> int:
    started = time.monotonic()
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the planned steps and change nothing (the default)")
    mode.add_argument("--apply", action="store_true", help="perform them")
    p.add_argument("--repo", action="append", required=True, type=pattern(r"[\w.-]+/[\w.-]+"), help="owner/name")
    p.add_argument("--slots", required=True, help="JSON list of {host, slot, kinds}")
    p.add_argument("--wip-file", required=True, help="factory-outcomes' factory.prom")
    p.add_argument("--night", required=True, type=pattern(r"(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d"),
                   help="HH:MM-HH:MM, the fleet's night, when the WIP limit is 1")
    p.add_argument("--prometheus", required=True, help="Prometheus URL, for worker_work_entries")
    p.add_argument("--prove", action="append", default=[], type=pattern(NAME.pattern),
                   help="a host whose Herdr workspace prove runs scripts/prove-pr.py on a head graded 9 or more")
    p.add_argument("--unmatched",
                   help="with --apply, PATH: keep the unmatched store in PATH.json, the textfile in PATH.prom")
    p.add_argument("--merge", action="store_true",
                   help="merge a PR graded and proved on the current main, and carry a proof to a new main (#2101)")
    p.add_argument("--now", type=datetime.fromisoformat, default=None, help="ISO time, for tests")
    p.add_argument("--transitions", type=pathlib.Path, default=None,
                   help="a node-exporter textfile counting the transitions this pass made")
    a = p.parse_args()
    here = pathlib.Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent / "factory-machine")]
    import factory_machine
    now = a.now or datetime.now().astimezone()
    rc = 0
    try:
        with open(a.slots, encoding="utf-8") as f:
            slots: list[dict[str, Any]] = json.load(f)
        names = sorted({str(s["host"]) for s in slots} | set(a.prove))
        got: list[list[Item]] = []
        for repo in a.repo:
            try:
                got.append(read(repo))
            except Failed as e:
                log(f"{e}; {repo} skipped this tick")
        if not got:
            raise Failed("no --repo could be read")
        items = [it for its in got for it in its]
    except (OSError, ValueError, KeyError, TypeError, Failed) as e:
        log(f"{e}; pass stopped")
        return 1
    hosts: dict[str, Host] = {}
    for name in names:
        try:
            hosts[name] = read_host(name, [str(s["slot"]) for s in slots if s["host"] == name])
        except Failed as e:
            log(f"{e}; {name}'s slots skipped")
            rc = 1
    counted, limit = wip(a.wip_file, now), 1 if is_night(now, a.night) else 2
    count = counted[0] if counted else None
    limited = count is None or count >= limit
    if limited:
        log(f"WIP {'unknown' if count is None else count} of {limit}: implement and fix skipped this tick")
    try:
        work: dict[tuple[str, str], float] | None = work_entries(a.prometheus)
        locked: dict[tuple[str, str], float] | None = work_entries(a.prometheus, "worker_heavy_lock_open")
    except Failed as e:
        log(f"{e}; every slot skipped")
        work, locked, rc = None, None, 1
    odd: list[tuple[str, str, str]] = []
    groups = plan(slots, hosts, items, limited, work, a.repo, now.timestamp(), tuple(a.prove), locked,
                  counted[1] if counted else -math.inf, a.merge, odd)
    if a.apply and a.unmatched:
        try:
            record(a.unmatched, odd, now.timestamp())
        except OSError as e:
            log(f"{a.unmatched}: {e}; unmatched counts not written")
            rc = 1
    for steps in groups:
        if a.apply and time.monotonic() - started > DEADLINE:
            log(f"past the {DEADLINE} s deadline, the remaining groups left to the next tick")
            break
        for step in steps:
            print(json.dumps(step, sort_keys=True), flush=True)
            if a.apply:
                try:
                    apply(step)
                except Failed as e:
                    log(f"{e}; {step['item']}'s {step.get('job', 'reap')} skipped")
                    rc = rc if isinstance(e, Stuck) else 1
                    if isinstance(e, Stuck) and step.get("stuck"):
                        factory_machine.fire("slot", "closing", "stuck", item=step["item"], slot=step["slot"],
                                             by="picker", prom=a.transitions)
                    break
                if "edge" in step:
                    machine, state, event, *holds = step["edge"]
                    factory_machine.fire(machine, state, event, holds, item=step["item"], slot=step.get("slot", ""),
                                         by="picker", prom=a.transitions)
    return rc


if __name__ == "__main__":
    sys.exit(main())
