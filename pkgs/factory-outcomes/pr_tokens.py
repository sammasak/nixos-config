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
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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
           deadline: float, kept: pathlib.Path, now: float, priced: frozenset[tuple[str, str]] = frozenset()) -> bool:
    whole = True
    listed = {(repo, pr) for repo, pr, _, _ in prs}
    repos = {repo for repo, _ in listed}
    loaded = load(kept)
    rows = {key: row for key, row in loaded.items() if key[0] not in repos or key in listed}
    changed = len(rows) < len(loaded)
    seen = Counter(s for _, _, _, ss in prs for s in ss)
    for repo, pr, merged, ss in prs:
        if (repo, pr) in priced:
            continue
        if not ss:
            add("factory_pr_tokens_unknown", 1, repo=repo, pr=pr)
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


CLAIM = re.compile(r"Slot: ([a-z0-9][a-z0-9-]*)-([a-z][a-z0-9]*)\nJob: (triage|implement|review|fix)")
HARNESS = {"claude-code": "claude"}
ROLES_EVERY = 900


@dataclass(frozen=True)
class Job:
    host: str
    worker: str
    role: str
    start: float
    end: float

    @property
    def slot(self) -> str:
        return f"{self.host}-{self.worker}"


@dataclass(frozen=True)
class Task:
    repo: str
    item: str
    pr: str
    outcome: str
    end: float
    jobs: tuple[Job, ...]


def ended(body: str, slot: str) -> bool:
    lines = body.strip().splitlines()
    return bool(lines) and (lines[0].strip() in (f"Freed: {slot}", f"Timeout: {slot}")
                            or (lines[0].startswith("Done:") and lines[-1].strip() == f"-- {slot}"))


def claimer(body: str) -> str | None:
    m = CLAIM.fullmatch(body.strip())
    return f"{m[1]}-{m[2]}" if m else None


def jobs(said: list[tuple[float, str]], until: float) -> tuple[Job, ...]:
    said = sorted(said)
    found = []
    for i, (at, body) in enumerate(said):
        m = CLAIM.fullmatch(body.strip())
        if m is None or at >= until:
            continue
        slot = f"{m[1]}-{m[2]}"
        end = min([t for t, b in said[i + 1:] if ended(b, slot) or claimer(b) == slot] + [until])
        found.append(Job(m[1], m[2], m[3], at, end))
    return tuple(found)


def task_logql(field: str, job: Job) -> str:
    return ('sum by (attributes_model, service_name) (sum_over_time({observer="harness",event_name="api_request",'
            f'host_name="{job.host}"}} | json | attributes_worker="{job.worker}" | unwrap attributes_{field}'
            f' | __error__="" [{max(1, int(job.end - job.start + 0.999))}s]))')


def roles_logql(field: str) -> str:
    return ('sum by (host_name, attributes_model, attributes_worker) (sum_over_time({observer="harness",'
            f'event_name="api_request"}} | json | unwrap attributes_{field} | __error__="" [1d]))')


class Spent(Exception):
    pass


def ask(loki: str, query: str, at: float, deadline: float) -> list[dict[str, Any]]:
    left = deadline - time.monotonic()
    if left <= 0:
        raise Spent
    q = urllib.parse.urlencode({"query": query, "time": f"{at:.0f}"})
    with urllib.request.urlopen(f"{loki}/loki/api/v1/query?{q}", timeout=min(20.0, left)) as r:
        rows: list[dict[str, Any]] = json.load(r)["data"]["result"]
    return [{"metric": row["metric"], "value": float(row["value"][1])} for row in rows]


Row = tuple[str, str, str, str, str, float]


def job_usage(loki: str, job: Job, deadline: float) -> list[Row] | None:
    got: dict[tuple[str, str], dict[str, float]] = {}
    for kind, field in FIELDS.items():
        for row in ask(loki, task_logql(field, job), job.end, deadline):
            m = row["metric"]
            key = (m.get("attributes_model") or "unknown", HARNESS.get(m.get("service_name", ""), "unknown"))
            got.setdefault(key, {})[kind] = row["value"]
    if not got or any(len(kinds) < len(FIELDS) for kinds in got.values()):
        return None
    return [(job.role, job.slot, model, harness, kind, v) for (model, harness), kinds in sorted(got.items())
            for kind, v in kinds.items()]


def kept_rows(rows: list[Any]) -> list[Row] | None:
    try:
        return [(str(a), str(b), str(c), str(d), str(e), float(f)) for a, b, c, d, e, f in rows]
    except (TypeError, ValueError):
        return None


def stamp(at: str | None) -> float:
    return datetime.fromisoformat(at).timestamp() if at else float("inf")


def tasks(repo: str, nodes: list[dict[str, Any]], key: Callable[[str, dict[str, Any]], str]) -> list[Task]:
    """The merged and closed PRs of `nodes`, each with the slot jobs claimed on it and, for its closing issue's
    claims, on the earliest PR of that issue still open at the claim."""
    by_item: dict[str, list[dict[str, Any]]] = {}
    for n in nodes:
        by_item.setdefault(key(repo, n), []).append(n)
    found = []
    for n in nodes:
        if n.get("state") not in ("MERGED", "CLOSED"):
            continue
        item = key(repo, n)
        end = stamp(n.get("mergedAt") or n.get("closedAt"))
        siblings = by_item[item]

        def mine(at: float, me: dict[str, Any] = n, siblings: list[dict[str, Any]] = siblings) -> bool:
            live = [s for s in siblings if stamp(s.get("mergedAt") or s.get("closedAt")) > at]
            return bool(live) and min(live, key=lambda s: stamp(s.get("createdAt")))["number"] == me["number"]

        refs = (n.get("closingIssuesReferences") or {}).get("nodes") or []
        on_issue = [(stamp(c.get("createdAt")), c.get("body") or "")
                    for c in ((refs[0].get("comments") or {}).get("nodes") or [] if refs else [])]
        on_pr = [(stamp(c.get("createdAt")), c.get("body") or "") for c in (n.get("comments") or {}).get("nodes") or []]
        claimed = jobs(on_issue + on_pr, end)
        issue_claims = {(j.slot, j.start) for j in jobs(on_issue, end)}
        kept = tuple(j for j in claimed if (j.slot, j.start) not in issue_claims or mine(j.start))
        found.append(Task(repo, item, str(n["number"]), "merged" if n.get("mergedAt") else "closed", end, kept))
    return found


def put_task(add: Callable[..., None], t: Task, rows: list[Row]) -> None:
    sums: dict[tuple[str, ...], float] = {}
    for role, slot, model, harness, kind, v in rows:
        k = (role, slot, model, harness, kind)
        sums[k] = sums.get(k, 0.0) + v
    for (role, slot, model, harness, kind), v in sorted(sums.items()):
        labels = {"repo": t.repo, "item": t.item, "pr": t.pr, "role": role, "model": model, "harness": harness,
                  "slot": slot, "outcome": t.outcome}
        if kind == "cost":
            add("factory_task_cost_usd", v, **labels)
        else:
            add("factory_task_tokens", v, **labels, type=kind)


def export_tasks(add: Callable[..., None], loki: str, tasks: list[Task], deadline: float, kept: pathlib.Path,
                 now: float) -> tuple[bool, set[tuple[str, str]]]:
    """Each task's jobs summed from their slot's api_request events in the job's window; returns whether Loki answered
    and the merged PRs whose factory_pr_* this wrote from their jobs."""
    whole = True
    state = read(kept)
    held = state.get("tasks")
    old: dict[str, Any] = held if isinstance(held, dict) else {}
    listed = {f"{t.repo}\t{t.pr}" for t in tasks}
    repos = {t.repo for t in tasks}
    rows_kept = {k: v for k, v in old.items() if k.split("\t")[0] not in repos or k in listed}
    written: set[tuple[str, str]] = set()
    spent = False
    for t in tasks:
        if not t.jobs:
            continue
        add("factory_task_rounds", len(t.jobs), repo=t.repo, item=t.item, pr=t.pr)
        key = f"{t.repo}\t{t.pr}"
        found = rows_kept.get(key)
        entry: dict[str, Any] = found if isinstance(found, dict) else {}
        if entry.get("jobs") != len(t.jobs) or entry.get("outcome") != t.outcome:
            entry = {}
        rows = kept_rows(entry["rows"]) if isinstance(entry.get("rows"), list) else None
        if rows is None and not spent and not (isinstance(entry.get("tried"), (int, float))
                                               and now - entry["tried"] < RETRY):
            rows = []
            try:
                for job in t.jobs:
                    got = job_usage(loki, job, deadline)
                    if got is None:
                        rows = None
                        break
                    rows += got
            except Spent:
                rows = None
                spent = True
            except FAILED as e:
                print(f"factory-outcomes: loki tasks {t.repo}#{t.pr}: {e}", file=sys.stderr)
                whole = False
                rows = None
            if now - t.end > SETTLE and not spent:
                rows_kept[key] = {"jobs": len(t.jobs), "outcome": t.outcome} | (
                    {"rows": rows} if rows is not None else {"tried": now})
        add("factory_task_tokens_unknown", 1 if rows is None else 0, repo=t.repo, item=t.item, pr=t.pr)
        if rows is not None:
            put_task(add, t, rows)
        if t.outcome != "merged":
            continue
        written.add((t.repo, t.pr))
        add("factory_pr_tokens_unknown", 1 if rows is None else 0, repo=t.repo, pr=t.pr)
        if rows is not None:
            for kind in FIELDS:
                put(add, t.repo, t.pr, kind, sum(r[5] for r in rows if r[4] == kind))
    keep(kept, {"tasks": rows_kept})
    return whole, written


def keep(kept: pathlib.Path, data: dict[str, Any]) -> None:
    try:
        tmp = kept.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True))
        tmp.replace(kept)
    except OSError as e:
        print(f"factory-outcomes: cannot keep {kept}: {e}", file=sys.stderr)


def read(kept: pathlib.Path) -> dict[str, Any]:
    try:
        data = json.loads(kept.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def export_roles(add: Callable[..., None], loki: str, kept: pathlib.Path, deadline: float, now: float) -> bool:
    """Every harness session's last 24 h by role (coordinator, pane, slot), host and model, read every 15 min."""
    whole = True
    before = read(kept)
    got: dict[str, Any] | None = before
    if not (isinstance(before.get("at"), (int, float)) and now - before["at"] < ROLES_EVERY
            and isinstance(before.get("rows"), list)):
        try:
            rows = []
            for kind, field in FIELDS.items():
                for row in ask(loki, roles_logql(field), now, deadline):
                    m = row["metric"]
                    w = m.get("attributes_worker") or ""
                    role = "coordinator" if w == "coordinator" else "pane" if not w else "slot"
                    rows.append([role, m.get("host_name") or "unknown", m.get("attributes_model") or "unknown", kind,
                                 row["value"]])
            got = {"at": now, "rows": rows}
        except Spent:
            got = None
        except FAILED as e:
            print(f"factory-outcomes: loki roles: {e}", file=sys.stderr)
            whole, got = False, None
    if got is None:
        return whole
    sums: dict[tuple[str, str, str, str], float] = {}
    try:
        for role, host, model, kind, v in got["rows"]:
            k = (str(role), str(host), str(model), str(kind))
            sums[k] = sums.get(k, 0.0) + float(v)
    except (TypeError, ValueError):
        return False
    if got is not before:
        keep(kept, got)
    for (role, host, model, kind), v in sorted(sums.items()):
        if kind == "cost":
            add("factory_role_cost_usd_24h", v, role=role, host=host, model=model)
        else:
            add("factory_role_tokens_24h", v, role=role, host=host, model=model, type=kind)
    return whole
