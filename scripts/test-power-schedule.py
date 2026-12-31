"""The work-hours power windows (modules/core/power-schedule.nix) as each host renders them: lenovo, the always-on
waker, sends every host whose fleet entry has a power window its Wake-on-LAN packet at the window's wake, each such host
arms Wake-on-LAN on its fleet interface and powers itself off at its off, unless its fleet entry sets
alwaysOnUntilOwnerSays (kept on by the owner: still woken and still armed, never powered off, so the first poweroff
after the owner turns it back off is woken, #2316), and no other host gets any of these units.
asus alone unbinds its xHCI controller on poweroff, or it boots again.
Both edges come from the fleet's one night (sam.fleet.night): the windows' off and wake on their days, and the quiet
hosts' night-quiet units every night (scripts/test-night-quiet.py tests their decision). The assertions refuse a window
on a host that is not marked sleeps, a waker on a sleeping host, a window host whose NIC's Wake-on-LAN is turned off,
a host both windowed and quiet, a quiet Pi, and a quiet host that disables intel_pstate. The GC (a month's first
week) and optimise (daily) slots fall a third and two thirds into each window on its wake days; a window they cannot be placed in fails at evaluation."""

import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

from gate_probe import check, finish



P = json.loads(pathlib.Path(sys.argv[1]).read_text())
awake = "modules/core/fleet.nix: asus-b460m has a power window, so it is off by plan: set sleeps = true on its entry."
sleeper = ("sam.powerSchedule.waker runs only on an always-on host; msi-ms7758 sleeps (modules/core/fleet.nix), "
           "so it would miss the wakes.")
nowol = ("asus-b460m has a power window on eno1 (modules/core/fleet.nix), so it needs "
         "networking.interfaces.eno1.wakeOnLan.enable (WakeOnLan=magic in its 40-eno1.link, which udev applies), or no "
         "wake reaches it.")
both = "modules/core/fleet.nix: msi-ms7758 has both a power window and a quiet night; a host is either off or throttled through the night."
pi = ("modules/core/fleet.nix: black-pi is an ARM board, fanless, with no Wake-on-LAN NIC or intel_pstate: it declares "
      "neither a power window nor a quiet night.")
pstate = "acer-swift is quiet through the night with driver intel_pstate (modules/core/fleet.nix), so it must be an x86_64 Intel host"
KNOWN = {"asIs", "acrossMidnight", "noDays", "everyDay", "seconds", "awake", "sleepingWaker", "noWol",
         "quietWithWindow", "quietPi", "quietNoPstate"}

S = P["seeded"]
check(set(S) == set(P["seedNames"]) <= KNOWN, f"this part evaluates exactly its seeds {sorted(S)}")
if "asIs" in S:
    check(S["asIs"], "msi's window as it is renders its slots")
for seed, what in [("acrossMidnight", "a window across midnight"), ("noDays", "a wake without its days"),
                   ("everyDay", "a wake whose days are not weekdays"), ("seconds", "an off with seconds")]:
    if seed in S:
        check(not S[seed], f"seeded: {what} fails at evaluation")
for seed, message, what in [("awake", awake, "a power window on a host not marked sleeps"),
                            ("sleepingWaker", sleeper, "the waker on msi, a sleeping host"),
                            ("noWol", nowol, "asus on duty without eno1's Wake-on-LAN"),
                            ("quietWithWindow", both, "msi both windowed and quiet"),
                            ("quietPi", pi, "a quiet black-pi")]:
    if seed in S:
        check(message in S[seed], f"seeded: {what} fails ({S[seed]})")
if "quietNoPstate" in S:
    check(any(m.startswith(pstate) for m in S["quietNoPstate"]),
          f"seeded: acer with intel_pstate=disable fails ({S['quietNoPstate']})")
if "units" not in P:
    finish()

check(set(P["allSeeds"]) == KNOWN and sorted(sum(P["chunks"], [])) == sorted(P["allSeeds"]),
      f"the seeds the checks evaluate are exactly the ones this test reads, each in exactly one seed check "
      f"({sorted(set(P['allSeeds']) ^ KNOWN)}, chunks {P['chunks']})")
units, fleet, F = P["units"], P["fleet"], P["failing"]
windowed = {n: h["power"] for n, h in fleet.items() if h["power"]}
on_duty = {n for n, h in fleet.items() if h["alwaysOnUntilOwnerSays"]}
check(set(windowed) == {"msi-ms7758", "asus-b460m"}, f"msi-ms7758 and asus-b460m have a power window ({sorted(windowed)})")


def prefix(name):
    return name.split("-")[0]


# the waker: lenovo alone, one wake per window host, at its wake and with its MAC, no catch-up of a missed tick
lenovo = units["lenovo"]
for name, w in windowed.items():
    service, timer = lenovo.get(f"{prefix(name)}-wake.service", ""), lenovo.get(f"{prefix(name)}-wake.timer", "")
    check(f"wakeonlan {w['mac']}" in service and "Type=oneshot" in service,
          f"lenovo's {prefix(name)}-wake sends {name}'s Wake-on-LAN packet to {w['mac']}")
    check(f"OnCalendar={w['wake']}" in timer and "Persistent=false" in timer and "WantedBy=timers.target" in timer,
          f"lenovo's {prefix(name)}-wake.timer fires at {w['wake']} and does not catch up")
wakes = sorted(u for h, us in units.items() for u in us if "-wake." in u and h != "lenovo")
check(wakes == [], f"no host but lenovo sends a wake ({wakes})")

# the poweroff: each window host its own, at its off; nothing on any other host
for host, us in units.items():
    mine = sorted(u for u in us if "-scheduled-shutdown." in u)
    if host in windowed and host not in on_duty:
        timer = us.get(f"{prefix(host)}-scheduled-shutdown.timer", "")
        check(mine == [f"{prefix(host)}-scheduled-shutdown.service", f"{prefix(host)}-scheduled-shutdown.timer"]
              and re.findall(r"^OnCalendar=(.*)$", timer, re.M) == windowed[host]["offCalendar"] and "Persistent=false" in timer
              and "systemctl poweroff" in us[f"{prefix(host)}-scheduled-shutdown.service"],
              f"{host} powers itself off at {windowed[host]['offCalendar']} ({mine})")
    else:
        check(mine == [], f"{host} has no scheduled poweroff ({mine})")

def next_occurrences(calendars, iterations=2, base="2026-11-21 10:00:00"):
    result = subprocess.run(
        ["systemd-analyze", "calendar", f"--base-time={base} UTC",
         f"--iterations={iterations}", *([calendars] if isinstance(calendars, str) else calendars)],
        capture_output=True, text=True, check=True, timeout=10,
        env={**os.environ, "TZ": "UTC0", "LC_ALL": "C"},
    )
    return sorted(set(re.findall(
        r"(?:Next elapse|Iteration #\d+): \w{3} (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) UTC",
        result.stdout,
    )))[:iterations]


night_start = P["night"]["start"] + ":00"
weekend = [("2026-11-21", night_start), ("2026-11-22", night_start)]
weekdays = [("2026-11-23", night_start), ("2026-11-24", night_start)]
check(next_occurrences(windowed["asus-b460m"]["off"]) == weekend,
      "a manual ASUS weekend wake still shuts down Saturday and Sunday nights")
check(next_occurrences("Mon-Fri " + P["night"]["start"]) == weekdays,
      "seeded: weekday-only shutdown misses both weekend nights")
check(next_occurrences(windowed["msi-ms7758"]["off"]) == weekdays,
      "MSI retains its weekday-only shutdown policy")
check(next_occurrences(windowed["asus-b460m"]["offCalendar"], base="2027-01-09 10:00:00")
      == [("2027-01-09", night_start), ("2027-01-10", night_start)],
      "the ASUS poweroff timer still shuts down Saturday and Sunday nights")
check(next_occurrences(windowed["msi-ms7758"]["offCalendar"], base="2027-01-09 10:00:00")
      == [("2027-01-11", night_start), ("2027-01-12", night_start)],
      "the MSI poweroff timer keeps its weekday-only shutdown policy")
for name, after in [("msi-ms7758", "2027-01-04"), ("asus-b460m", "2027-01-02")]:
    check(next_occurrences(windowed[name]["offCalendar"], 3, "2026-12-31 19:00:00")
          == [("2027-01-01", "01:00:00"), ("2027-01-01", night_start), (after, night_start)],
          f"{name} skips the 31 Dec night start, powers off at 01:00 on 1 Jan 2027, then as before")
for name, window in windowed.items():
    wake_time = window["wake"].split()[-1] + ":00"
    check(next_occurrences(window["wake"]) == [("2026-11-23", wake_time), ("2026-11-24", wake_time)],
          f"{name} still has no automatic weekend wake")

slots = P["storeSlots"]
for name, window in windowed.items():
    wake, off = (window[edge].split()[-1] + ":00" for edge in ("wake", "off"))
    runs = {}
    for kind in ("gc", "optimise"):
        runs[kind] = times = next_occurrences(slots[name][kind][0], 10)
        check(len(slots[name][kind]) == 1 and len(times) == 10
              and all(wake < t < off and datetime.date.fromisoformat(d).weekday() < 5 for d, t in times),
              f"{name}'s {kind} runs inside its window on weekdays ({slots[name][kind]}: {times})")
    check([d for d, _ in runs["optimise"][:5]] == ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"],
          f"{name}'s optimise runs once on each window day ({runs['optimise'][:5]})")
    check([d for d, _ in runs["gc"]] == ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07",
                                         "2027-01-01", "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"],
          f"{name}'s GC runs only on the window days of a month's first week ({runs['gc']})")
    check(runs["gc"][0][1] != runs["optimise"][0][1], f"{name}'s GC and optimise start apart ({runs['gc'][0]}, {runs['optimise'][0]})")
for name in set(slots) - set(windowed):
    check(slots[name]["optimise"] == ["weekly"] and slots[name]["gc"] in (["monthly"], ["weekly"]),
          f"{name} keeps the fleet's calendars ({slots[name]})")


# Wake-on-LAN armed by each window host on its fleet interface by upstream's wakeOnLan (.link); no wol unit anywhere
for host, us in units.items():
    wol = sorted(u for u in us if u.startswith("wol-"))
    links = {n: open(path).read() for n, path in P["links"][host].items()}
    armed = sorted(n for n, text in links.items() if "WakeOnLan=" in text)
    check(wol == [], f"{host} has no wol- unit: upstream's .link arms Wake-on-LAN ({wol})")
    if host in windowed:
        nic = windowed[host]["interface"]
        link = links.get(f"40-{nic}.link", "")
        check(armed == [f"40-{nic}.link"] and f"OriginalName={nic}" in link and "WakeOnLan=magic" in link,
              f"{host} arms Wake-on-LAN on {nic} in its .link, on duty too ({armed})")
    else:
        check(armed == [], f"{host} arms no Wake-on-LAN ({armed})")

# asus's xHCI unbind (hosts/asus-b460m/configuration.nix): on poweroff only, and on no other host
for host, hooks in P["shutdownHooks"].items():
    if host == "asus-b460m":
        text = open(hooks["asus-xhci-unbind"]).read() if "asus-xhci-unbind" in hooks else ""
        check('[ "$1" = poweroff ] || exit 0' in text
              and "echo 0000:00:14.0 > /sys/bus/pci/drivers/xhci_hcd/unbind" in text,
              f"asus-b460m unbinds xhci_hcd from 0000:00:14.0 on poweroff only ({sorted(hooks)})")
    else:
        check("asus-xhci-unbind" not in hooks, f"{host} has no xHCI unbind hook ({sorted(hooks)})")

# assertions: clean on the real hosts, each seeded break fails with its message
power = [m for h in ("lenovo", "msi", "asus") for m in F[h] if "power" in m or "powerSchedule" in m]
check(power == [], f"lenovo, msi and asus fail no power-window assertion ({power})")

# the night: one fact, two behaviours
night = P["night"]
check(all(w["off"].endswith(" " + night["start"]) and w["wake"].split()[-1] >= night["end"] for w in windowed.values()),
      f"every power window powers off at the fleet's night start and wakes after its end ({night['start']}-{night['end']}): {windowed}")
quiet = {n: h["quiet"] for n, h in fleet.items() if h["quiet"]}
check(set(quiet) == {"lenovo-21CB001PMX", "acer-swift"} and all(q["driver"] == "intel_pstate" for q in quiet.values()),
      f"lenovo and acer-swift are quiet at night, by intel_pstate ({quiet})")
config_of = {"lenovo-21CB001PMX": "lenovo"}
for host, us in units.items():
    mine = sorted(u for u in us if u.startswith("night-quiet"))
    name = next((n for n, c in config_of.items() if c == host), host)
    if name in quiet:
        pct = quiet[name]["maxPerfPct"]
        args = f"-night-quiet.py {night['start']} {night['end']} {pct}"
        boot, edge, timer = us.get("night-quiet.service", ""), us.get("night-quiet-edge.service", ""), us.get("night-quiet-edge.timer", "")
        check(all("/bin/python3 -I /nix/store/" in u for u in (boot, edge)),
              f"{host} runs the night-quiet port under python3 -I ({mine})")
        check(mine == ["night-quiet-edge.service", "night-quiet-edge.timer", "night-quiet.service"]
              and args in boot and "RemainAfterExit=true" in boot and "WantedBy=multi-user.target" in boot
              and args in edge and "RemainAfterExit" not in edge
              and f"OnCalendar=*-*-* {night['start']}:00" in timer and f"OnCalendar=*-*-* {night['end']}:00" in timer
              and "Persistent=false" in timer,
              f"{host} sets its CPU from the clock at boot and at both edges of the night, to {pct} % ({mine})")
    else:
        check(mine == [], f"{host} has no night-quiet unit ({mine})")
quietfails = [m for h in ("lenovo", "msi", "asus") for m in F[h] if "quiet" in m]
check(quietfails == [], f"lenovo, msi and asus fail no quiet-night assertion ({quietfails})")

finish()
