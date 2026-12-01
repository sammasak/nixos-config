#!/usr/bin/env python3
"""The Pis' SD-card boot (modules/hardware/pi-sd-image.nix) as each host renders it: black-pi and naked-pi alone enable
it and boot extlinux from the root label with four generations; root is locked by store-path commands only; the GC,
store, build and journal limits are the one Pi set, naked-pi's 1 GiB board keeping one core. Seeded: naked-pi with
the module off fails rf-lab's root-lock assertion."""

import re

import gate_probe
from gate_probe import check, finish

GiB = 1024 ** 3

P = gate_probe.section("pi-sd-image")
hosts = P["hosts"]
pis = {"black-pi", "naked-pi"}
check({n for n, h in hosts.items() if h["enable"]} == pis, f"black-pi and naked-pi alone enable it ({sorted(n for n, h in hosts.items() if h['enable'])})")
for n, h in sorted(hosts.items()):
    check(h["configurationLimit"] == 4 and h["systemdBootLimit"] == 4, f"{n}: four boot generations")
    if n not in pis:
        check(not h["extlinux"] and h["lock"] == "", f"{n}: no extlinux, no root lock")
        continue
    check(h["extlinux"] and h["root"] == "/dev/disk/by-label/NIXOS_SD", f"{n}: extlinux, root by label")
    check(h["firmware"], f"{n}: redistributable firmware on")
    commands = re.findall(r"(?:\$\(|\| |^\s*)(\S+)", h["lock"], re.M)
    check("usermod -p '!' root" in h["lock"] and all(c.startswith("/nix/store/") or c in {"if", "fi", "then"} for c in commands),
          f"{n}: root locked while empty, every command a store path ({commands})")
    check(h["gc"] == {"dates": ["weekly"], "options": "--delete-older-than 7d"}, f"{n}: weekly GC of 7 days ({h['gc']})")
    cores = 1 if n == "naked-pi" else 2
    check(h["settings"] == {"min-free": 3 * GiB, "max-free": 8 * GiB, "max-jobs": 1, "cores": cores},
          f"{n}: min-free 3G, max-free 8G, one job, {cores} cores ({h['settings']})")
    check(h["journal"] == "200M", f"{n}: journal capped at 200M ({h['journal']})")

check(any(m.startswith("role rf-lab: the SD image ships root with an empty password") for m in P["offOnNakedPi"]),
      f"seeded: naked-pi with the module off fails ({P['offOnNakedPi']})")

finish()
