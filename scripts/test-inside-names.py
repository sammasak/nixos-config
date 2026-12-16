"""The cross-host half of the fleet contract: black-pi's inside-names probe covers exactly the tcp names on awake hosts
whose rendered firewall admits black-pi. Its facts come from flake-modules/probe-ported-checks.nix as a JSON file."""
import json
import pathlib
import re
import sys

from gate_probe import check, finish

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
L, FW, ADDR = P["listeners"], P["firewall"], P["addresses"]
RULE = re.compile(r"^iptables -w -A nixos-fw -s (\S+) -p (tcp|udp) --dport ([0-9]+) -j nixos-fw-accept$")
PI = "black-pi"


def admits_pi(e):
    fw = FW[e["host"]]
    sources = set(ADDR[PI]) | {P["lanCidr"]}
    return e["host"] == PI or e["port"] in fw[f"allowed{e['proto'].upper()}Ports"] or any(
        (m := RULE.match(line.strip())) and m[1] in sources and m[2] == e["proto"] and int(m[3]) == e["port"]
        for line in fw["extraCommands"].splitlines())


inside = sorted(n for n, e in {**L, "ntfy": P["ntfyEndpoint"]}.items()
                if e["proto"] == "tcp" and not P["sleeps"][e["host"]] and admits_pi(e))
check(sorted(P["insideNames"]) == inside and "ntfy" in inside,
      f"black-pi's inside-names job probes exactly the tcp names on awake hosts whose rendered firewall admits it "
      f"({sorted(P['insideNames'])} vs {inside})")

finish()
