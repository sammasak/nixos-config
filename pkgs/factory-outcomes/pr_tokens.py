"""Tokens and cost per merged pull request (nixos-config#1688): each whole `Session: <id>` line of a merged PR's body,
summed over that session.id's api_request events in Loki in the window ending at the PR's merge, the agent-harness
dashboard's panel 22 query by session. A PR whose sessions do not all answer a type has no series for that type and
factory_pr_tokens_unknown 1. A session on more than one of the merged PRs is not a per-PR reading (a lane inherits
its coordinator's session id, #1856): those PRs are unknown, with no number and no query."""

from __future__ import annotations

import http.client
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable

SESSION = re.compile(r"^Session:[ \t]*([0-9a-f][0-9a-f-]{7,63})[ \t\r]*$", re.MULTILINE)
FIELDS = {"input": "input_tokens", "output": "output_tokens", "cache_read": "cache_read_tokens",
          "cache_creation": "cache_creation_tokens", "cost": "cost_usd"}
FAILED = (OSError, ValueError, KeyError, TypeError, http.client.HTTPException)
SETTLE = 900
RETRY = 3600


def sessions(body: str | None) -> list[str]:
    return sorted(set(SESSION.findall(body or "")))


def logql(field: str, ids: list[str], days: int) -> str:
    alt = "|".join(ids)
    return ('sum by (attributes_session_id) (sum_over_time({observer="harness",event_name="api_request"}'
            f' |~ "{alt}" | json | attributes_session_id=~"{alt}" | unwrap attributes_{field} | __error__=""'
            f' [{days}d]))')


def usage(loki: str, ids: list[str], days: int, at: float, deadline: float) -> dict[str, dict[str, float]]:
    got: dict[str, dict[str, float]] = {}
    for kind, field in FIELDS.items():
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("run budget spent")
        query = urllib.parse.urlencode({"query": logql(field, ids, days), "time": f"{at:.0f}"})
        with urllib.request.urlopen(f"{loki}/loki/api/v1/query?{query}", timeout=min(20.0, left)) as r:
            data = json.load(r)
        for row in data["data"]["result"]:
            got.setdefault(row["metric"]["attributes_session_id"], {})[kind] = float(row["value"][1])
    return got


def text(v: float) -> str:
    return str(int(v)) if v.is_integer() else str(v)


def number(v: str) -> bool:
    try:
        float(v)
    except ValueError:
        return False
    return True


def load(kept: pathlib.Path) -> dict[tuple[str, str], list[str]]:
    try:
        lines = kept.read_text().splitlines()
    except FileNotFoundError:
        return {}
    rows = [line.split() for line in lines]
    return {(r[0], r[1]): r[2:] for r in rows if len(r) > 2 and all(map(number, r[3 if r[2] == "tried" else 2:]))
            and len(r) == (4 if r[2] == "tried" else 2 + len(FIELDS))}


def export(add: Callable[..., None], loki: str, prs: list[tuple[str, str, float, list[str]]], days: int,
           deadline: float, kept: pathlib.Path, now: float) -> bool:
    whole = True
    listed = {(repo, pr) for repo, pr, _, _ in prs}
    repos = {repo for repo, _ in listed}
    loaded = load(kept)
    rows = {key: row for key, row in loaded.items() if key[0] not in repos or key in listed}
    changed = len(rows) < len(loaded)
    seen = Counter(s for _, _, _, ss in prs for s in ss)
    for repo, pr, merged, ss in prs:
        if not ss:
            continue
        if any(seen[s] > 1 for s in ss):
            add("factory_pr_tokens_unknown", 1, repo=repo, pr=pr)
            continue
        row = rows.get((repo, pr), [])
        if len(row) == len(FIELDS):
            for kind, value in zip(FIELDS, row, strict=True):
                put(add, repo, pr, kind, float(value))
            add("factory_pr_tokens_unknown", 0, repo=repo, pr=pr)
            continue
        if row[:1] == ["tried"] and now - float(row[1]) < RETRY:
            add("factory_pr_tokens_unknown", 1, repo=repo, pr=pr)
            continue
        try:
            found = usage(loki, ss, days, merged, deadline)
        except FAILED as e:
            print(f"factory-outcomes: loki {repo}#{pr}: {e}", file=sys.stderr)
            whole = False
            found = {}
        totals: dict[str, float] = {}
        for kind in FIELDS:
            got = [found[s][kind] for s in ss if kind in found.get(s, {})]
            if len(got) == len(ss):
                totals[kind] = sum(got)
        for kind, total in totals.items():
            put(add, repo, pr, kind, total)
        known = len(totals) == len(FIELDS)
        add("factory_pr_tokens_unknown", 0 if known else 1, repo=repo, pr=pr)
        if now - merged > SETTLE:
            rows[repo, pr] = [text(totals[kind]) for kind in FIELDS] if known else ["tried", f"{now:.0f}"]
            changed = True
    if changed:
        tmp = kept.with_suffix(".tmp")
        try:
            tmp.write_text("".join(f"{r} {p} {' '.join(vs)}\n" for (r, p), vs in rows.items()))
            tmp.replace(kept)
        except OSError as e:
            print(f"factory-outcomes: cannot keep {kept}: {e}", file=sys.stderr)
    return whole


def put(add: Callable[..., None], repo: str, pr: str, kind: str, value: float) -> None:
    if kind == "cost":
        add("factory_pr_cost_usd", value, repo=repo, pr=pr)
    else:
        add("factory_pr_tokens", value, repo=repo, pr=pr, type=kind)
