#!/usr/bin/env python3
"""sam.noSuspend (modules/core/no-suspend.nix) as the hosts render it: every host with a role that never sleeps
(homelab-server, homelab-agent, runtime-host) turns it on, and its sleep.conf refuses suspend, hibernate, hybrid sleep
and suspend-then-hibernate; any other host keeps systemd's defaults. Its assertion refuses what this repo hangs off a
sleep target, which would never run (seeded: a service, a timer behind mkIf and mkAfter, a sleep target's wants, a
resume command); nixpkgs' own hooks are not counted, even on a unit a repo module touches (thinkfan-sleep on lenovo)."""

import gate_probe
from gate_probe import check, finish

P = gate_probe.section("no-suspend")
never_sleeping = {"homelab-server", "homelab-agent", "runtime-host"}
refused = [f"{k}=false" for k in ("AllowSuspend", "AllowHibernation", "AllowHybridSleep", "AllowSuspendThenHibernate")]
on = {host for host, h in P["hosts"].items() if never_sleeping & set(h["roles"])}
check(on and on != set(P["hosts"]), f"some hosts never sleep, some may ({sorted(on)})")
for host, h in sorted(P["hosts"].items()):
    lines = h["sleep"].splitlines()
    if host in on:
        check(h["enable"] and all(r in lines for r in refused), f"{host}: sleep.conf refuses every sleep ({lines})")
    else:
        check(not h["enable"] and not any(line.startswith("Allow") for line in lines),
              f"{host}: sam.noSuspend off, sleep.conf as systemd ships it ({lines})")
    hits = [m for m in h["failing"] if "sam.noSuspend" in m]
    check(hits == [], f"{host} fails no sam.noSuspend assertion ({hits})")

S = P["seeded"]
for seed, unit in [("service", "resume-hook.service"), ("wrappedTimer", "resume-timer.timer"),
                   ("targetWants", "suspend.target"), ("resumeCommands", "powerManagement.resumeCommands")]:
    check(any("sam.noSuspend" in m and unit in m for m in S[seed]), f"seeded {seed}: {unit} fails ({S[seed]})")
hits = [m for m in S["upstreamHookTouched"] if "sam.noSuspend" in m]
check(hits == [], f"seeded: a repo setting on nixpkgs' thinkfan-sleep does not fail ({hits})")

finish()
