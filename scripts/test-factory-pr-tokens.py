"""pkgs/factory-outcomes' tokens per merged PR, against a fake gh and a fake Loki: every whole `Session: <id>` line of a
merged PR's body is summed from Loki's api_request events of that session.id (panel 22's selector of the
agent-harness dashboard, by session, line filter first) in the window ending at the PR's merge into
factory_pr_tokens{repo,pr,type} and factory_pr_cost_usd{repo,pr}; a session with no events, or a type one session
lacks, gives no series for it and factory_pr_tokens_unknown 1, never a partial sum or 0; an open PR and a PR without
a Session line give nothing; a known PR's values are kept in the state dir's pr-tokens.txt, one line per PR, once it
merged more than 15 min ago, and never queried again, while an unknown one gets a `tried <time>` line and is retried
at most once an hour; each query may take 20 s, no more; rows for a listed repo's PRs no longer in the --days
window are pruned; a Loki that fails, answers garbage or hangs marks
source="loki" failed, keeps the known values and still writes the file in time; with no --loki nothing is queried.
The factory-loop skill's work prompt asks for whole Harness:, Model: and Session: lines and names each harness's
session variable, keeps the worker on pool/<repo>-<N>, the only branch it names, pushes only that branch and never
asks for a credential, and the lines it asks for, filled in for claude, pi and codex, give each PR its harness, its
model and its session's tokens, with LF or CRLF line ends (#1797).
Run: python3 scripts/test-factory-pr-tokens.py FACTORY_OUTCOMES FACTORY_LOOP_SKILL_DIR"""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gate_probe import check, finish

NOW = "2026-12-21T12:00:00Z"
S1, S2, S3, S4, S5 = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
                      "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444",
                      "55555555-5555-4555-8555-555555555555")
S6, S7, S8 = ("66666666-6666-4666-8666-666666666666", "77777777-7777-4777-8777-777777777777",
              "88888888-8888-4888-8888-888888888888")
MERGED = {201: "2026-12-21T07:00:00Z", 204: "2026-12-21T08:00:00Z", 206: "2026-12-21T09:00:00Z",
          207: "2026-12-21T10:00:00Z", 208: "2026-12-21T11:50:00Z"}
TARGETS = {"lenovo": {"node": "lenovo-21CB001PMX", "probes": ["ntfy"], "scheduled": False}}
LOKI = {S1: {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 5000, "cache_creation_tokens": 300,
             "cost_usd": 1.25},
        S2: {"input_tokens": 1, "output_tokens": 2, "cache_read_tokens": 3, "cache_creation_tokens": 4, "cost_usd": 0.5},
        S6: {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 5000, "cache_creation_tokens": 300,
             "cost_usd": 1.25},
        S8: {"input_tokens": 1, "output_tokens": 2, "cache_read_tokens": 3, "cache_creation_tokens": 4, "cost_usd": 0.5},
        S3: {"input_tokens": 7, "output_tokens": 7, "cache_read_tokens": 7, "cache_creation_tokens": 7, "cost_usd": 7},
        S5: {"input_tokens": 9, "output_tokens": 9, "cache_read_tokens": 9, "cache_creation_tokens": 9}}
OPUS = {"input_tokens": 10, "output_tokens": 20, "cache_read_tokens": 30, "cache_creation_tokens": 40, "cost_usd": 2.0}
SONNET = {"input_tokens": 1, "output_tokens": 2, "cache_read_tokens": 3, "cache_creation_tokens": 4, "cost_usd": 0.25}
SLOTS = {("acer-swift", "dev2"): {"claude-opus": OPUS, "claude-sonnet": SONNET},
         ("asus-b460m", "dev1"): {"claude-opus": OPUS},
         ("msi-ms7758", "dev3"): {"claude-opus": {k: v for k, v in OPUS.items() if k != "cost_usd"}}}
ROLES = {("lenovo-21cb001pmx", "coordinator"): OPUS, ("lenovo-21cb001pmx", ""): SONNET, ("acer-swift", "dev2"): OPUS,
         ("asus-b460m", "dev1"): OPUS}
VARIABLES = {"claude": "CLAUDE_CODE_SESSION_ID", "pi": "PI_SESSION_ID", "codex": "CODEX_THREAD_ID"}
BRIEFED = {301: ("claude", "claude-opus-5-5", "6b0e3c1a-5d2f-4e8a-9b7c-1d2e3f4a5b6c"),
           302: ("pi", "homelab/local", "019b4c7e-2f1a-7c3d-9e8f-0a1b2c3d4e5f"),
           303: ("codex", "gpt-5-codex", "019b4c80-1a2b-7c3d-8e9f-a0b1c2d3e4f5"),
           304: ("claude", "claude-opus-5-5", "6b0e3c1a-5d2f-4e8a-9b7c-1d2e3f4a5b6d")}
CRLF = 304
STAY = (r"stay on pool/<repo>-<N>, the branch worker-start prepared", r"push only that branch",
        r"never ask for a token or any other credential")
FAKE_GH = r'''
import os, pathlib, sys
sys.stdout.write(pathlib.Path(os.environ["FIXTURE"]).read_text())
'''


def pr(number, state, body):
    merged = state == "MERGED"
    at = MERGED.get(number, "2026-12-21T07:00:00Z")
    return {"number": number, "author": {"login": "sammasak"}, "state": state, "body": body, "createdAt": "2026-12-21T06:00:00Z",
            "updatedAt": at, "mergedAt": at if merged else None, "closedAt": at if merged else None, "isDraft": False, "headRefOid": "9" * 40,
            "mergeCommit": {"oid": "8" * 40} if merged else None, "closingIssuesReferences": {"nodes": []},
            "comments": {"nodes": []}, "commits": {"nodes": [{"commit": {"oid": "9" * 40}}]}}


PAGE = {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [
    pr(201, "MERGED", f"Fix it.\nSession: {S1}\nSession: {S2}\nHarness: claude\n"),
    pr(202, "MERGED", "No session here.\n"),
    pr(203, "OPEN", f"Session: {S3}\n"),
    pr(204, "MERGED", f"Session: {S4}\n"),
    pr(205, "MERGED", f"quoted: Session: {S3}\n> Session: {S3}\n"),
    pr(206, "MERGED", f"Session: {S6}\nSession: {S7}\n"),
    pr(207, "MERGED", f"Session: {S5}\n"),
    pr(208, "MERGED", f"Session: {S8}\n"),
]}}}}


class FakeLoki(BaseHTTPRequestHandler):
    queries: list[tuple[str, str]] = []
    mode = "ok"
    slow = 0.0

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        args = urllib.parse.parse_qs(url.query)
        q = args.get("query", [""])[0]
        FakeLoki.queries.append((q, args.get("time", [""])[0]))
        if FakeLoki.slow:
            time.sleep(FakeLoki.slow)
            FakeLoki.slow = 0.0
        if FakeLoki.mode == "hang":
            time.sleep(60)
            return
        if FakeLoki.mode == "garbage":
            self.wfile.write(b"garbage\r\n\r\n")
            self.close_connection = True
            return
        if FakeLoki.mode == "fail" or url.path != "/loki/api/v1/query":
            self.send_response(500)
            self.end_headers()
            return
        field = q.split("unwrap attributes_", 1)[1].split(" ", 1)[0]
        result = [{"metric": {"attributes_session_id": s}, "value": [1797000000, str(v[field])]}
                  for s, v in LOKI.items() if s in q and field in v]
        if 'attributes_worker="' in q:
            host = q.split('host_name="', 1)[1].split('"', 1)[0]
            worker = q.split('attributes_worker="', 1)[1].split('"', 1)[0]
            result = [{"metric": {"attributes_model": m, "service_name": "claude-code"}, "value": [0, str(v[field])]}
                      for m, v in SLOTS.get((host, worker), {}).items() if field in v]
        elif q.startswith("sum by (host_name"):
            result = [{"metric": {k: v for k, v in (("host_name", h), ("attributes_worker", w),
                                                    ("attributes_model", "claude-opus")) if v},
                       "value": [0, str(n[field])]} for (h, w), n in ROLES.items()]
        body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def series(text):
    rows = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, value = line.rsplit(" ", 1)
            rows[key] = float(value)
    return rows


def later(minutes):
    return datetime.fromtimestamp(datetime.fromisoformat(NOW).timestamp() + 60 * minutes).astimezone().isoformat()


def run(exe, tmp, *extra, timeout=120, now=NOW):
    out = tmp / "out" / "factory.prom"
    env = {**os.environ, "FIXTURE": str(tmp / "page.json"), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(tmp / "state"), "--deploy-dir",
                        str(tmp / "deploy"), "--clone", str(tmp / "clone.git"), "--remote", str(tmp / "none"),
                        "--owner", "sammasak", "--repos", "nixos-config", "--deploy-repo", "nixos-config",
                        "--days", "14", "--now", now, "--live-since", "2026-12-21T00:00:00Z", "--await-since", "2026-12-21T00:00:00Z",
                        "--prometheus", "http://127.0.0.1:1", "--probes", str(tmp / "probes.json"), "--slots", str(tmp / "slots.json"),
                        *extra],
                       capture_output=True, text=True, env=env, timeout=timeout)
    return r, series(out.read_text()) if out.exists() else {}


def world(tmp, page):
    for sub in ("bin", "state", "deploy", "out"):
        (tmp / sub).mkdir(parents=True)
    for name, data in (("page.json", page), ("probes.json", TARGETS), ("slots.json", [])):
        (tmp / name).write_text(json.dumps(data))
    gh = tmp / "bin" / "gh"
    gh.write_text(f"#!{sys.executable}" + FAKE_GH)
    gh.chmod(0o755)


def check_brief(exe, loki, skills, tmp):
    prompt = skills / "prompts" / "work.md"
    work = prompt.read_text() if prompt.exists() else ""
    check(all(f"{k}:" in work for k in ("Harness", "Model", "Session")) and all(v in work for v in VARIABLES.values()),
          f"the work prompt asks for whole Harness:, Model: and Session: lines and names {sorted(VARIABLES.values())}")
    branches = set(re.findall(r"pool/[^\s,.:;&]+", work))
    check(branches == {"pool/<repo>-<N>"} and all(re.search(p, work, re.IGNORECASE) for p in STAY),
          f"the work prompt keeps the worker on pool/<repo>-<N>, the branch worker-start prepared, pushes only that "
          f"branch and never asks for a credential ({sorted(branches)})")
    keys = re.findall(r"\b([A-Z][a-z]+): <[^>]+>", work)
    filled = {n: {"Author": "acer-swift-dev1", "Harness": h, "Model": m, "Session": s}
              for n, (h, m, s) in BRIEFED.items()}
    bodies = {n: "What changed.\n\n" + "".join(f"{k}: {v.get(k, k)}\n" for k in keys) for n, v in filled.items()}
    bodies[CRLF] = bodies[CRLF].replace("\n", "\r\n")
    world(tmp, {"data": {"repository": {"pullRequests": {
        "pageInfo": {"hasNextPage": False, "endCursor": None},
        "nodes": [pr(n, "MERGED", body) for n, body in bodies.items()]}}}})
    LOKI.update({s: LOKI[S2] for _, _, s in BRIEFED.values()})
    r, rows = run(exe, tmp, "--loki", loki)
    good = {n: any(k.startswith("factory_pr_merged_timestamp_seconds{")
                   and f'harness="{h}",model="{m}",pr="{n}",' in k for k in rows)
            and rows.get(f'factory_pr_tokens_unknown{{pr="{n}",repo="nixos-config"}}') == 0
            for n, (h, m, _) in BRIEFED.items()}
    check(r.returncode == 0 and all(ok for n, ok in good.items() if n != CRLF),
          f"the work prompt's {keys} lines, filled in for each harness, give its harness, model and session's tokens "
          f"(rc {r.returncode}, {good})")
    check(good[CRLF], f"the same lines with CRLF line ends give them too ({good})")


def check_tasks(exe, loki, tmp):
    def c(at, body):
        return {"author": {"login": "sammasak"}, "createdAt": at, "body": body}

    def task_pr(number, state, created, end, issue, on_pr, body=""):
        base = pr(number, state, body)
        merged = state == "MERGED"
        return base | {"createdAt": created, "updatedAt": end, "mergedAt": end if merged else None, "closedAt": end,
                       "closingIssuesReferences": {"nodes": [{"number": issue, "comments": {"nodes": ISSUE[issue]}}]},
                       "comments": {"nodes": on_pr}}

    ISSUE = {
        90: [c("2026-12-21T08:00:00Z", "Slot: acer-swift-dev2\nJob: implement"),
             c("2026-12-21T08:10:00Z", "Freed: asus-b460m-dev1"),
             c("2026-12-21T08:20:00Z", "Freed: acer-swift-dev2"),
             c("2026-12-21T09:00:00Z", "Slot: acer-swift-dev2\nJob: implement"),
             c("2026-12-21T09:10:00Z", "Done: PR #401 (head abc)\n\n-- acer-swift-dev2"),
             c("2026-12-21T09:15:00Z", "Freed: acer-swift-dev2"),
             c("2026-12-21T09:20:00Z", "> Slot: acer-swift-dev2\nJob: fix")],
        91: [c("2026-12-21T08:00:00Z", "Slot: msi-ms7758-dev3\nJob: implement"),
             c("2026-12-21T08:30:00Z", "Done: PR #402 (head abc)\n\nmsi-ms7758-dev3")],
        92: [c("2026-12-21T07:00:00Z", "Slot: acer-swift-dev9\nJob: implement"),
             c("2026-12-21T07:30:00Z", "Freed: acer-swift-dev9")],
        93: [c("2026-12-21T11:30:00Z", "Slot: asus-b460m-dev1\nJob: implement"),
             c("2026-12-21T11:40:00Z", "Timeout: asus-b460m-dev1")],
        94: [c("2026-12-21T10:00:00Z", "Slot: acer-swift-dev2\nJob: review"),
             c("2026-12-21T10:20:00Z", "Slot: acer-swift-dev2\nJob: fix"),
             c("2026-12-21T10:30:00Z", "Freed: acer-swift-dev2")]}
    nodes = [task_pr(400, "CLOSED", "2026-12-21T08:10:00Z", "2026-12-21T08:30:00Z", 90, []),
             task_pr(401, "MERGED", "2026-12-21T09:05:00Z", "2026-12-21T10:00:00Z", 90,
                     [c("2026-12-21T09:30:00Z", "Slot: asus-b460m-dev1\nJob: review"),
                      c("2026-12-21T09:40:00Z", "Timeout: asus-b460m-dev1"),
                      c("2026-12-21T10:30:00Z", "Slot: asus-b460m-dev1\nJob: review")], body=f"Session: {S1}\n"),
             task_pr(402, "MERGED", "2026-12-21T08:05:00Z", "2026-12-21T09:00:00Z", 91, []),
             task_pr(403, "MERGED", "2026-12-21T07:05:00Z", "2026-12-21T08:00:00Z", 92, []),
             task_pr(404, "MERGED", "2026-12-21T11:35:00Z", "2026-12-21T11:50:00Z", 93, []),
             task_pr(405, "MERGED", "2026-12-21T09:55:00Z", "2026-12-21T11:00:00Z", 94, []),
             pr(406, "MERGED", f"Session: {S1}\n")]
    world(tmp, {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                                         "nodes": nodes}}}})
    FakeLoki.queries.clear()
    FakeLoki.mode = "ok"
    r, rows = run(exe, tmp, "--loki", loki)

    def got_in(series, name, **want):
        return {k: v for k, v in series.items() if k.startswith(name + "{")
                and all(f'{a}="{b}"' in k for a, b in want.items())}

    def got(name, **want):
        return got_in(rows, name, **want)

    stamp = {t: f"{datetime.fromisoformat(t).timestamp():.0f}"
             for t in ("2026-12-21T07:30:00Z", "2026-12-21T08:20:00Z", "2026-12-21T09:10:00Z", "2026-12-21T09:40:00Z",
                       "2026-12-21T09:50:00Z", "2026-12-21T10:20:00Z", "2026-12-21T10:30:00Z", "2026-12-21T11:40:00Z")}
    shaped = {(q.split('host_name="')[1].split('"')[0], q.rsplit("[", 1)[1].split("]")[0], t)
              for q, t in FakeLoki.queries if 'attributes_worker="' in q}
    check(r.returncode == 0 and shaped == {("acer-swift", "1200s", stamp["2026-12-21T08:20:00Z"]),
                                           ("acer-swift", "600s", stamp["2026-12-21T09:10:00Z"]),
                                           ("asus-b460m", "600s", stamp["2026-12-21T09:40:00Z"]),
                                           ("acer-swift", "1800s", stamp["2026-12-21T07:30:00Z"]),
                                           ("asus-b460m", "600s", stamp["2026-12-21T11:40:00Z"]),
                                           ("acer-swift", "1200s", stamp["2026-12-21T10:20:00Z"]),
                                           ("acer-swift", "600s", stamp["2026-12-21T10:30:00Z"]),
                                           ("msi-ms7758", "3600s", f"{datetime.fromisoformat('2026-12-21T09:00:00Z').timestamp():.0f}")},
          f"each slot job is read from its slot's host and worker in the window from its Slot:/Job: claim to its "
          f"Freed:, Timeout: or signed Done:, else the PR's end; another slot's Freed:, an unsigned Done: and a "
          f"claim after the merge end nothing, the slot's next claim ends its job, and a quoted claim is none "
          f"(rc {r.returncode}, "
          f"{sorted(shaped)}, {r.stderr[-300:]})")
    implement = got("factory_task_cost_usd", pr="401", role="implement", slot="acer-swift-dev2")
    review = got("factory_task_cost_usd", pr="401", role="review", slot="asus-b460m-dev1")
    check(sorted(implement.values()) == [0.25, 2.0] and list(review.values()) == [2.0]
          and all('harness="claude"' in k and 'outcome="merged"' in k and 'item="nixos-config#90"' in k
                  for k in implement | review)
          and got("factory_task_tokens", pr="401", role="implement", model="claude-sonnet", type="output")
          and list(got("factory_task_tokens", pr="401", role="implement", model="claude-sonnet",
                       type="output").values()) == [2],
          f"implement and review show tokens and cost by role, model, harness and slot ({implement}, {review})")
    pr_cost = rows.get('factory_pr_cost_usd{pr="401",repo="nixos-config"}')
    tasks_cost = sum(got("factory_task_cost_usd", pr="401").values())
    check(pr_cost == tasks_cost == 4.25 and rows.get('factory_pr_tokens_unknown{pr="401",repo="nixos-config"}') == 0
          and rows.get('factory_pr_tokens{pr="401",repo="nixos-config",type="output"}') == 20 + 2 + 20
          and rows.get('factory_task_rounds{item="nixos-config#90",pr="401",repo="nixos-config"}') == 2,
          f"a PR with slot jobs is priced as the sum of its jobs, not its Session: line, and counts its rounds "
          f"(pr {pr_cost}, tasks {tasks_cost})")
    closed = got("factory_task_cost_usd", pr="400")
    check(sorted(closed.values()) == [0.25, 2.0] and all('outcome="closed"' in k for k in closed)
          and 'factory_pr_cost_usd{pr="400",repo="nixos-config"}' not in rows,
          f"an issue claim belongs to the earliest PR of the issue still open at the claim: a closed PR keeps its "
          f"own job as outcome closed and gets no PR cost ({closed})")
    check(not got("factory_task_cost_usd", pr="402") and not got("factory_pr_cost_usd", pr="402")
          and rows.get('factory_pr_tokens_unknown{pr="402",repo="nixos-config"}') == 1
          and rows.get('factory_task_tokens_unknown{item="nixos-config#91",pr="402",repo="nixos-config"}') == 1,
          "a job whose slot lacks a type (here cost) is unknown: no task or PR number, unknown 1")
    check(not got("factory_task_cost_usd", pr="403") and not got("factory_task_tokens", pr="403")
          and not got("factory_pr_cost_usd", pr="403") and not got("factory_pr_tokens", pr="403")
          and rows.get('factory_pr_tokens_unknown{pr="403",repo="nixos-config"}') == 1
          and rows.get('factory_task_tokens_unknown{item="nixos-config#92",pr="403",repo="nixos-config"}') == 1,
          "a job whose slot has no events at all is unknown, never 0")
    check(rows.get('factory_pr_tokens_unknown{pr="406",repo="nixos-config"}') == 1
          and 'factory_pr_cost_usd{pr="406",repo="nixos-config"}' not in rows,
          "a Session: line shared with a PR priced from its jobs is still a shared session: unknown, no number")
    check(rows.get('factory_pr_cost_usd{pr="404",repo="nixos-config"}') == 2.0,
          "a PR that ended 10 min ago is priced from its job")
    roles = {k: v for k, v in rows.items() if k.startswith("factory_role_cost_usd_24h{")}
    check(roles == {'factory_role_cost_usd_24h{host="lenovo-21cb001pmx",model="claude-opus",role="coordinator"}': 2.0,
                    'factory_role_cost_usd_24h{host="lenovo-21cb001pmx",model="claude-opus",role="pane"}': 0.25,
                    'factory_role_cost_usd_24h{host="acer-swift",model="claude-opus",role="slot"}': 2.0,
                    'factory_role_cost_usd_24h{host="asus-b460m",model="claude-opus",role="slot"}': 2.0},
          f"the last 24 h of every session price coordinator, pane and slot work apart ({roles})")
    FakeLoki.queries.clear()
    r, again = run(exe, tmp, "--loki", loki, now=later(10))
    asked = [q for q, _ in FakeLoki.queries]
    recent = [t for q, t in FakeLoki.queries if 'host_name="asus-b460m"' in q]
    check(r.returncode == 0 and all('host_name="msi-ms7758"' not in q for q in asked)
          and not [q for q in asked if 'host_name="acer-swift"' in q or q.startswith("sum by (host_name")]
          and recent and set(recent) == {stamp["2026-12-21T11:40:00Z"]}
          and again.get('factory_pr_cost_usd{pr="401",repo="nixos-config"}') == 4.25
          and again.get('factory_pr_cost_usd{pr="404",repo="nixos-config"}') == 2.0
          and again.get('factory_role_cost_usd_24h{host="acer-swift",model="claude-opus",role="slot"}') == 2.0,
          f"10 min on: a settled task is kept and not queried, an unknown one waits its hour, a task that ended "
          f"under 15 min ago was not kept and is read again, the roles keep their 15 min reading ({asked[:2]})")
    FakeLoki.mode = "fail"
    r, failed = run(exe, tmp, "--loki", loki, now=later(30))
    check(r.returncode == 0 and failed.get('factory_outcomes_source_failed{source="loki"}') == 1
          and failed.get('factory_pr_cost_usd{pr="401",repo="nixos-config"}') == 4.25
          and failed.get('factory_pr_cost_usd{pr="404",repo="nixos-config"}') == 2.0
          and not any(k.startswith("factory_role_") for k in failed),
          "a failing Loki is source loki failed, a kept task stays and stale role numbers are dropped, not served")
    FakeLoki.mode = "ok"
    nodes[1]["comments"]["nodes"][2:2] = [c("2026-12-21T09:45:00Z", "Slot: asus-b460m-dev1\nJob: fix"),
                                          c("2026-12-21T09:50:00Z", "Freed: asus-b460m-dev1")]
    del nodes[4]
    nodes[0] |= {"state": "MERGED", "mergedAt": nodes[0]["closedAt"], "mergeCommit": {"oid": "8" * 40}}
    (tmp / "page.json").write_text(json.dumps(
        {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                                                  "nodes": nodes}}}}))
    FakeLoki.queries.clear()
    r, grown = run(exe, tmp, "--loki", loki, now=later(40))
    windows = {(q.split('host_name="')[1].split('"')[0], q.rsplit("[", 1)[1].split("]")[0], t)
               for q, t in FakeLoki.queries if 'attributes_worker="' in q}
    kept = json.loads((tmp / "state" / "task-tokens.json").read_text())["tasks"]
    check(r.returncode == 0 and ("asus-b460m", "300s", stamp["2026-12-21T09:50:00Z"]) in windows
          and ("acer-swift", "1200s", stamp["2026-12-21T08:20:00Z"]) in windows
          and grown.get('factory_pr_cost_usd{pr="400",repo="nixos-config"}') == 2.25
          and all('outcome="merged"' in k for k in got_in(grown, "factory_task_cost_usd", pr="400"))
          and grown.get('factory_pr_cost_usd{pr="401",repo="nixos-config"}') == 6.25
          and grown.get('factory_task_rounds{item="nixos-config#90",pr="401",repo="nixos-config"}') == 3
          and "nixos-config\t404" not in kept and "nixos-config\t401" in kept,
          f"a kept PR with a new job or a new outcome is read again, and a kept PR no longer listed is pruned "
          f"({sorted(windows)}, {sorted(kept)})")


def main(exe, skills):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLoki)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    loki = f"http://127.0.0.1:{server.server_port}"
    with tempfile.TemporaryDirectory() as d:
        tmp = pathlib.Path(d)
        world(tmp, PAGE)

        r, rows = run(exe, tmp, "--loki", loki)
        check(r.returncode == 0, f"a run with --loki writes the file (rc {r.returncode}: {r.stderr[-400:]})")
        def lab(n):
            return f'pr="{n}",repo="nixos-config"'

        def toks(n):
            return {k: v for k, v in rows.items() if k.startswith(("factory_pr_tokens{", "factory_pr_cost_usd{"))
                    and lab(n) in k}

        def unknown(n):
            return rows.get(f"factory_pr_tokens_unknown{{{lab(n)}}}")

        want = {f'factory_pr_tokens{{{lab(201)},type="input"}}': 101, f'factory_pr_tokens{{{lab(201)},type="output"}}': 22,
                f'factory_pr_tokens{{{lab(201)},type="cache_read"}}': 5003,
                f'factory_pr_tokens{{{lab(201)},type="cache_creation"}}': 304, f"factory_pr_cost_usd{{{lab(201)}}}": 1.75}
        check(toks(201) == want and unknown(201) == 0
              and rows.get('factory_outcomes_source_failed{source="loki"}') == 0,
              f"a merged PR's Session: lines sum their sessions' tokens by type and their cost ({toks(201)})")
        check(not toks(204) and unknown(204) == 1, f"a session with no events is unknown, not 0 ({toks(204)})")
        check(not toks(206) and unknown(206) == 1, f"a PR with one session missing has no partial sum ({toks(206)})")
        check(set(toks(207)) == {f'factory_pr_tokens{{{lab(207)},type="{t}"}}' for t in
                                 ("input", "output", "cache_read", "cache_creation")} and unknown(207) == 1,
              f"a session with tokens but no cost has its tokens, no cost series and is unknown ({toks(207)})")
        check(not any(toks(n) or unknown(n) is not None for n in (203,)) and not toks(202) and not toks(205)
              and unknown(202) == 1 and unknown(205) == 1,
              "an open PR gives nothing; a merged PR with no Session: line and no slot job, or a Session: that is not "
              "a whole line, has no number and is unknown, so the unknown share counts it")
        selector = '{observer="harness",event_name="api_request"}'
        at = {n: f"{datetime.fromisoformat(t).timestamp():.0f}" for n, t in MERGED.items()}
        shaped = [(q, t) for q, t in FakeLoki.queries if q.startswith("sum by (attributes_session_id)")
                  and f'{selector} |~ "' in q and q.index("|~") < q.index("| json") and "[14d]" in q and S3 not in q]
        per = {n: sum(1 for _, t in shaped if t == at[n]) for n in MERGED}
        sessioned = [q for q, _ in FakeLoki.queries if "attributes_session_id" in q]
        check(len(sessioned) == 25 and len(shaped) == 25 and set(per.values()) == {5},
              f"five Loki queries per merged PR with sessions, line filter before | json, anchored at its merge "
              f"({per}, {FakeLoki.queries[:1]})")

        kept = tmp / "state" / "pr-tokens.txt"

        def lines():
            return kept.read_text().splitlines() if kept.exists() else []

        def asked():
            return {n: sum(1 for _, t in FakeLoki.queries if t == at[n]) for n in MERGED}

        t0 = f"{datetime.fromisoformat(NOW).timestamp():.0f}"
        row201 = "nixos-config 201 101 22 5003 304 1.75"
        check(lines() == [row201] + [f"nixos-config {n} tried {t0}" for n in (204, 206, 207)],
              f"a known PR merged over 15 min ago is kept as one plain line, an unknown one as its last try ({lines()})")
        check(toks(208) and unknown(208) == 0 and "nixos-config 208" not in kept.read_text(),
              f"a PR merged 10 min ago is exported but not kept, so late Loki events still count ({toks(208)})")
        first = toks(201)
        FakeLoki.queries.clear()
        r, rows = run(exe, tmp, "--loki", loki, now=later(10))
        check(r.returncode == 0 and asked() == {201: 0, 204: 0, 206: 0, 207: 0, 208: 5} and toks(201) == first
              and unknown(201) == 0 and all(unknown(n) == 1 for n in (204, 206, 207)),
              f"10 min on: a kept PR is not queried, an unknown one tried under an hour ago is not retried, the "
              f"young PR is queried again ({asked()})")
        check(lines()[:1] == [row201] and "nixos-config 208 1 2 3 4 0.5" in lines() and len(lines()) == 5,
              f"20 min after its merge the young PR is kept; one line per PR ({lines()})")
        FakeLoki.queries.clear()
        r, rows = run(exe, tmp, "--loki", loki, now=later(61))
        t1 = f"{datetime.fromisoformat(later(61)).timestamp():.0f}"
        check(r.returncode == 0 and asked() == {201: 0, 204: 5, 206: 5, 207: 5, 208: 0}
              and f"nixos-config 204 tried {t1}" in lines() and len(lines()) == 5,
              f"an hour after its last try an unknown PR is retried and its try moves on ({asked()}, {lines()})")

        for mode, what, minutes in (("fail", "a failing Loki", 130), ("garbage", "a Loki answering garbage (HTTPException)", 200)):
            FakeLoki.queries.clear()
            FakeLoki.mode = mode
            r, rows = run(exe, tmp, "--loki", loki, now=later(minutes))
            tokens = [k for k in rows if k.startswith(("factory_pr_tokens{", "factory_pr_cost_usd{"))
                      and lab(201) not in k and lab(208) not in k]
            check(r.returncode == 0 and rows.get('factory_outcomes_source_failed{source="loki"}') == 1 and not tokens
                  and all(unknown(n) == 1 for n in (204, 206, 207)) and toks(201) == first and unknown(201) == 0
                  and 'factory_pr_merged_timestamp_seconds{harness="claude",model="unknown",pr="201",repo="nixos-config",task="none"}' in rows,
                  f"{what} is source loki failed, every PR not yet known unknown, a known PR kept, the rest written (rc {r.returncode}, {tokens}, "
                  f"{r.stderr[-300:]})")

        FakeLoki.queries.clear()
        FakeLoki.mode = "hang"
        began = time.monotonic()
        r, rows = run(exe, tmp, "--loki", loki, timeout=230, now=later(270))
        took = time.monotonic() - began
        check(r.returncode == 0 and took < 95 and rows.get('factory_outcomes_source_failed{source="loki"}') == 1
              and all(unknown(n) == 1 for n in (204, 206, 207)) and len(FakeLoki.queries) == 4,
              f"a Loki hanging 60 s costs at most 20 s per unknown PR and 20 s for the roles (4 x 20 s), inside the "
              f"unit's 240 s "
              f"({took:.0f} s, rc {r.returncode})")

        FakeLoki.queries.clear()
        FakeLoki.mode = "ok"
        r, rows = run(exe, tmp, "--loki", loki, "--deadline-seconds", "15", now=later(340))
        tokens = [k for k in rows if k.startswith(("factory_pr_tokens{", "factory_pr_cost_usd{"))
                  and lab(201) not in k and lab(208) not in k]
        check(r.returncode == 0 and not FakeLoki.queries and rows.get('factory_outcomes_source_failed{source="loki"}') == 1
              and not tokens and all(unknown(n) == 1 for n in (204, 206, 207)) and toks(201) == first,
              f"a 15 s run deadline leaves Loki no budget (it ends 20 s before the deadline): no query, source loki "
              f"failed, every PR not yet known unknown and no zeros ({FakeLoki.queries[:1]}, {tokens}, {r.stderr[-300:]})")

        kept.write_text("nixos-config 150 1 1 1 1 1\nnixos-config 151 tried 1\nother-repo 7 1 1 1 1 1\n")
        FakeLoki.queries.clear()
        FakeLoki.mode = "ok"
        FakeLoki.slow = 14.0
        r, rows = run(exe, tmp, "--loki", loki, now=later(360))
        check(r.returncode == 0 and toks(201) == first and unknown(201) == 0
              and rows.get('factory_outcomes_source_failed{source="loki"}') == 0,
              f"a query answering after 14 s still counts: the per-query cap is 20 s ({toks(201)}, {r.stderr[-200:]})")
        check(not any(line.startswith(("nixos-config 150 ", "nixos-config 151 ")) for line in lines())
              and "other-repo 7 1 1 1 1 1" in lines() and row201 in lines(),
              f"rows of a fetched repo's PRs outside the --days window are pruned; another repo's are kept ({lines()})")

        FakeLoki.queries.clear()
        FakeLoki.mode = "ok"
        r, rows = run(exe, tmp)
        check(r.returncode == 0 and not FakeLoki.queries and not any(k.startswith("factory_pr_tokens") for k in rows),
              f"without --loki nothing is queried and no token series is written (rc {r.returncode})")

        listed = subprocess.run([sys.executable, exe, "--list"], capture_output=True, text=True, timeout=30).stdout.split()
        check({"factory_pr_tokens", "factory_pr_cost_usd"} <= set(listed), "--list names both new metrics")
        check_brief(exe, loki, pathlib.Path(skills), tmp / "brief")
        check_tasks(exe, loki, tmp / "tasks")
    server.shutdown()
    finish()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
