"""pkgs/factory-outcomes' tokens per merged PR, against a fake gh and a fake Loki: every whole `Session: <id>` line of a
merged PR's body is summed from Loki's api_request events of that session.id (panel 22's selector of the
agent-harness dashboard, by session) into factory_pr_tokens{repo,pr,type} and factory_pr_cost_usd{repo,pr}; an open
PR, a PR without a Session line and a session Loki has no events for give no series; a Loki that fails marks
source="loki" failed and still writes the file; with no --loki nothing is queried.
Run: python3 scripts/test-factory-pr-tokens.py FACTORY_OUTCOMES"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from gate_probe import check, finish

NOW = "2026-12-21T12:00:00Z"
S1, S2, S3, S4 = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
                  "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444")
LOKI = {S1: {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 5000, "cache_creation_tokens": 300,
             "cost_usd": 1.25},
        S2: {"input_tokens": 1, "output_tokens": 2, "cache_read_tokens": 3, "cache_creation_tokens": 4, "cost_usd": 0.5},
        S3: {"input_tokens": 7, "output_tokens": 7, "cache_read_tokens": 7, "cache_creation_tokens": 7, "cost_usd": 7}}
FAKE_GH = r'''
import os, pathlib, sys
sys.stdout.write(pathlib.Path(os.environ["FIXTURE"]).read_text())
'''


def pr(number, state, body):
    merged = state == "MERGED"
    return {"number": number, "state": state, "body": body, "createdAt": "2026-12-21T06:00:00Z",
            "updatedAt": "2026-12-21T07:00:00Z", "mergedAt": "2026-12-21T07:00:00Z" if merged else None,
            "closedAt": "2026-12-21T07:00:00Z" if merged else None, "isDraft": False, "headRefOid": "9" * 40,
            "mergeCommit": {"oid": "8" * 40} if merged else None, "closingIssuesReferences": {"nodes": []},
            "comments": {"nodes": []}, "commits": {"nodes": [{"commit": {"oid": "9" * 40}}]}}


PAGE = {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [
    pr(201, "MERGED", f"Fix it.\nSession: {S1}\nSession: {S2}\nHarness: claude\n"),
    pr(202, "MERGED", "No session here.\n"),
    pr(203, "OPEN", f"Session: {S3}\n"),
    pr(204, "MERGED", f"Session: {S4}\n"),
    pr(205, "MERGED", f"quoted: Session: {S3}\n> Session: {S3}\n"),
]}}}}


class FakeLoki(BaseHTTPRequestHandler):
    queries: list[str] = []
    fail = False

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query).get("query", [""])[0]
        FakeLoki.queries.append(q)
        if FakeLoki.fail or url.path != "/loki/api/v1/query":
            self.send_response(500)
            self.end_headers()
            return
        field = q.split("unwrap attributes_", 1)[1].split(" ", 1)[0]
        result = [{"metric": {"attributes_session_id": s}, "value": [1797000000, str(v[field])]}
                  for s, v in LOKI.items() if s in q]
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


def run(exe, tmp, *extra):
    out = tmp / "out" / "factory.prom"
    env = {**os.environ, "FIXTURE": str(tmp / "page.json"), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(tmp / "state"), "--deploy-dir",
                        str(tmp / "deploy"), "--clone", str(tmp / "clone.git"), "--remote", str(tmp / "none"),
                        "--owner", "sammasak", "--repos", "nixos-config", "--deploy-repo", "nixos-config",
                        "--days", "14", "--now", NOW, "--live-since", "2026-12-21T00:00:00Z", *extra],
                       capture_output=True, text=True, env=env, timeout=120)
    return r, series(out.read_text()) if out.exists() else {}


def main(exe):
    server = HTTPServer(("127.0.0.1", 0), FakeLoki)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    loki = f"http://127.0.0.1:{server.server_port}"
    with tempfile.TemporaryDirectory() as d:
        tmp = pathlib.Path(d)
        for sub in ("bin", "state", "deploy", "out"):
            (tmp / sub).mkdir()
        (tmp / "page.json").write_text(json.dumps(PAGE))
        gh = tmp / "bin" / "gh"
        gh.write_text(f"#!{sys.executable}" + FAKE_GH)
        gh.chmod(0o755)

        r, rows = run(exe, tmp, "--loki", loki)
        check(r.returncode == 0, f"a run with --loki writes the file (rc {r.returncode}: {r.stderr[-400:]})")
        lab = 'pr="201",repo="nixos-config"'
        want = {f'factory_pr_tokens{{{lab},type="input"}}': 101, f'factory_pr_tokens{{{lab},type="output"}}': 22,
                f'factory_pr_tokens{{{lab},type="cache_read"}}': 5003,
                f'factory_pr_tokens{{{lab},type="cache_creation"}}': 304,
                f"factory_pr_cost_usd{{{lab}}}": 1.75, 'factory_outcomes_source_failed{source="loki"}': 0}
        got = {k: rows.get(k) for k in want}
        check(got == want, f"a merged PR's Session: lines sum their sessions' tokens by type and their cost ({got})")
        others = sorted(k for k in rows if k.startswith(("factory_pr_tokens", "factory_pr_cost_usd")) and lab not in k)
        check(not others, "an open PR, a PR with no Session: line, a session with no events and a Session: that is "
                          f"not a whole line give no token series ({others})")
        selector = '{observer="harness",event_name="api_request"}'
        shaped = [q for q in FakeLoki.queries if selector in q and "sum by (attributes_session_id)" in q
                  and "[14d]" in q and S1 in q and S2 in q and S4 in q and S3 not in q]
        check(len(FakeLoki.queries) == 5 and len(shaped) == 5,
              f"one Loki query per type and one for cost, by session over the window, for merged PRs' sessions only "
              f"({FakeLoki.queries[:1]})")

        FakeLoki.queries.clear()
        FakeLoki.fail = True
        r, rows = run(exe, tmp, "--loki", loki)
        tokens = [k for k in rows if k.startswith(("factory_pr_tokens", "factory_pr_cost_usd"))]
        check(r.returncode == 0 and rows.get('factory_outcomes_source_failed{source="loki"}') == 1 and not tokens
              and 'factory_pr_merged_timestamp_seconds{harness="claude",model="unknown",pr="201",repo="nixos-config",task="none"}' in rows,
              f"a failing Loki is source loki failed, with no token series and the rest written (rc {r.returncode}, {tokens})")

        FakeLoki.queries.clear()
        FakeLoki.fail = False
        r, rows = run(exe, tmp)
        check(r.returncode == 0 and not FakeLoki.queries and not any(k.startswith("factory_pr_tokens") for k in rows),
              f"without --loki nothing is queried and no token series is written (rc {r.returncode})")

        listed = subprocess.run([sys.executable, exe, "--list"], capture_output=True, text=True, timeout=30).stdout.split()
        check({"factory_pr_tokens", "factory_pr_cost_usd"} <= set(listed), "--list names both new metrics")
    server.shutdown()
    finish()


if __name__ == "__main__":
    main(sys.argv[1])
