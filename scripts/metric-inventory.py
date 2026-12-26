#!/usr/bin/env python3
"""Every metric the fleet can export against every dashboard expression and rule (#2057): a metric is shown (a panel
or variable reads it, directly or through a recording rule), alerted (only an alert reads it) or unused. EXPORTED is
the grafana-dashboards check's catalogue, "JOB NAME" per line; a histogram or summary counts once. OTLP is the
allow-list of alloy-otlp, whose names Prometheus extends with a unit, so a reader is any name they start.
Prints a table per scrape job and fails when the unused names are not exactly UNUSED, the committed list that only
shrinks: a new unused metric is shown, alerted on or dropped from collection, not listed.
Usage: metric-inventory.py EXPORTED DASHBOARDS.json OTLP.json UNUSED OUT RULES.yaml..."""
import json
import re
import sys

import yaml

exported_file, dashboards_file, otlp_file, unused_file, out, *rule_files = sys.argv[1:]
WORD = re.compile(r"[A-Za-z_:][\w:]*")
jobs = {}
for line in open(exported_file):
    job, name = line.split()
    jobs.setdefault(name, job)
families, source = {}, {}
for name in jobs:
    base = re.sub(r"_(bucket|sum|count)$", "", name)
    family = base if base in jobs or base + "_bucket" in jobs else name
    families.setdefault(family, set()).add(name)
    source.setdefault(family, jobs[name])


def exprs(v):
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("expr", "query", "definition") and isinstance(x, str):
                yield x
            else:
                yield from exprs(x)
    elif isinstance(v, list):
        for x in v:
            yield from exprs(x)


shown = {w for e in exprs(json.load(open(dashboards_file))) for w in WORD.findall(e)}
alerted, records = set(), {}
for f in rule_files:
    for group in yaml.safe_load(open(f))["groups"]:
        for r in group["rules"]:
            if "record" in r:
                records.setdefault(r["record"], set()).update(WORD.findall(r["expr"]))
            else:
                alerted.update(WORD.findall(r["expr"]))
for readers in (shown, alerted):
    grown = True
    while grown:
        more = {w for r in records.keys() & readers for w in records[r]} - readers
        readers |= more
        grown = bool(more)
state = {}
for family, members in families.items():
    state[family] = "shown" if members & shown else "alerted" if members & alerted else "unused"
for name in json.load(open(otlp_file)):
    family = name.replace(".", "_")
    source[family] = "otlp (allow-list)"
    state[family] = ("shown" if any(w.startswith(family) for w in shown)
                     else "alerted" if any(w.startswith(family) for w in alerted) else "unused")
rows = {}
for family, s in state.items():
    rows.setdefault(source[family], {"shown": 0, "alerted": 0, "unused": 0})[s] += 1
print("| source | exported | shown on a dashboard | alerted only | unused |\n|---|---:|---:|---:|---:|")
total = {"shown": 0, "alerted": 0, "unused": 0}
for job, c in sorted(rows.items()):
    print(f"| {job} | {sum(c.values())} | {c['shown']} | {c['alerted']} | {c['unused']} |")
    total = {k: total[k] + c[k] for k in total}
print(f"| **all** | {sum(total.values())} | {total['shown']} | {total['alerted']} | {total['unused']} |")
unused = sorted(f for f, s in state.items() if s == "unused")
open(out, "w").write("".join(f"{source[f]} {f}\n" for f in unused))
listed = open(unused_file).read().split()
for name in sorted(set(unused) - set(listed)):
    print(f"FAIL: {name} ({source[name]}) is exported and neither shown nor alerted: use it or drop it from collection")
for name in sorted(set(listed) - set(unused)):
    print(f"FAIL: {name} is listed unused but is {state.get(name, 'no longer exported')}: delete its line")
sys.exit(1 if set(unused) != set(listed) or len(listed) != len(set(listed)) else 0)
