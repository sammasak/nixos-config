#!/usr/bin/env python3
"""One stateless pass of the picker (#1688): read the open sammasak items of each --repo and the slot panes of each
host, reap the slots whose claimed job is finished, park PRs out of rounds, and claim the oldest job per free slot
with a Slot: comment and a fresh session in the slot's Herdr workspace. Dry run unless --apply."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

AUTHOR = "sammasak"
USER = "lukas"
POOL = "agent:pool-"
READY, RUNNING, PARKED = "agent:pool-ready", "agent:pool-running", "agent:pool-parked"
STOP = {"agent:pool-hold", PARKED, "epic", "question", "needs-owner", "blocked", "tracking", "duplicate", "wontfix"}
LIMITED = {"implement", "fix"}
SHELLS = {"fish", "bash", "zsh", "sh"}
ROUNDS = 3
FRESH = 20 * 60
DEADLINE = 150
GRADE = re.compile(r"^Grade: (10|[0-9])/10 \(head ([0-9a-f]{7,40})\)", re.MULTILINE)
CLAIM = re.compile(r"Slot: (\S+)\nJob: (triage|implement|review|fix)(?:\nHead: ([0-9a-f]{40}))?\s*")
LINK = re.compile(r"\b(?:closes|fixes|resolves|refs) #([0-9]+)\b", re.IGNORECASE)
AWAITING = re.compile(r'^factory_pr_awaiting_live_timestamp_seconds\{host="[^"]+",.*\bpr="([^"]*)",repo="([^"]*)"',
                      re.MULTILINE)
LAST_RUN = re.compile(r"^factory_outcomes_last_run_timestamp_seconds (\S+)$", re.MULTILINE)
LAUNCH = ("bash -c 'exec -a {agent} machinectl shell {user}@{slot} /run/current-system/sw/bin/fish -l -c "
          "\"{start}exec {cmd} \\$argv[3]\" \"$@\"' bash {repo} {n} 'work on {repo}#{m}'")
START = "set -l root (worker-start \\$argv[1] \\$argv[2]); and cd -- \\$root; and "
CMD = {"claude": "claude --dangerously-skip-permissions", "pi": "pi --model homelab/local"}


class Failed(Exception):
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

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


class Claim(NamedTuple):
    id: int
    slot: str
    job: str
    head: str | None
    item: Item


@dataclass
class Host:
    runs: dict[str, list[str]] = field(default_factory=dict)
    idle: set[str] = field(default_factory=set)
    roots: dict[str, str] = field(default_factory=dict)


def log(msg: str) -> None:
    print(f"factory-pick: {msg}", file=sys.stderr)


def run(argv: list[str]) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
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


def read(repo: str) -> list[Item]:
    raw = [r for r in gh_list(f"repos/{repo}/issues?state=open&per_page=100") if "pull_request" not in r]
    raw += [{**r, "pr": True} for r in gh_list(f"repos/{repo}/pulls?state=open&per_page=100")]
    items = []
    try:
        for r in raw:
            if r["user"]["login"] == AUTHOR:
                head = r.get("head") or {}
                items.append(Item(repo, int(r["number"]), str(r["created_at"]), {str(lb["name"]) for lb in r["labels"]},
                                  "pr" in r, str(head.get("ref") or ""), str(head.get("sha") or ""),
                                  str(r.get("body") or "")))
        for it in items:
            it.comments = [(int(c["id"]), str(c.get("body") or ""))
                           for c in gh_list(f"repos/{repo}/issues/{it.number}/comments?per_page=100")
                           if (c.get("user") or {}).get("login") == AUTHOR]
    except (KeyError, TypeError, ValueError) as e:
        raise Failed(f"{repo}: an item or comment without its fields ({e})") from e
    return items


def read_host(host: str) -> Host:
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
                    for a in argv:
                        if a.startswith(f"{USER}@"):
                            out.runs.setdefault(a.removeprefix(f"{USER}@"), []).append(pane)
    except (KeyError, TypeError, AttributeError) as e:
        raise Failed(f"herdr {host}: output without its fields ({e!r})") from e
    return out


def wip(path: str, now: datetime) -> int | None:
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
    return len(set(AWAITING.findall(text)))


def is_night(now: datetime, night: str) -> bool:
    start, end = night.split("-")
    hm = now.astimezone().strftime("%H:%M")
    return (start <= hm or hm < end) if start > end else start <= hm < end


Step = dict[str, Any]


def plan(slots: list[Step], hosts: dict[str, Host], items: list[Item], limited: bool) -> list[list[Step]]:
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
    claims = [Claim(i, m.group(1), m.group(2), m.group(3), it) for it in items for i, body in it.comments
              if (m := CLAIM.fullmatch(body))]
    busy = {f"{s['host']}-{s['slot']}" for s in slots
            if s["host"] not in hosts or hosts[s["host"]].runs.get(s["slot"])}

    def group(it: Item) -> list[Item]:
        return [it, linked[it.key]] if it.key in linked else [it, *prs.get(it.key, [])]

    def latest(it: Item) -> Claim | None:
        return max((c for c in claims if c.item is it), key=lambda c: c.id, default=None)

    def job(it: Item) -> str | None:
        if any(x.labels & STOP for x in group(it)) or any((c := latest(x)) and c.slot in busy for x in group(it)):
            return None
        if not it.pr:
            if it.key in prs:
                return None
            if RUNNING in it.labels:
                log(f"{it.key} is {RUNNING} with no open linked PR and no busy slot, left alone")
            if not any(lb.startswith(POOL) for lb in it.labels):
                return "triage"
            return "implement" if READY in it.labels else None
        if it.key not in linked:
            return None
        grades = [(int(g), head) for _, body in it.comments for g, head in GRADE.findall(body)]
        on_head = [g for g, head in grades if it.sha.startswith(head)]
        if not on_head:
            return "review"
        if on_head[-1] >= 9:
            return None
        return "park" if len(grades) >= ROUNDS else "fix"

    def finished(c: Claim) -> bool:
        after = [body for i, body in c.item.comments if i > c.id]
        if c.job == "triage":
            return (any(lb.startswith(POOL) or lb in ("duplicate", "wontfix") for lb in c.item.labels)
                    or any(body.startswith("Triage:") for body in after))
        if c.job == "implement":
            return c.item.key in prs or bool(c.item.labels & STOP)
        if c.job == "review":
            return any(GRADE.search(body) for body in after)
        return c.item.sha != c.head

    groups: list[list[Step]] = []
    for s in slots:
        sid, h = f"{s['host']}-{s['slot']}", hosts.get(s["host"])
        mine = max((c for c in claims if c.slot == sid), key=lambda c: c.id, default=None)
        if h is None or sid not in busy or mine is None or not finished(mine):
            continue
        on = h.runs[s["slot"]]
        if len(on) != 1:
            log(f"{sid}: {mine.item.key} is finished, but {len(on)} panes run it, not reaped")
            continue
        groups.append([{"do": "reap", "slot": sid, "item": mine.item.key, "host": s["host"], "pane": on[0]}])
    pool = sorted(((k, it) for it in items if (k := job(it))), key=lambda c: (c[1].created, c[1].repo, c[1].number))
    for _, it in (c for c in pool if c[0] == "park"):
        log(f"{it.key}: {ROUNDS} grades, the last under 9 on its head, parked")
        groups.append([{"do": "label", "job": "park", "item": it.key, "label": PARKED}])
    taken: set[str] = set()
    for s in sorted(slots, key=lambda s: len(s["kinds"])):
        sid, h = f"{s['host']}-{s['slot']}", hosts.get(s["host"])
        if h is None or sid in busy:
            continue
        kinds = set(s["kinds"]) - (LIMITED if limited else set())
        pick = next(((k, it) for k, it in pool if k in kinds and it.key not in taken and not (
            k == "review" and any(c.slot == sid and c.job in LIMITED for c in claims if c.item in group(it)))), None)
        if pick is None:
            continue
        pane = h.roots.get(s["slot"])
        if pane is not None and pane not in h.idle:
            log(f"{sid}: workspace {s['slot']}'s pane {pane} runs no idle shell, skipped")
            continue
        kind, it = pick
        taken.add(it.key)
        ctx = {"slot": sid, "job": kind, "item": it.key}
        body = f"Slot: {sid}\nJob: {kind}" + (f"\nHead: {it.sha}" if kind == "fix" else "")
        agent = "pi" if s["slot"].startswith("pi") else "claude"
        command = LAUNCH.format(agent=agent, user=USER, slot=s["slot"], start="" if kind == "triage" else START,
                                cmd=CMD[agent], repo=it.repo, n=linked[it.key].number if it.pr else it.number,
                                m=it.number)
        groups.append([{**ctx, "do": "comment", "body": body},
                       {**ctx, "do": "launch", "host": s["host"], "pane": pane, "command": command},
                       *([{**ctx, "do": "label", "label": RUNNING}, {**ctx, "do": "unlabel", "label": READY}]
                         if kind == "implement" else [])])
    return groups


def apply(step: dict[str, Any]) -> None:
    repo, _, number = step["item"].rpartition("#")
    issue = f"repos/{repo}/issues/{number}"
    machine = ["herdr", "--machine", step.get("host", "")]
    if step["do"] == "reap":
        run([*machine, "pane", "run", step["pane"], "/exit"])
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
    p.add_argument("--now", type=datetime.fromisoformat, default=None, help="ISO time, for tests")
    a = p.parse_args()
    now = a.now or datetime.now().astimezone()
    rc = 0
    try:
        with open(a.slots, encoding="utf-8") as f:
            slots: list[dict[str, Any]] = json.load(f)
        names = sorted({str(s["host"]) for s in slots})
        items = [it for repo in a.repo for it in read(repo)]
    except (OSError, ValueError, KeyError, TypeError, Failed) as e:
        log(f"{e}; pass stopped")
        return 1
    hosts: dict[str, Host] = {}
    for name in names:
        try:
            hosts[name] = read_host(name)
        except Failed as e:
            log(f"{e}; {name}'s slots skipped")
            rc = 1
    count, limit = wip(a.wip_file, now), 1 if is_night(now, a.night) else 2
    limited = count is None or count >= limit
    if limited:
        log(f"WIP {'unknown' if count is None else count} of {limit}: implement and fix skipped this tick")
    for steps in plan(slots, hosts, items, limited):
        if a.apply and time.monotonic() - started > DEADLINE:
            log(f"past the {DEADLINE} s deadline, the remaining claims skipped")
            return 1
        for step in steps:
            print(json.dumps(step, sort_keys=True), flush=True)
            if a.apply:
                try:
                    apply(step)
                except Failed as e:
                    log(f"{e}; {step['item']}'s {step.get('job', 'reap')} skipped")
                    rc = 1
                    break
    return rc


if __name__ == "__main__":
    sys.exit(main())
