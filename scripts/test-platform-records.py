#!/usr/bin/env python3
"""The Platform health records (pkgs/platform-record, nixos-config#467) against metrics/records.json: the dashboard
queries only kinds and fields the schema lists and shows every kind it should, each caller writes a known kind with
known fields, the writer's line equals the shell writer's it replaced (scripts/fixtures/platform-record-parity.json),
goes to the journal once as SYSLOG_IDENTIFIER platform-<kind> (the journal collector's job and kind), keeps a spool
line, never fails its caller outside strict mode, even with no journal, and refuses a bad record under
PLATFORM_RECORD_STRICT=1. A stub systemd-cat on PATH stands in for the journal."""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
WRITER = ROOT / "pkgs/platform-record/platform_record.py"
SCHEMA = json.loads((ROOT / "metrics/records.json").read_text())["kinds"]
DASHBOARDS = {d: ROOT / f"modules/homelab/monitoring/dashboards/{d}.json" for d in ("platform-health", "pi-agents", "llm")}
PARITY = json.loads((ROOT / "scripts/fixtures/platform-record-parity.json").read_text())["cases"]
CALLERS = ["devenv.nix", "Justfile"]
STREAM = {"job", "kind", "host"}

fields = {k: set(v["fields"]) | set(v.get("optional", [])) for k, v in SCHEMA.items()}
required = {k: set(v["fields"]) for k, v in SCHEMA.items()}
check({"review", "research", "offload", "local-lane", "usage", "release", "bench", "lock"} <= set(SCHEMA) and len(SCHEMA) == 15,
      f"the schema lists every kind ({sorted(SCHEMA)})")
check(fields["review"] == {"repo", "head", "round", "grade", "reviewer", "author", "seconds", "findings"}
      and fields["research"] == {"issue", "claims_checked", "claims_corrected", "hours", "adopted", "spiked", "rejected"},
      f"review and research carry the plan's fields ({sorted(fields['review'])}, {sorted(fields['research'])})")
check(fields["release"] == {"app", "repo", "rev", "narHash", "outPath", "system", "checks", "target", "run", "ci", "ci_urls"}
      and fields["usage"] == {"cpu_usec", "user_usec", "mem_current", "mem_anon", "mem_peak", "toplevel"},
      f"release and usage carry their writers' fields ({sorted(fields['release'])}, {sorted(fields['usage'])})")
check(all(v["writer"] in ("here", "outside", "host") and isinstance(v["guest"], bool)
          and v.get("panel", "platform-health") in (*DASHBOARDS, False) for v in SCHEMA.values()),
      "every kind says who writes it, whether a guest may ship it and which dashboard shows it")
check(not (ROOT / "scripts/platform-record.sh").exists(), "the shell writer is gone")

# the dashboards: on each, the platform kinds and the fields each query reads
for dash, path in DASHBOARDS.items():
    exprs = [t["expr"] for p in json.loads(path.read_text())["panels"] for t in p.get("targets", [])]
    used: dict[str, set[str]] = {}
    for e in exprs:
        if 'job="platform"' not in e.replace(" ", ""):
            continue
        for k in re.findall(r'kind="([^"]+)"', e):
            after = e.split("| logfmt", 1)[1] if "| logfmt" in e else ""
            names = set(re.findall(r"unwrap (\w+)", after)) | set(re.findall(r"\|\s*(\w+)\s*(?:==|!=|=~|!~|>=|<=|=|>|<)", after))
            names |= {n.strip() for g in re.findall(r"by \(([^)]*)\)", e) for n in g.split(",") if n.strip()}
            used.setdefault(k, set()).update(names - STREAM - {"__error__"})
    shown = {k for k, v in SCHEMA.items() if v.get("panel", "platform-health") == dash}
    check(set(used) <= shown, f"{dash} queries only platform kinds the schema places there (others: {sorted(set(used) - shown)})")
    check(shown <= set(used), f"every kind the schema places on {dash} has a panel there (none: {sorted(shown - set(used))})")
    unknown = {k: sorted(n - fields.get(k, set())) for k, n in used.items() if n - fields.get(k, set())}
    check(not unknown, f"every field a {dash} panel reads is in its kind's schema (unknown: {unknown})")
    if dash == "platform-health":
        check(all('job="platform"' in e for e in exprs if "kind=" in e), "every Loki panel on platform-health selects the platform stream")

# the callers: kind and fields per call, a shell line continued by backslashes read as one
WRITE = re.compile(r"(?:platform_record\.py|getExe (?:record|platformRecord)\}|\$recorder)\"? ([a-z-]+)((?:\\\n|[^\n])*)")
written: dict[str, set[str]] = {}
writers: dict[str, set[str]] = {}
for c in CALLERS:
    for k, rest in WRITE.findall((ROOT / c).read_text()):
        writers.setdefault(k, set()).add(c)
        args = rest.split(";", 1)[0]  # the call ends at the shell's next command
        written.setdefault(k, set()).update(re.findall(r"(?<![\w$])([a-z_][a-z0-9_]*)=", args))
delivery = re.findall(r'"([a-z_]+)=\\\(', (ROOT / "scripts/platform-delivery.jq").read_text())
written.setdefault("delivery", set()).update(delivery)
defer = re.search(r"\[record, \"gate-step\",(.*?)\]", (ROOT / "scripts/gate_defer.py").read_text(), re.S)
gate_defer_fields = set(re.findall(r'f?"([a-z_]+)=', defer.group(1))) if defer else set()
check(len(delivery) == 7 and len(gate_defer_fields) == 8, f"platform-delivery.jq's and gate_defer.py's fields are read ({delivery}, {sorted(gate_defer_fields)})")
written["gate-step"] |= gate_defer_fields
writers.setdefault("gate-step", set()).add("scripts/gate_defer.py")
here = {k for k, v in SCHEMA.items() if v["writer"] == "here"}
pending = {k for k, v in SCHEMA.items() if v.get("pending")}
check(all(isinstance(SCHEMA[k]["pending"], str) and SCHEMA[k]["pending"].strip() for k in pending),
      f"every pending kind names where its writer comes from ({sorted(pending)})")
check(set(writers) <= set(SCHEMA), f"every caller writes a known kind (unknown: {sorted(set(writers) - set(SCHEMA))})")
check(set(writers) == here - pending, f"every kind the schema says is written here, but not pending, has a writer here ({ {k: sorted(v) for k, v in writers.items()} })")
check(not pending & set(writers), f"a kind marked pending has no caller here yet; drop pending once it has ({sorted(pending & set(writers))})")
unknown = {k: sorted(n - fields.get(k, set())) for k, n in written.items() if n - fields.get(k, set())}
check(not unknown, f"every field a caller writes is in its kind's schema (unknown: {unknown})")
py_kinds = {k for f in sorted((ROOT / "pkgs").glob("*/*.py"))
            for k in re.findall(r'(?:record\((?:owner|None), |platform[-_]record(?:\.py)?", )"([a-z-]+)"', f.read_text())}
collector = re.search(r"platformKinds = \[(.*?)\];", (ROOT / "modules/homelab/journal-collector.nix").read_text(), re.S)
shipped = set(re.findall(r'"([a-z-]+)"', collector[1])) if collector else set()
outside = {(ROOT / "scripts/fixtures/pi-offload-record.txt").read_text().split()[0]}
check({"gate", "gate-step", "deploy"} <= py_kinds and set(writers) | py_kinds | outside <= shipped,
      f"every kind a writer here or pi-offload uses is in the journal collector's platformKinds, which ships nothing "
      f"else as a record (missing: {sorted((set(writers) | py_kinds | outside) - shipped)}, python writers {sorted(py_kinds)})")
unwritten = {k: sorted(required[k] - n) for k, n in written.items() if k in here - pending and required[k] - n}
check(not unwritten, f"every field of a kind written here is written by some caller (never: {unwritten})")

# the gate record carries its wait for the heavy-work lock apart from its run time (devenv.nix's heavyLane exports it);
# unknown, never 0, when no lane of ours measured it (NIXOS_QA_LOCKED set by a caller, or no lock file)
qa_gate = [line for line in (ROOT / "devenv.nix").read_text().splitlines()
           if "${lib.getExe record} gate gate=nixos-qa " in line]
check(len(qa_gate) == 1 and 'wait_seconds="\'\'${HEAVY_LOCK_WAIT_SECONDS:-unknown}"' in qa_gate[0],
      f"the nixos:qa gate record has wait_seconds from HEAVY_LOCK_WAIT_SECONDS, unknown by default ({qa_gate})")


STUB = """#!/bin/sh
[ -n "$JOURNAL_FAIL" ] && exit 1
printf '%s\\t' "$@" >> "$JOURNAL_LOG"
printf '\\t' >> "$JOURNAL_LOG"
cat >> "$JOURNAL_LOG"
"""


def env_for(spool, bin_dir, strict=False, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLATFORM_RECORD")}
    env.update(PATH=str(bin_dir), PLATFORM_RECORD_SPOOL=str(spool), JOURNAL_LOG=str(spool.with_name("journal")), **extra)
    if strict:
        env["PLATFORM_RECORD_STRICT"] = "1"
    return env


def record(spool, bin_dir, *argv, strict=False, **extra):
    out = subprocess.run([sys.executable, str(WRITER), *argv], env=env_for(spool, bin_dir, strict, **extra),
                         capture_output=True, text=True)
    return out.returncode, out.stderr


def status(spool, bin_dir):
    out = subprocess.run([sys.executable, str(WRITER), "--status"], env=env_for(spool, bin_dir), capture_output=True,
                         text=True)
    return json.loads(out.stdout)


def journal(spool):
    """(argv, line) of each systemd-cat call the stub saw."""
    p = spool.with_name("journal")
    calls = p.read_text().splitlines() if p.exists() else []
    return [(tuple(c.split("\t\t", 1)[0].split("\t")), c.split("\t\t", 1)[1]) for c in calls]


def text(p):
    return p.read_text() if p.exists() else ""


stubs = tempfile.TemporaryDirectory()
bins = pathlib.Path(stubs.name)
(bins / "systemd-cat").write_text(STUB)
(bins / "systemd-cat").chmod(0o755)
(bins / "cat").symlink_to(next(pathlib.Path(d) / "cat" for d in os.environ["PATH"].split(":")
                              if (pathlib.Path(d) / "cat").exists()))
SELF = ("--identifier=platform-deploy", "--level-prefix=false")

with tempfile.TemporaryDirectory() as tmp:
    spool = pathlib.Path(tmp) / "spool"
    rc, err = record(spool, bins, "deploy", "node=acer-swift", "result=ok", "seconds=12")
    calls = journal(spool)
    check(rc == 0 and err == "" and calls == [(SELF, "node=acer-swift result=ok seconds=12")],
          f"a record goes to the journal once, as platform-<kind> with no level prefix, the line the fields as given, "
          f"and exits 0 ({rc}, {err.strip()}, {calls})")
    check(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d deploy node=acer-swift result=ok seconds=12\n", text(spool))
          is not None, f"the spool keeps the line after a date -Is stamp ({text(spool)!r})")

same = []
for c in PARITY:
    with tempfile.TemporaryDirectory() as tmp:
        spool = pathlib.Path(tmp) / "spool"
        rc, err = record(spool, bins, c["kind"], *c["args"], strict=True)
        ok = (rc == 0 and c["labels"] == {"job": "platform", "kind": c["kind"]}
              and journal(spool) == [((f"--identifier=platform-{c['kind']}", "--level-prefix=false"), c["line"])]
              and text(spool).split(" ", 1)[-1] == c["spool"])
        same.append((c["kind"], ok, err.strip()))
check(len(same) == 7 and all(ok for _, ok, _ in same),
      f"for every kind the shell writer had, the line, labels and spool line equal its captured output ({same})")

with tempfile.TemporaryDirectory() as tmp:
    spool = pathlib.Path(tmp) / "spool"
    rc, err = record(spool, bins, "deploys", "result=ok")
    check(rc == 0 and "unknown kind" in err and text(spool) == "" and not journal(spool)
          and status(spool, bins)["counts"].get("unknown_kind") == 1,
          f"outside strict mode an unknown kind records nothing, exits 0 and is counted (rc {rc}, {err.strip()})")
    rc, err = record(spool, bins, "deploy", "node=lenovo", "colour=blue", "loose")
    check(rc == 0 and "unknown field 'colour'" in err and "'loose' is not key=value" in err
          and "deploy node=lenovo colour=blue loose" in text(spool) and len(journal(spool)) == 1
          and status(spool, bins)["counts"].get("invalid_fields") == 2,
          f"outside strict mode bad fields are reported and counted, and the record is kept (rc {rc}, {err.strip()})")
    before = text(spool)
    for argv, why in ((["deploys", "result=ok"], "an unknown kind"), (["deploy", "colour=blue"], "an unknown field"),
                      (["deploy", "loose"], "a token that is not key=value"), ([], "no kind")):
        rc, err = record(spool, bins, *argv, strict=True)
        check(rc == 2 and text(spool) == before and len(journal(spool)) == 1,
              f"PLATFORM_RECORD_STRICT=1: {why} exits 2 and records nothing (rc {rc}, {err.strip()})")
    owed = ["gate=nixos-qa-push", "seconds=3", "result=owed", "sha=abc1234", "mode=fast", "head=" + "a" * 40, "checkout=clean"]
    gates = [record(spool, bins, "gate", *owed[:5], *extra, *owed[5:], strict=True)[0]
             for extra in ([], ["basis=0123abcd"], ["inferred=1"])]
    check(gates == [0, 0, 2] and "mode=fast basis=0123abcd head=" in text(spool) and "inferred=1" not in text(spool),
          f"the push hook's owed gate record passes strict mode with and without basis=, an unknown field does not ({gates})")
    rc, err = record(spool, bins, "review", "repo=nixos-config", "head=abc1234", "round=1", "grade=9", "reviewer=wZ",
                     "author=w18", "seconds=600", "findings=0", strict=True)
    check(rc == 0 and "review repo=nixos-config head=abc1234 round=1 grade=9" in text(spool),
          f"a review record passes strict mode ({rc}, {err.strip()})")
    rc, err = record(spool, bins, "release", "app=alert-bridge", "repo=sammasak/alert-bridge", "rev=0123abc", "narHash=sha256-x",
                     "outPath=/nix/store/x-alert-bridge", "system=x86_64-linux", "checks=pass", "target=acer-swift", "run=1",
                     "ci=pass", "ci_urls=https://x", strict=True)
    check(rc == 0 and "release app=alert-bridge" in text(spool), f"a release record, narHash and outPath too, passes strict mode ({rc}, {err.strip()})")
    rc, err = record(spool, bins, "deploy", "node=msi-ms7758", "result=ok", "free_gib=41", "closure_gib=12", "floor_gib=20",
                     "headroom=ok", strict=True)
    check(rc == 0 and "free_gib=41" in text(spool), f"deploy's optional headroom fields pass strict mode ({rc}, {err.strip()})")
    # pi-offload's record_run (devenv-platform feat/offload-record 2c7f210c, agents/pi/offload/pi-offload:318-322): its
    # fields in its order; the fixture fails here the day the schema and pi-offload's call diverge
    offload = (ROOT / "scripts/fixtures/pi-offload-record.txt").read_text().split()
    keys = [a.split("=", 1)[0] for a in offload[1:]]
    check(offload[0] == "offload" and keys == SCHEMA["offload"]["fields"],
          f"offload's schema fields are pi-offload's, in its order ({keys} vs {SCHEMA['offload']['fields']})")
    rc, err = record(spool, bins, *offload, strict=True)
    ok_offload = rc == 0 and " ".join(offload) in text(spool)
    check(ok_offload, f"pi-offload's record passes the writer in strict mode ({rc}, {err.strip()})")
    sha = "0123456789abcdef0123456789abcdef01234567"
    bench = [["node=lenovo", "status=ok", f"sha={sha}", "dirty=0", "metrics_tool=0123456789ab", "eval_seconds=14",
              "values=1", "value_bytes=2", "gc_bytes=3", "thunks=4", "function_calls=5", "drv=/nix/store/x-nixos-system.drv",
              "closure_bytes=6"],
             ["node=static", "status=ok", f"sha={sha}", "dirty=0", "metrics_tool=0123456789ab", "files=7", "nix_lines=8",
              "comments=9", "comment_ratio=0.1"],
             ["node=all", "status=unknown", "reason=list-failed", f"sha={sha}", "dirty=0", "metrics_tool=0123456789ab",
              "closure_reason=closure-not-local"]]
    rcs = [record(spool, bins, "bench", *b, strict=True)[0] for b in bench]
    bad_rc, _ = record(spool, bins, "bench", "node=lenovo", "eval_secs=14", strict=True)
    check(rcs == [0, 0, 0] and bad_rc == 2, f"bench records (node, static, unknown) pass strict mode, a misnamed field does not ({rcs}, {bad_rc})")


with tempfile.TemporaryDirectory() as tmp:
    spool = pathlib.Path(tmp) / "spool"
    schema = pathlib.Path(tmp) / "none.json"
    env = env_for(spool, bins) | {"PLATFORM_RECORD_SCHEMA": str(schema)}
    out = subprocess.run([sys.executable, str(WRITER), "gate", "result=pass"], env=env, capture_output=True, text=True)
    check(out.returncode == 0 and "no readable metrics/records.json" in out.stderr and "gate result=pass" in text(spool),
          f"outside strict mode an unreadable schema is reported and the record still kept ({out.returncode}, {out.stderr.strip()})")
    env["PLATFORM_RECORD_STRICT"] = "1"
    out = subprocess.run([sys.executable, str(WRITER), "gate", "result=pass"], env=env, capture_output=True, text=True)
    check(out.returncode == 2, f"strict mode refuses a record with an unreadable schema ({out.returncode}, {out.stderr.strip()})")

with tempfile.TemporaryDirectory() as tmp:
    spool = pathlib.Path(tmp) / "spool"
    for why, extra, bin_dir, want in (("a journal that refuses it", {"JOURNAL_FAIL": "1"}, bins, 0),
                                      ("no systemd-cat at all", {}, pathlib.Path(tmp), 0),
                                      ("a refused record under PLATFORM_RECORD_REQUIRE_JOURNAL=1 (deploy-due)",
                                       {"JOURNAL_FAIL": "1", "PLATFORM_RECORD_REQUIRE_JOURNAL": "1"}, bins, 1)):
        rc, err = record(spool, bin_dir, "gate", "result=fail", **extra)
        check(rc == want and "the journal did not take the gate record" in err and text(spool).endswith("gate result=fail\n"),
              f"{why}: the caller exits {want} and the spool keeps the record ({rc}, {err.strip()})")
    check(status(spool, bins)["counts"].get("journal_failed") == 3, f"each failed journal write is counted ({status(spool, bins)})")
    check([record(pathlib.Path("/proc/nope/spool"), bins, "deploy", "node=x", **e)[0] for e in ({}, {"PLATFORM_RECORD_REQUIRE_JOURNAL": "1"})]
          == [0, 1], "a spool that cannot be written exits 0, and 1 under PLATFORM_RECORD_REQUIRE_JOURNAL=1 (the record is in neither)")

stubs.cleanup()
report = {"metrics": {
    "verified_deliveries": {"value": {"total": 18}}, "review": {"value": None},
    "blocked_time": {"value": {"parked_events": 0}},
    "authorization_to_merge": {"value": {"n": 3, "median_seconds": 9000}}}}
with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
    json.dump(report, f)
    f.flush()
    out = subprocess.run(["jq", "-r", "-f", str(ROOT / "scripts/platform-delivery.jq"), f.name],
                         capture_output=True, text=True).stdout.split()
check(out == ["verified_deliveries=18", "prs_reviewed=unknown", "review_passes=unknown", "rework_rounds=unknown",
              "repeated_reviews=unknown", "parked=0", "lead_time_hours=2.5"],
      f"the delivery record: numbers kept (0 too), a null metric unknown, lead time the median in hours ({out})")

finish()
