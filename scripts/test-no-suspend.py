#!/usr/bin/env python3
"""sam.noSuspend (modules/core/no-suspend.nix) as the hosts render it: the roles that never sleep (homelab-server,
homelab-agent, runtime-host) turn it on for lenovo, acer-swift, msi-ms7758, asus-b460m and black-pi, whose
sleep.conf then refuses suspend, hibernate, hybrid sleep and suspend-then-hibernate; naked-pi keeps systemd's
defaults. Its assertion refuses a unit started by a sleep target, which would never run (seeded: a resume hook on
acer)."""

import gate_probe
from gate_probe import check, finish

P = gate_probe.section("no-suspend")
never = {"lenovo", "acer-swift", "msi-ms7758", "asus-b460m", "black-pi"}
refused = [f"{k}=false" for k in ("AllowSuspend", "AllowHibernation", "AllowHybridSleep", "AllowSuspendThenHibernate")]
check(set(P["hosts"]) == never | {"naked-pi"}, f"the probe reads the six hosts ({sorted(P['hosts'])})")
for host, h in sorted(P["hosts"].items()):
    lines = h["sleep"].splitlines()
    if host in never:
        check(h["enable"] and all(r in lines for r in refused), f"{host}: sleep.conf refuses every sleep ({lines})")
    else:
        check(not h["enable"] and not any(l.startswith("Allow") for l in lines),
              f"{host}: sam.noSuspend off, sleep.conf as systemd ships it ({lines})")
    hits = [m for m in h["failing"] if "sam.noSuspend" in m]
    check(hits == [], f"{host} fails no sam.noSuspend assertion ({hits})")
check(any("sam.noSuspend" in m and "resume-hook" in m for m in P["sleepHook"]),
      f"seeded: a unit wanted by suspend.target on acer fails ({P['sleepHook']})")

finish()
