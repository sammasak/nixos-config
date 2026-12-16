#!/usr/bin/env python3
"""The fleet's ports and listener addresses held to their definitions in the source tree (flake-modules/fleet-contract-check.nix
runs it as checks.x86_64-linux.fleet-contract-source): no file but modules/core/fleet.nix (and the rule unit tests'
series labels) names the ntfy or Loki port, no file names a listener by its evaluated address:port instead of its inside
name, the two Nix-less defaults (platform-record, scorecard) are the evaluated urls, only network.nix renders firewall
rules, and deferred-checks.py's text parse of fleet.nix names the evaluated hosts. Seeded cases must be caught.
Run: test-fleet-source.py SOURCE_TREE FACTS_JSON"""
import importlib.util
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(sys.argv[1])
FACTS = json.loads(pathlib.Path(sys.argv[2]).read_text())
SERIES_LABELS = "modules/homelab/monitoring/rules/tests/"
PAIR_ALLOWED = (
    "docs/records/",
    SERIES_LABELS,
    "pkgs/platform-record/platform_record.py",
    "pkgs/scorecard/scorecard.py",
)
LITERAL = re.compile(r"(?<![0-9.])([0-9]{1,3}(?:[.][0-9]{1,3}){3}:[0-9]+)(?![0-9])")
ALLOWED = {
    ("pkgs/platform-record/platform_record.py", "loki", 'LOKI_DEFAULT = "http://'),
    ("pkgs/scorecard/scorecard.py", "loki", 'DEFAULT_LOKI = "http://'),
}
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    if not ok:
        failures.append(what)


ports: dict[str, int] = FACTS["ports"]


def literals(files: list[tuple[str, str]]) -> list[tuple[str, int, str, str]]:
    found = []
    for path, text in files:
        if path.startswith(SERIES_LABELS):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for name, port in ports.items():
                if not re.search(rf"(?<![0-9]){port}(?![0-9])", line):
                    continue
                if path == "modules/core/fleet.nix" and line.strip() == f"port = {port};":
                    continue
                if any((path, name) == (p, k) and marker in line for p, k, marker in ALLOWED):
                    continue
                found.append((path, n, name, line.strip()))
    return found


def pair_literals(files: list[tuple[str, str]], table: dict[str, str]) -> list[tuple[str, int, str, str]]:
    found = []
    for path, text in files:
        if path == "flake.lock" or path.startswith(PAIR_ALLOWED):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in LITERAL.finditer(line):
                if m[1] in table:
                    found.append((path, n, m[1], table[m[1]]))
    return found


every = sorted(
    (str(p.relative_to(ROOT)), p.read_text(errors="ignore"))
    for p in ROOT.rglob("*")
    if p.is_file() and ".git" not in p.relative_to(ROOT).parts
)
files = [(p, t) for p, t in every if not p.endswith(".md") and p != "flake.lock"]
check(len(files) > 100 and any(p == "modules/core/fleet.nix" for p, _ in files), f"the tree is read ({len(files)} files)")
fleet = dict(files)["modules/core/fleet.nix"]
check(all(f"port = {port};" in fleet for port in ports.values()), "modules/core/fleet.nix defines both ports")
hits = literals(files)
check(hits == [], "a file but fleet.nix names the ntfy or Loki port: " + "; ".join(f"{p}:{n} ({k}) {text}" for p, n, k, text in hits))
for path, name, marker in ALLOWED:
    lines = [ln for ln in dict(files).get(path, "").splitlines() if re.search(rf"(?<![0-9]){ports[name]}(?![0-9])", ln)]
    check(len(lines) == 1 and marker in lines[0], f"allowlisted {path} names the {name} port on its one marked line only")
seeded = literals(files + [("modules/homelab/x.nix", f'  listen = ":{ports["ntfy"]}";'),
                           ("pkgs/platform-record/platform_record.py", f'READY = "http://loki:{ports["loki"]}/ready"'),
                           (SERIES_LABELS + "x.yaml", f'instance="loki.fleet.sammasak.dev:{ports["loki"]}"')])
check([(p, k) for p, _, k, _ in seeded] == [("modules/homelab/x.nix", "ntfy"), ("pkgs/platform-record/platform_record.py", "loki")],
      f"seeded: a module naming the ntfy port and a second Loki literal in the allowlisted script are found, a rule "
      f"test's series label is not ({seeded})")

table: dict[str, str] = {}
for pair in sorted(FACTS["pairs"], key=lambda p: p["name"]):
    table[pair["literal"]] = f'{table[pair["literal"]]} or {pair["name"]}' if pair["literal"] in table else pair["name"]
check(len(table) >= 10 and all(".fleet." in n for n in table.values()), f"the evaluated listener pairs are read ({len(table)})")
named = pair_literals(every, table)
check(named == [], "a file names a listener by its address:port: "
      + "; ".join(f"{p}:{n} names {lit}, use its inside name {name}" for p, n, lit, name in named))
lit = next(iter(table))
seeded_pairs = pair_literals([("docs/x.md", f"curl http://{lit}/ready"), ("docs/records/x.md", f"ran http://{lit}/")], table)
check([(p, x) for p, _, x, _ in seeded_pairs] == [("docs/x.md", lit)],
      f"seeded: a runbook naming {lit} is found, a dated record is not ({seeded_pairs})")

helper = dict(files)["pkgs/platform-record/platform_record.py"]
check(f'LOKI_DEFAULT = "{FACTS["lokiUrl"]}"' in helper, f"platform-record's default Loki is {FACTS['lokiUrl']}")
scorecard = dict(files)["pkgs/scorecard/scorecard.py"]
check(f'DEFAULT_LOKI = "{FACTS["lokiUrl"]}"' in scorecard and f'DEFAULT_PROMETHEUS = "{FACTS["prometheus"]}"' in scorecard,
      f"the scorecard's defaults are {FACTS['lokiUrl']} and {FACTS['prometheus']}")
renderers = sorted(p for p, t in files if p.endswith(".nix") and "mkDualBackendFirewall" in t)
check(renderers == ["lib/firewall.nix", "modules/core/network.nix"],
      f"only network.nix renders firewall rules; a module opening a lan port sets sam.firewall.lanPorts ({renderers})")
spec = importlib.util.spec_from_file_location("deferred_checks", ROOT / "scripts" / "deferred-checks.py")
assert spec and spec.loader
deferred_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deferred_checks)
check(deferred_checks.fleet_hosts(ROOT) == set(FACTS["hosts"]),
      f"deferred-checks.py's text parse of fleet.nix names {sorted(deferred_checks.fleet_hosts(ROOT))}, sam.fleet.hosts "
      f"{sorted(FACTS['hosts'])}")

for f in failures:
    print(f"FAIL: {f}", file=sys.stderr)
if failures:
    sys.exit(1)
print("fleet-contract-source: the tree names the fleet's ports and listeners only through sam.fleet")
