"""lenovo's nix-daemon builds stay bounded, swap included (nixos-config#109, #354), and so do the environment hosts' (acer, msi); lenovo's user slice has a ceiling (#353)."""

import pathlib
import re

import gate_probe
from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent



def size(v):
    units = {"K": 2**10, "M": 2**20, "G": 2**30}
    return int(v[:-1]) * units[v[-1]] if v and v[-1] in units else None


P = gate_probe.section("build-bounds")
lenovo = P["daemon"]["lenovo"] or {}
settings = P["settings"] or {}
check(settings.get("max-jobs") == 2 and settings.get("cores") == 2,
      f"lenovo builds at most 2 derivations at once, 2 cores each ({settings.get('max-jobs')}, {settings.get('cores')})")
high, cap = size(lenovo.get("MemoryHigh")), size(lenovo.get("MemoryMax"))
check(high is not None and cap is not None and high < cap,
      f"lenovo's nix-daemon is throttled before it is capped (MemoryHigh {lenovo.get('MemoryHigh')} < MemoryMax {lenovo.get('MemoryMax')})")
# measured on acer 2026-11-04: cargo-semver-checks 0.50.0, cores 2, max-jobs 1: memory.peak 6118 MiB, swap 0
measured = 6118 * 2**20
check(cap is not None and measured < cap,
      f"the measured cores-2 build peak (6118 MiB) fits under MemoryMax ({lenovo.get('MemoryMax')})")
swap = size(lenovo.get("MemorySwapMax"))
check(cap is not None and swap is not None and swap * 4 <= cap,
      f"lenovo's nix-daemon swap is at most a quarter of its MemoryMax ({lenovo.get('MemorySwapMax')}), as the user slice: zram is charged to no cgroup")
ram = 15.3 * 2**30
check(cap is not None and cap <= ram / 2,
      "MemoryMax leaves at least half of lenovo's 15.3 GiB to its services, the agents and the desktop")
# the deploy recipes' evaluations (scripts/nixwork_run.py) run beside the daemon in its slice, whose cap the budget counts
work = P["nixworkSlice"] or {}
check(lenovo.get("Slice") == "system-nixwork.slice" and work.get("MemoryMax") == lenovo.get("MemoryMax")
      and work.get("MemorySwapMax") == lenovo.get("MemorySwapMax"),
      f"lenovo's nix-daemon runs in system-nixwork.slice, capped as the daemon ({lenovo.get('Slice')}, {work})")
nixwork = (ROOT / "scripts/nixwork_run.py").read_text()
check("--slice={SLICE}" in nixwork and 'SLICE = "system-nixwork.slice"' in nixwork
      and size(re.search(r'"MemoryMax=([0-9]+[KMG])"', nixwork).group(1)) < (size(work.get("MemoryMax")) or 0),
      "the deploy recipes' unit is in that slice, under a cap below the slice's")
over = " ".join(P["failing"]["overRam"] or [])
check("system-nixwork.slice 6400M" in over and "nix-daemon.service" not in over,
      "the budget counts the slice's cap and not the daemon's inside it, so the 6400M is counted once")
# nixos-config#353: a client-side evaluation runs in the user slice, which the daemon cap does not hold
user = P["userSlice"] or {}
ucap, uswap = size(user.get("MemoryMax")), size(user.get("MemorySwapMax"))
# measured on lenovo while it still ran k3s, peaks since boot in GiB: k3s server 3.1, pods 1.7, system.slice
# without a build 0.9, kernel 0.6, the zram store 0.44; k3s is gone, so this is now an upper bound
control = (3.1 + 1.7 + 0.9 + 0.6 + 0.44) * 2**30
check(ucap is not None and ucap + control <= ram,
      f"the user ceiling ({user.get('MemoryMax')}) plus the measured control plane (6.7 GiB at its peaks) fits in lenovo's 15.3 GiB")
# measured: the idle sessions hold at most 4.6 GiB that cannot be dropped (anon plus shmem; the rest is file
# cache), and the largest user transient unit in a day of 829 peaked at 3.0 GiB
idle, unit = 4.6 * 2**30, 3.0 * 2**30
check(ucap is not None and idle + unit < ucap,
      "the idle sessions (4.6 GiB not reclaimable) plus the largest measured unit (3.0 GiB) fit under the ceiling")
check(ucap is not None and uswap is not None and uswap * 4 <= ucap,
      "the slice's swap is at most a quarter of its ceiling, as in the worker pools: zram is charged to no cgroup")
check("MemoryHigh" not in user,
      "the user slice has no MemoryHigh: a runaway reaches the limit and is killed instead of stalling every session")
# nixos-config#354: one budget (sam.memory): every MemoryMax plus the floors fits in the declared RAM, at evaluation
mem = P["memory"] or {}
floors = mem.get("floors") or {}
check(mem.get("ram") == "15667M" and {"adguardhome.service", "sshd.service"} <= set(floors),
      f"lenovo declares its RAM and floors for its DNS and sshd ({mem.get('ram')}, {sorted(floors)})")
units = mem.get("floorUnits") or {}
check(units.get("adguardhome") == floors.get("adguardhome.service") and units.get("sshd") == floors.get("sshd.service"),
      f"the floors reach the units as MemoryMin ({units})")
check(size(mem.get("systemSliceMin") or "") == sum(size(v) for v in floors.values()),
      f"system.slice's MemoryMin is the floors' sum ({mem.get('systemSliceMin')}): a child's floor holds only under its parent's")
fails = P["failing"] or {}
check(fails.get("lenovo") == [], f"lenovo fails no assertion {fails.get('lenovo')}")
check(any("exceed the RAM" in m for m in fails.get("overRam") or []),
      f"a floor raised past what the caps leave of the RAM fails evaluation {fails.get('overRam')}")
for host, bound in (("acer-swift", "6G"), ("msi-ms7758", "11G")):
    daemon = P["daemon"][host] or {}
    high, cap = size(daemon.get("MemoryHigh")), size(daemon.get("MemoryMax"))
    check(high is not None and cap is not None and high < cap <= size(bound),
          f"{host}, whose environments build in its daemon, bounds it at most {bound} ({daemon.get('MemoryHigh')}, {daemon.get('MemoryMax')})")
    jobs, cores = P["hostSettings"][host]["max-jobs"], P["hostSettings"][host]["cores"]
    check(daemon.get("CPUQuota") == f"{jobs * cores * 100}%",
          f"{host} caps the daemon's CPU at the {jobs} jobs x {cores} cores a guest's -j and --cores cannot lift ({daemon.get('CPUQuota')})")
finish()
