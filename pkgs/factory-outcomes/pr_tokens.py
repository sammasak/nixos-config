"""Tokens and cost per merged pull request (nixos-config#1688): each whole `Session: <id>` line of a merged PR's body,
summed over that session.id's api_request events in Loki in the window ending at the PR's merge, the agent-harness
dashboard's panel 22 query by session. A PR whose sessions do not all answer a type has no series for that type and
factory_pr_tokens_unknown 1."""

from __future__ import annotations

import http.client
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable

SESSION = re.compile(r"^Session:[ \t]*([0-9a-f][0-9a-f-]{7,63})[ \t]*$", re.MULTILINE)
FIELDS = {"input": "input_tokens", "output": "output_tokens", "cache_read": "cache_read_tokens",
          "cache_creation": "cache_creation_tokens", "cost": "cost_usd"}
FAILED = (OSError, ValueError, KeyError, TypeError, http.client.HTTPException)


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
        with urllib.request.urlopen(f"{loki}/loki/api/v1/query?{query}", timeout=min(10.0, left)) as r:
            data = json.load(r)
        for row in data["data"]["result"]:
            got.setdefault(row["metric"]["attributes_session_id"], {})[kind] = float(row["value"][1])
    return got


def export(add: Callable[..., None], loki: str, prs: list[tuple[str, str, float, list[str]]], days: int,
           deadline: float) -> bool:
    whole = True
    for repo, pr, merged, ss in prs:
        if not ss:
            continue
        try:
            found = usage(loki, ss, days, merged, deadline)
        except FAILED as e:
            print(f"factory-outcomes: loki {repo}#{pr}: {e}", file=sys.stderr)
            whole = False
            found = {}
        known = True
        for kind in FIELDS:
            values = [found.get(s, {}).get(kind) for s in ss]
            if None in values:
                known = False
            elif kind == "cost":
                add("factory_pr_cost_usd", sum(values), repo=repo, pr=pr)
            else:
                add("factory_pr_tokens", sum(values), repo=repo, pr=pr, type=kind)
        add("factory_pr_tokens_unknown", 0 if known else 1, repo=repo, pr=pr)
    return whole
