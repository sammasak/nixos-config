#!/usr/bin/env python3
"""What of the fleet contract needs more than one host's evaluation (the rest is flake-modules/fleet-contract-check.nix):
black-pi's inside-names probe covers exactly the tcp names on awake hosts whose rendered firewall admits it, and
flake-modules/hosts.nix with asus-b460m removed fails lenovo's machines assertion (a copied tree, evaluated again)."""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import gate_probe
from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
P = gate_probe.section("fleet-contract")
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

tracked = [p for p in subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], check=True, stdout=subprocess.PIPE,
                                     text=True).stdout.split("\0") if p]
with tempfile.TemporaryDirectory() as tmp:
    for p in tracked:
        src = ROOT / p
        if src.is_file():
            (pathlib.Path(tmp) / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, pathlib.Path(tmp) / p)
    table = pathlib.Path(tmp) / "flake-modules/hosts.nix"
    lines = table.read_text().splitlines(keepends=True)
    kept = [line for line in lines if not line.lstrip().startswith("asus-b460m = ")]
    check(len(kept) == len(lines) - 1, "seeded: asus-b460m's entry is removed from the copied hosts.nix")
    table.write_text("".join(kept))
    expr = (f'let c = (builtins.getFlake "path:{tmp}").nixosConfigurations.lenovo.config; '
            'in map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions)')
    r = subprocess.run(["nix", "eval", "--impure", "--json", "--expr", expr], capture_output=True, text=True, check=False,
                       env=dict(os.environ))
    out = r.stdout + r.stderr
    check(r.returncode == 0 and "sam.herdr.machines targets acer-swift msi-ms7758 asus-b460m, not the runtime hosts" in out,
          f"seeded: asus-b460m removed from hosts.nix fails lenovo's machines assertion ({out[-400:]!r})")

finish()
