"""Tokens and cost per merged pull request (nixos-config#1688): each whole `Session: <id>` line of a merged PR's body,
summed over that session.id's api_request events in Loki, the agent-harness dashboard's panel 22 query by session."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable

SESSION = re.compile(r"^Session:[ \t]*([0-9a-f][0-9a-f-]{7,63})[ \t]*$", re.MULTILINE)
FIELDS = {"input": "input_tokens", "output": "output_tokens", "cache_read": "cache_read_tokens",
          "cache_creation": "cache_creation_tokens", "cost": "cost_usd"}


def sessions(body: str | None) -> list[str]:
    return sorted(set(SESSION.findall(body or "")))


def logql(field: str, ids: list[str], days: int) -> str:
    return ('sum by (attributes_session_id) (sum_over_time({observer="harness",event_name="api_request"} | json'
            f' | attributes_session_id=~"{"|".join(ids)}" | unwrap attributes_{field} | __error__="" [{days}d]))')


def usage(loki: str, ids: list[str], days: int, now: float) -> dict[str, dict[str, float]]:
    got: dict[str, dict[str, float]] = {}
    for kind, field in FIELDS.items():
        query = urllib.parse.urlencode({"query": logql(field, ids, days), "time": f"{now:.0f}"})
        with urllib.request.urlopen(f"{loki}/loki/api/v1/query?{query}", timeout=60) as r:
            data = json.load(r)
        for row in data["data"]["result"]:
            got.setdefault(row["metric"]["attributes_session_id"], {})[kind] = float(row["value"][1])
    return got


def export(add: Callable[..., None], loki: str, prs: list[tuple[str, str, list[str]]], days: int, now: float) -> None:
    ids = sorted({s for _, _, ss in prs for s in ss})
    found = usage(loki, ids, days, now) if ids else {}
    for repo, pr, ss in prs:
        seen = [found[s] for s in ss if s in found]
        if not seen:
            continue
        for kind in FIELDS:
            total = sum(u.get(kind, 0.0) for u in seen)
            if kind == "cost":
                add("factory_pr_cost_usd", total, repo=repo, pr=pr)
            else:
                add("factory_pr_tokens", total, repo=repo, pr=pr, type=kind)
