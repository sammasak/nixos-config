#!/usr/bin/env python3
"""One pass of the label-driven picker (#1688): reap the slots whose worker posted `Done:`, then claim the oldest
triage, ready, review or fix item for each free slot and prompt the slot's Herdr pane. Dry run unless --apply."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

AUTHOR = "sammasak"
USER = "lukas"
KINDS = ("triage", "fix", "review", "ready")
LIMITED = {"fix", "ready"}
REASONS = {"epic", "question", "needs-owner", "needs-decision", "blocked", "tracking"}
POOL = "agent:pool-"
RUNNING = "agent:pool-running"
READY = "agent:pool-ready"
NEXT: dict[str, str | None] = {"ready": READY, "hold": "agent:pool-hold", "parked": "agent:pool-parked",
                               "none": None, "review": None}
WIP_LIMIT = 2
ROUNDS = 3
FRESH = timedelta(minutes=20)
AWAITING = "factory_pr_awaiting_live_timestamp_seconds"
LAST_RUN = "factory_outcomes_last_run_timestamp_seconds"
GRADE = re.compile(r"^Grade: (\d+)/10 \(head ([0-9a-f]{7,40})", re.MULTILINE)
NEXT_LINE = re.compile(r"^Next: (\S+)\s*$", re.MULTILINE)
CLAIM = re.compile(r"Slot: (\S+)")
HHMM = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
SAMPLE = re.compile(r"([A-Za-z_:][A-Za-z0-9_:]*)(?:\{(.*)\})?\s+(\S+)(?:\s+-?\d+)?")
LABELS = re.compile(r'\s*(?:[A-Za-z_]\w*="(?:[^"\\]|\\.)*"\s*(?:,\s*|$))*')
LABEL = re.compile(r'([A-Za-z_]\w*)="((?:[^"\\]|\\.)*)"')


class Failed(Exception):
    pass


@dataclass
class Item:
    repo: str
    number: int
    created: str
    user: str
    labels: set[str]
    pr: bool
    ref: str = ""
    sha: str = ""
    comments: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.repo}#{self.number}"


def log(msg: str) -> None:
    print(f"factory-pick: {msg}", file=sys.stderr)


def run(argv: list[str]) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{' '.join(argv[:6])}: {e}") from e
    if done.returncode != 0:
        raise Failed(f"{' '.join(argv[:6])} exited {done.returncode}: {done.stderr.strip()[:200]}")
    return done.stdout


def parse(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as e:
        raise Failed(f"{what}: unparsable JSON ({e})") from e


def gh_list(path: str) -> list[dict[str, Any]]:
    text, at = run(["gh", "api", "--paginate", path]), 0
    items: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    while (at := len(text) - len(text[at:].lstrip())) < len(text):
        try:
            page, at = decoder.raw_decode(text, at)
        except ValueError as e:
            raise Failed(f"gh api {path}: unparsable page ({e})") from e
        if not isinstance(page, list) or not all(isinstance(i, dict) for i in page):
            raise Failed(f"gh api {path}: a page is not a list of objects")
        items += page
    return items


def first_line(comment: dict[str, Any]) -> str:
    return str(comment.get("body") or "").split("\n", 1)[0].rstrip()


def last_claim(item: Item) -> tuple[str, int] | None:
    for i in range(len(item.comments) - 1, -1, -1):
        m = CLAIM.fullmatch(first_line(item.comments[i]))
        if m:
            return m.group(1), i
    return None


def grades(item: Item) -> tuple[list[int], int]:
    on_head: list[int] = []
    total = 0
    for c in item.comments:
        found = GRADE.findall(str(c.get("body") or ""))
        total += bool(found)
        mine = [int(g) for g, head in found if item.sha.startswith(head)]
        on_head += mine[-1:]
    return on_head, total


def in_window(slot: dict[str, Any], now: datetime) -> bool:
    window = slot.get("window")
    if window is None:
        return True
    local = now.astimezone()
    hm = local.strftime("%H:%M")
    return local.weekday() in window["days"] and window["start"] <= hm < window["end"]


def load_slots(path: str) -> list[dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            slots: list[dict[str, Any]] = json.load(f)
    except (OSError, ValueError) as e:
        raise Failed(f"slots {path}: {e}") from e
    for s in slots if isinstance(slots, list) else [None]:
        window = s.get("window") if isinstance(s, dict) else None
        ok = (isinstance(s, dict) and isinstance(s.get("host"), str) and isinstance(s.get("slot"), str)
              and isinstance(s.get("kinds"), list) and set(s["kinds"]) <= set(KINDS)
              and (window is None or (isinstance(window, dict) and isinstance(window.get("days"), list)
                                      and set(window["days"]) <= set(range(7))
                                      and all(HHMM.fullmatch(str(window.get(k))) for k in ("start", "end")))))
        if not ok:
            raise Failed(f"slots {path}: {json.dumps(s)} is not {{host, slot, kinds ⊆ {list(KINDS)}, window}}")
    return slots


def wip(path: str, now: datetime) -> int | None:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        log(f"WIP file {path}: {e}")
        return None
    pairs: set[tuple[str | None, str | None]] = set()
    last: float | None = None
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        m = SAMPLE.fullmatch(line.strip())
        if not m or not LABELS.fullmatch(m.group(2) or ""):
            log(f"WIP file {path}: unparsable line {line[:120]!r}")
            return None
        try:
            value = float(m.group(3))
        except ValueError:
            log(f"WIP file {path}: unparsable value in {line[:120]!r}")
            return None
        labels = dict(LABEL.findall(m.group(2) or ""))
        if m.group(1) == AWAITING and labels.get("host"):
            pairs.add((labels.get("repo"), labels.get("pr")))
        elif m.group(1) == LAST_RUN:
            last = value
    if last is None or abs(now.timestamp() - last) > FRESH.total_seconds():
        log(f"WIP file {path}: last run {last} is not within {FRESH} of now")
        return None
    return len(pairs)


def panes(host: str) -> dict[str, list[str]]:
    listed = parse(run(["herdr", "--machine", host, "pane", "list"]), f"herdr {host} pane list")
    try:
        ids = [str(p["pane_id"]) for p in listed["result"]["panes"]]
    except (KeyError, TypeError) as e:
        raise Failed(f"herdr {host} pane list: no result.panes[].pane_id ({e})") from e
    slots: dict[str, list[str]] = {}
    for pane in ids:
        info = parse(run(["herdr", "--machine", host, "pane", "process-info", "--pane", pane]),
                     f"herdr {host} process-info {pane}")
        try:
            procs = info["result"]["process_info"]["foreground_processes"]
            for proc in procs:
                argv = [str(a) for a in proc.get("argv") or []]
                if "machinectl" in (proc.get("name"), os.path.basename(argv[0]) if argv else "") and "shell" in argv:
                    for a in argv:
                        if a.startswith(f"{USER}@"):
                            slots.setdefault(a.removeprefix(f"{USER}@"), []).append(pane)
        except (KeyError, TypeError, AttributeError) as e:
            raise Failed(f"herdr {host} process-info {pane}: no foreground_processes ({e})") from e
    return slots


def read(repos: list[str]) -> list[Item]:
    items: list[Item] = []
    for repo in repos:
        def item(raw: dict[str, Any], pr: bool, repo: str = repo) -> Item:
            try:
                head = raw.get("head") or {}
                return Item(repo, int(raw["number"]), str(raw["created_at"]), str((raw.get("user") or {}).get("login")),
                            {str(lb["name"]) for lb in raw.get("labels") or []}, pr, str(head.get("ref") or ""),
                            str(head.get("sha") or ""))
            except (KeyError, TypeError, ValueError) as e:
                raise Failed(f"{repo}: an item without number, created_at or labels ({e})") from e

        items += [item(i, False) for i in gh_list(f"repos/{repo}/issues?state=open&per_page=100")
                  if "pull_request" not in i]
        items += [item(p, True) for p in gh_list(f"repos/{repo}/pulls?state=open&per_page=100")]
    items = [it for it in items if it.user == AUTHOR]
    for it in items:
        if RUNNING in it.labels or (it.pr and it.ref.startswith("pool/")):
            it.comments = sorted(gh_list(f"repos/{it.repo}/issues/{it.number}/comments?per_page=100"),
                                 key=lambda c: (str(c.get("created_at")), int(c.get("id") or 0)))
    return items


def candidates(items: list[Item]) -> list[tuple[str, Item]]:
    out: list[tuple[str, Item]] = []
    for it in items:
        if RUNNING in it.labels:
            continue
        if not it.pr and not any(lb.startswith(POOL) for lb in it.labels) and not it.labels & REASONS:
            out.append(("triage", it))
        elif not it.pr and READY in it.labels:
            out.append(("ready", it))
        elif it.pr and it.ref.startswith("pool/"):
            on_head, total = grades(it)
            if not on_head:
                out.append(("review", it))
            elif on_head[-1] < 9 and total < ROUNDS:
                out.append(("fix", it))
    return sorted(out, key=lambda c: (c[1].created, c[1].repo, c[1].number))


def plan(slots: list[dict[str, Any]], items: list[Item], limited: bool, now: datetime) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    busy: set[str] = set()
    for it in items:
        if RUNNING not in it.labels:
            continue
        claim = last_claim(it)
        if claim is None:
            log(f"{it.key} is {RUNNING} with no Slot: claim, left alone")
            continue
        sid, at = claim
        done = [c for c in it.comments[at + 1:] if first_line(c) == f"Done: {sid}"]
        if not done:
            busy.add(sid)
            continue
        nxt = NEXT_LINE.search(str(done[-1].get("body") or ""))
        if not nxt or nxt.group(1) not in NEXT:
            log(f"{it.key}: Done: {sid} names {'no Next:' if not nxt else 'Next: ' + nxt.group(1)}, left {RUNNING}")
            continue
        add = NEXT[nxt.group(1)]
        ctx = {"slot": sid, "job": "reap", "item": it.key}
        steps.append({**ctx, "do": "unlabel", "label": RUNNING})
        steps += [{**ctx, "do": "label", "label": add}] if add else []
    pool = candidates(items)
    taken: set[str] = set()
    found: dict[str, dict[str, list[str]]] = {}
    for s in slots:
        sid = f"{s['host']}-{s['slot']}"
        if sid in busy:
            continue
        if not in_window(s, now):
            log(f"{sid}: outside its window, skipped")
            continue
        kinds = set(s["kinds"]) - (LIMITED if limited else set())
        pick = next(((k, it) for k, it in pool if k in kinds and it.key not in taken
                     and (k != "review" or (last_claim(it) or ("",))[0] != sid)), None)
        if pick is None:
            continue
        if s["host"] not in found:
            found[s["host"]] = panes(s["host"])
        on = found[s["host"]].get(s["slot"], [])
        if len(on) != 1:
            log(f"{sid}: {len(on)} panes run machinectl shell {USER}@{s['slot']}, skipped")
            continue
        kind, it = pick
        taken.add(it.key)
        ctx = {"slot": sid, "job": kind, "item": it.key}
        steps += [{**ctx, "do": "unlabel", "label": lb} for lb in sorted(it.labels) if lb.startswith(POOL)]
        steps += [{**ctx, "do": "label", "label": RUNNING},
                  {**ctx, "do": "comment", "body": f"Slot: {sid}\nJob: {kind}"},
                  {**ctx, "do": "send-text", "host": s["host"], "pane": on[0], "text": f"work on {it.key}"},
                  {**ctx, "do": "send-keys", "host": s["host"], "pane": on[0], "keys": "enter"}]
    return steps


def apply(step: dict[str, Any]) -> None:
    repo, _, number = step["item"].rpartition("#")
    issue = f"repos/{repo}/issues/{number}"
    if step["do"] in ("send-text", "send-keys"):
        run(["herdr", "--machine", step["host"], "pane", step["do"], step["pane"], step.get("text") or step["keys"]])
    elif step["do"] == "unlabel":
        run(["gh", "api", "-X", "DELETE", f"{issue}/labels/" + urllib.parse.quote(step["label"], safe="")])
    elif step["do"] == "label":
        run(["gh", "api", "-X", "POST", f"{issue}/labels", "-f", f"labels[]={step['label']}"])
    else:
        run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", f"body={step['body']}"])


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="apply", action="store_false", help="print the planned steps (the default)")
    mode.add_argument("--apply", action="store_true", help="perform them")
    p.set_defaults(apply=False)
    p.add_argument("--repo", action="append", required=True, help="owner/name, repeatable")
    p.add_argument("--slots", required=True, help="JSON list of {host, slot, kinds, window}")
    p.add_argument("--wip-file", required=True, help="factory-outcomes' factory.prom")
    p.add_argument("--now", type=datetime.fromisoformat, default=None, help="ISO time, for tests")
    a = p.parse_args()
    now = a.now or datetime.now().astimezone()
    try:
        slots = load_slots(a.slots)
        items = read(a.repo)
        count = wip(a.wip_file, now)
        limited = count is None or count >= WIP_LIMIT
        if limited:
            log(f"WIP {'unknown' if count is None else count}: fix and ready skipped this tick")
        steps = plan(slots, items, limited, now)
        for step in steps:
            print(json.dumps(step, sort_keys=True), flush=True)
            if a.apply:
                apply(step)
    except Failed as e:
        log(f"{e}; pass stopped")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
