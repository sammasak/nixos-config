"""pkgs/llm-bench (nixos-config#493): the capacity run end to end against a fake Paddock, the statistics and
verdicts on fixed inputs, and what may leave a run: no prompt, completion or run ID in an aggregate, and
every committed scorecard file is an aggregate."""
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pkgs", "llm-bench"))
import llm_bench as lb  # noqa: E402

failed = 0


def check(ok, what):
    global failed
    print(("PASS: " if ok else f"FAIL (scripts/{__file__.rsplit('/', 1)[-1]}): ") + what)
    failed += not ok


# quantile floors: p50 from 5 samples, p95 from 20, never a number below them
check(lb.quantile([1.0] * 4, 0.5) is None and lb.quantile([1.0] * 5, 0.5) == 1.0, "p50 needs 5 samples")
check(lb.quantile(list(range(19)), 0.95) is None and lb.quantile(list(range(1, 21)), 0.95) == 19, "p95 needs 20 samples (nearest rank)")
check(lb.quantile([None] * 30, 0.5) is None, "missing values are not samples")
check(lb.metric(None, "s", "client_measured", 4)["source"] == "insufficient_samples"
      and lb.metric(None, "s", "prometheus")["source"] == "unavailable", "a null value says why it is null")

limits = lb.thresholds()
check(limits["status"].startswith("proposed"), "the thresholds are marked proposed until the owner confirms them")


def level(n, ttft, tps, wait, errors=0):
    return {"agents": n, "errors": errors, "ttft_p95": ttft, "decode_tps_per_agent_p50": tps, "queue_wait_p95": wait}


check(lb.agent_capacity([level(1, 1, 30, 0), level(2, 2, 25, 1), level(3, 6, 20, 4)], limits) == 2,
      "capacity is the last level inside every threshold")
check(lb.agent_capacity([level(1, 1, 30, 0), level(2, 2, 25, 1, errors=1)], limits) == 1, "a level with errors ends the ramp")
check(lb.agent_capacity([level(1, None, 30, 0)], limits) is None, "an unevaluable first level gives no capacity, not 0")
check(lb.agent_capacity([level(1, 9, 30, 0)], limits) == 0, "a first level outside the thresholds gives 0 agents")
check(lb.within({**level(1, 1, 30, 0), "non_content": 2}, limits) is None, "a level with tool-call turns is not evaluable")

check(lb.agent_turn(4096)[2] == lb.agent_turn(4096)[2], "the agent fixture is byte-identical")

with tempfile.TemporaryDirectory() as tmp:
    run = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "pkgs", "llm-bench", "llm_bench.py"), "mock", "--out", tmp],
                         capture_output=True, text=True, timeout=300, check=False)
    check(run.returncode == 0, f"llm-bench mock runs ({run.stderr[-400:]})")
    results = {os.path.basename(p): lb.load_json(p) for p in glob.glob(os.path.join(tmp, "*.json"))}
    caps = [r for r in results.values() if r["kind"] == "capacity"]
    check(len(caps) == 1 and all("-direct-" in n for n in results), f"mock: one capacity run, the route in its name {sorted(results)}")
    if caps:
        c = caps[0]["capacity"]
        mock_limits = lb.thresholds(os.path.join(ROOT, "pkgs", "llm-bench", "fixtures", "mock-thresholds.json"))
        inside = [lb.within(lv, mock_limits) for lv in c["levels"]]
        n = c["agents"]
        check(isinstance(n, int) and n >= 1 and all(inside[:n]) and (len(inside) == n or inside[n] is False),
              f"mock capacity {n}: every level up to it inside the thresholds, the next one outside ({inside})")
        check(c["queue_wait_source"] == "estimated" and c["levels"][0]["queue_wait_p95"] == 0.0,
              "queue wait is labelled estimated, and zero for one agent")
        check(sum(lv["requests"] for lv in c["levels"]) == len([
            l for p in glob.glob(os.path.join(tmp, "capacity-*.runs.jsonl")) for l in Path(p).read_text().splitlines()]),
              "the unmeasured warm-up is in no level")
    spec = lb.load_json(os.path.join(lb.FIXTURES, "agent-turn.json"))
    for name, r in results.items():
        text = json.dumps(r)
        check("_runs" not in r and not any(x[:40] in text for x in spec["history"] + [spec["task"], spec["system"]]),
              f"{name}: an aggregate, no prompt text")
    runs = [json.loads(l) for p in glob.glob(os.path.join(tmp, "*.runs.jsonl"))
            for l in Path(p).read_text().splitlines() if l.strip()]
    check(runs and not any({"text", "prompt", "response", "content", "id"} & set(r) for r in runs),
          "the private runs file holds timings, no prompt, completion or ID")

srv = lb.FakePaddock()
threading.Thread(target=srv.serve_forever, daemon=True).start()
mock_limits = lb.thresholds(os.path.join(ROOT, "pkgs", "llm-bench", "fixtures", "mock-thresholds.json"))

try:
    tool = lb.chat_stream(srv.base + "/v1", "mock:tools", lb.agent_turn(4096, "t")[0], [])
    check(tool["kind"] == "tool_call" and tool["ttft_s"] is None and tool["decode_source"] == "whole_turn",
          f"a tool-call turn is classified, with no content TTFT and its decode over the whole turn ({tool})")
    check(lb.chat_stream("http://127.0.0.1:9/v1", "mock:7b", [], [])["error"], "a refused connection is an error row, not an exception")
finally:
    srv.shutdown()

# Pinned Paddock d592a0e routes.rs: /api/server and /v1/models expose runtime bounds, not weight hashes.
paddock_server = {"role": "runner", "version": "0.1.21", "model": "mock:7b", "max_ctx": 4096, "max_batch": 1}
paddock_models = {"data": [{"id": "mock:7b", "owned_by": "paddock", "context_length": 4096}]}
for label, server_patch, listing in [
    ("wrong runner role", {"role": "manager"}, paddock_models),
    ("missing version", {"version": None}, paddock_models),
    ("non-version text", {"version": "private\nprompt"}, paddock_models),
    ("different served model", {"model": "other"}, paddock_models),
    ("missing context", {"max_ctx": None}, paddock_models),
    ("boolean batch", {"max_batch": True}, paddock_models),
    ("contradictory context", {"max_ctx": 8192}, paddock_models),
    ("missing model list", {}, {}),
    ("missing model", {}, {"data": []}),
    ("ambiguous model", {}, {"data": paddock_models["data"] * 2}),
    ("wrong backend", {}, {"data": [{**paddock_models["data"][0], "owned_by": "llama.cpp"}]}),
]:
    with patch.object(lb, "get_json", side_effect=[{**paddock_server, **server_patch}, listing]), \
            patch.object(lb, "chat_stream") as inference:
        try:
            lb.capacity("http://fixture/v1", "fixture", "mock:7b", 4096, "direct")
        except (ValueError, TypeError):
            check(not inference.called, f"Paddock {label}: refused before inference")
        else:
            check(False, f"Paddock {label}: accepted invalid metadata")


class PaddockHandler(lb.FakeHandler):
    def do_GET(self):
        self.server.probes.append(self.path)
        if self.server.drift and self.server.chats:
            self.server.ctx = 8192
        if self.server.unreadable_after and self.server.chats:
            self.send_error(503)
            return
        super().do_GET()

    def do_POST(self):
        self.server.chats += 1
        if self.server.fail_warmup and self.server.chats == 1:
            self.send_error(500)
            return
        super().do_POST()


paddock = lb.FakePaddock(key="fixture-key")
paddock.RequestHandlerClass = PaddockHandler
paddock.probes, paddock.chats, paddock.drift = [], 0, False
paddock.fail_warmup, paddock.unreadable_after = False, False
threading.Thread(target=paddock.serve_forever, daemon=True).start()
try:
    check(lb.chat_stream(paddock.base + "/v1", "mock:7b", [], [])["error"] == "HTTP 401",
          "the fake Paddock refuses a request without its key")
    paddock.chats = 0
    row = lb.capacity(paddock.base + "/v1", "fixture", "mock:7b", 4096, "direct", key="fixture-key",
                      max_n=1, per_level=20, limits=mock_limits)
    check(row["backend_version"] == "0.0.0-mock"
          and row["settings"]["context_length_loaded"] == 4096 and row["settings"]["max_batch_loaded"] == 1
          and row["settings"]["num_ctx"] is None, "Paddock authenticated HTTP run records actual runtime bounds")
    check(paddock.probes == ["/api/server", "/v1/models"] * 2 and paddock.chats == 21,
          "Paddock metadata checked before and after; warmup unmeasured")
    check(row["digest"] is None and row["quant"] is None and row["capacity"]["agents"] == 1
          and any("weight digest and quantization unavailable" in w for w in row["warnings"]),
          "Paddock's unknown weight identity stays unknown and is named, without voiding the measured capacity")
    check(row["capacity"]["levels"][0]["requests"] == 20 and row["capacity"]["levels"][0]["errors"] == 0,
          "Paddock streamed timing rows are retained")
    with tempfile.TemporaryDirectory() as tmp:
        check("fixture-key" not in Path(lb.write(deepcopy(row), tmp)).read_text(), "Paddock auth key never enters the aggregate")
    paddock.drift, paddock.chats = True, 0
    changed = lb.capacity(paddock.base + "/v1", "fixture", "mock:7b", 4096, "direct", key="fixture-key",
                          max_n=1, per_level=1, limits=mock_limits)
    check(any("changed during measurement" in w for w in changed["warnings"]) and changed["capacity"]["agents"] is None,
          "Paddock runtime change during a measurement voids the capacity")
    paddock.drift, paddock.ctx, paddock.probes = False, 4096, []
    gateway = lb.capacity(paddock.base + "/v1", "fixture", "mock:7b", 4096, "gateway", key="fixture-key",
                          max_n=1, per_level=5, limits=mock_limits)
    check(paddock.probes == [] and gateway["route"] == "gateway" and "backend_version" not in gateway,
          "the gateway route measures through the gateway with no backend metadata probe")

    def void_run(ctx=4096):
        paddock.chats = 0
        r = lb.capacity(paddock.base + "/v1", "fixture", "mock:7b", ctx, "direct", key="fixture-key",
                        max_n=1, per_level=20, limits=mock_limits)
        with tempfile.TemporaryDirectory() as tmp:
            written = lb.load_json(lb.write(deepcopy(r), tmp))
        return r, written

    def voided(r, written, warning):
        levels = r["capacity"]["levels"]
        return (any(warning in w for w in r["warnings"]) and r["capacity"]["agents"] is None
                and written["capacity"]["agents"] is None and lb.table_row(written)["agent_capacity"] is None
                and len(levels) == 1 and levels[0]["errors"] == 0 and lb.within(levels[0], mock_limits) is True)

    paddock.fail_warmup = True
    r, written = void_run()
    paddock.fail_warmup = False
    check(voided(r, written, "warm-up failed: HTTP 500") and paddock.chats == 21,
          f"a failed warm-up voids a capacity its measured level passed ({r['warnings']})")

    r, written = void_run(ctx=8192)
    check(voided(r, written, "the server loaded 4096 tokens of context, under the 8192 asked")
          and r["settings"]["context_length_loaded"] == 4096,
          f"a loaded context under the one asked voids a capacity its measured level passed ({r['warnings']})")
    with tempfile.TemporaryDirectory() as tmp:
        key_file = Path(tmp, "key")
        key_file.write_text("fixture-key\n")
        cli = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "pkgs", "llm-bench", "llm_bench.py"), "capacity",
                              "--base", paddock.base + "/v1", "--host", "fixture", "--model", "mock:7b", "--ctx", "8192",
                              "--route", "direct", "--key-file", str(key_file), "--max-agents", "1", "--out", tmp],
                             capture_output=True, text=True, timeout=300, check=False)
        out = cli.stdout.strip()
        check(cli.returncode == 0 and out.endswith(".json") and lb.load_json(out)["capacity"]["agents"] is None,
              f"llm-bench capacity exits 0 on a void and writes a null agent count ({cli.returncode}, {cli.stderr[-400:]})")

    paddock.probes, paddock.unreadable_after = [], True
    r, written = void_run()
    paddock.unreadable_after = False
    check(voided(r, written, "Paddock runtime metadata could not be verified after measurement")
          and paddock.probes == ["/api/server", "/v1/models", "/api/server"],
          f"Paddock metadata unreadable after the run voids a capacity its measured level passed ({r['warnings']})")
finally:
    paddock.shutdown()
    paddock.server_close()

committed = glob.glob(os.path.join(ROOT, "pkgs", "llm-bench", "scorecard", "*"))
check(all(p.endswith(".json") for p in committed), f"the scorecard holds aggregates only, no runs files {committed}")
for p in committed:
    r = lb.load_json(p)
    check(r.get("schema") == lb.SCHEMA and "_runs" not in r and r["evidence"] == "measured",
          f"{os.path.basename(p)}: an llm-bench/1 aggregate")

print(f"{'FAIL' if failed else 'ok'}: {failed} failed")
sys.exit(1 if failed else 0)
