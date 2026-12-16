#!/usr/bin/env python3
"""Power settings as the hosts render them from their roles.

sam.noSuspend (modules/core/no-suspend.nix): every host with a role that never sleeps (homelab-server, homelab-agent,
runtime-host) refuses suspend and hibernation in sleep.conf and ignores the lid switch in logind (three Handle keys), which implies no hybrid sleep or suspend-then-hibernate;
any other host keeps systemd's defaults. Its assertion refuses what a module outside nixpkgs hangs off a sleep target,
where it would never run: the wantedBy, requiredBy or upheldBy of a service, socket, timer, path, target, slice, mount,
automount or systemd.units entry, each definition merged on its own through the option's type (mkIf, mkAfter or
mkMerge on the entry or a field resolve; an entry behind mkIf false is skipped; a mkForce in another definition is not
applied, so it still fails; a unit the system leaves with enable = false is skipped, wherever enable is set), a sleep
target's wants, requires or upholds, an etc entry defined outside nixpkgs that the system links to a
systemd/system-sleep target or the whole directory, and resumeCommands. Each kind is seeded. nixpkgs' own
hooks are not counted, even on a unit a repo module touches (thinkfan-sleep on lenovo), nor is powerDownCommands, which
also runs at shutdown, nor the [Install] section of a systemd.packages unit, which NixOS does not link.

sam.hangWatchdog (modules/core/hang-watchdog.nix): armed at 2min, 5min across a reboot, on the homelab-server and
runtime-host hosts only.

The laptop role (modules/roles/laptop.nix): power-profiles-daemon, upower, the home Wi-Fi profile, the tray applet on a
desktop boot only, and sam.thermal (modules/hardware/thermal.nix): thinkfan on a ThinkPad, thermald otherwise,
cpu-power-tuning at boot for a non-default EPP; none of it on another host. thermal.nix refuses an EPP on a host that
may suspend, since nothing applies it again after a resume."""

import json
import pathlib
import sys

from gate_probe import check, finish

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
KNOWN = {"service", "wrappedTimer", "unitsEdge", "targetHook", "mountHook", "mountWrapped", "mountElementWrapped",
         "sleepDir", "targetWants", "sleepScript", "sleepScriptTarget", "splitEnable", "resumeCommands",
         "upstreamHookTouched", "upstreamResume", "sleepScriptOff", "disabledUnit", "shutdownHook", "thermalSleeps"}

if "hosts" in P:
    check(set(P["allSeeds"]) == KNOWN and sorted(sum(P["chunks"], [])) == sorted(P["allSeeds"]),
          f"the seeds the checks evaluate are exactly the ones this test reads, each in exactly one seed check "
          f"({sorted(set(P['allSeeds']) ^ KNOWN)}, chunks {P['chunks']})")
    H = P["hosts"]
    never_sleeping = {"homelab-server", "homelab-agent", "runtime-host"}
    watched = {"homelab-server", "runtime-host"}
    refused = ["AllowSuspend=false", "AllowHibernation=false"]
    lid_keys = ["HandleLidSwitch", "HandleLidSwitchExternalPower", "HandleLidSwitchDocked"]
    on = {host for host, h in H.items() if never_sleeping & set(h["roles"])}
    laptops = {host for host, h in H.items() if "laptop" in h["roles"]}
    check(on, f"some hosts never sleep; each host is checked against its roles below, sleeping or not ({sorted(on)})")
    check(laptops and laptops != set(H), f"some hosts are laptops, some are not ({sorted(laptops)})")
    check(any(H[host]["thermal"]["platform"] == "thinkpad" for host in laptops)
          and any(H[host]["thermal"]["energyPerformancePreference"] != "default" for host in laptops),
          "the laptops cover thinkfan and cpu-power-tuning")

    for host, h in sorted(H.items()):
        lines = h["sleep"].splitlines()
        if host in on:
            check(h["noSuspend"] and all(r in lines for r in refused), f"{host}: sleep.conf refuses every sleep ({lines})")
            check(h["lid"] == dict.fromkeys(lid_keys, "ignore"), f"{host}: logind ignores the lid switch ({h['lid']})")
        else:
            check(not h["noSuspend"] and not any(line.startswith("Allow") for line in lines),
                  f"{host}: sam.noSuspend off, sleep.conf as systemd ships it ({lines})")
        hits = [m for m in h["failing"] if "sam.noSuspend" in m or "sam.thermal" in m]
        check(hits == [], f"{host} fails no sam.noSuspend or sam.thermal assertion ({hits})")

        want = {"runtime": "2min", "reboot": "5min"} if watched & set(h["roles"]) else {"runtime": None, "reboot": None}
        check(h["watchdog"] == want, f"{host}: watchdog {h['watchdog']}, expected {want}")

        t = h["thermal"]
        if host in laptops:
            check(h["powerProfiles"] and h["upower"] and h["homeWifi"] and h["nmApplet"] == h["desktop"],
                  f"{host}: power-profiles-daemon, upower, home-wifi, nm-applet only on a desktop boot")
            thinkpad = t["platform"] == "thinkpad"
            check(t["enable"] and t["thinkfan"] == thinkpad and t["thermald"] == (not thinkpad),
                  f"{host}: thinkfan on a ThinkPad, thermald otherwise ({t['platform']})")
            epp = t["energyPerformancePreference"]
            if epp == "default":
                check(t["tuning"] is None, f"{host}: no cpu-power-tuning for the default EPP")
            else:
                check(t["tuning"] is not None and t["tuning"]["wantedBy"] == ["multi-user.target"]
                      and f"echo {epp} >" in t["tuning"]["script"],
                      f"{host}: cpu-power-tuning writes {epp} once at boot ({t['tuning'] and t['tuning']['wantedBy']})")
        else:
            check(not (t["enable"] or t["thinkfan"] or t["thermald"] or t["tuning"] or h["powerProfiles"]),
                  f"{host}: no laptop power or fan control ({t}, power-profiles-daemon {h['powerProfiles']})")

S = P["seeded"]
check(set(S) == set(P["seedNames"]) <= KNOWN, f"this part evaluates exactly its seeds {sorted(S)}")
for seed, unit in [("service", "resume-hook.service"), ("wrappedTimer", "resume-timer.timer"),
                   ("unitsEdge", "resume-unit.service"), ("targetHook", "resume-sync.target"),
                   ("mountHook", "the mount on /run/resume-seed"),
                   ("mountWrapped", "the mount on /run/resume-wrapped"),
                   ("mountElementWrapped", "the mount on /run/resume-element"),
                   ("sleepDir", "environment.etc.systemd/system-sleep."), ("targetWants", "suspend.target"),
                   ("sleepScript", "systemd/system-sleep/resume-script"),
                   ("sleepScriptTarget", "environment.etc.resume-renamed"),
                   ("splitEnable", "resume-split.service"), ("splitEnable", "environment.etc.resume-split-script"),
                   ("resumeCommands", "powerManagement.resumeCommands")]:
    if seed in S:
        check(any("sam.noSuspend" in m and unit in m for m in S[seed]), f"seeded {seed}: {unit} fails ({S[seed]})")
for seed, what in [("upstreamHookTouched", "a repo setting on nixpkgs' thinkfan-sleep"),
                   ("upstreamResume", "a resumeCommands defined inside nixpkgs"),
                   ("sleepScriptOff", "a system-sleep script and a mount behind mkIf false"),
                   ("disabledUnit", "a unit with enable = false, which NixOS does not link"),
                   ("shutdownHook", "powerDownCommands, which also runs at shutdown")]:
    if seed in S:
        hits = [m for m in S[seed] if "sam.noSuspend" in m]
        check(hits == [], f"seeded: {what} does not fail ({hits})")
if "thermalSleeps" in S:
    check(any("sam.thermal.energyPerformancePreference" in m for m in S["thermalSleeps"]),
          f"seeded: acer's EPP on a host that may suspend fails ({S['thermalSleeps']})")


finish()
