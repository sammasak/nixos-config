"""What no host may do on its own: run tailscale without homelab.tailscale (modules/homelab/tailscale.nix, whose own
check the gate expects on lenovo alone), or render a Windows Boot Manager GRUB entry without sam.hardware.windowsDualBoot
(modules/hardware/windows-dual-boot.nix, whose check the gate expects on msi-ms7758 and asus-b460m alone). Every host
runs this check, so a host that bypasses either module is caught on its own facts; each seeded break must be reported.
The facts come from the host as a JSON file."""

import json
import sys
from typing import Any

OWNER = "modules/core/test-host-negatives.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(P: dict[str, Any]) -> list[str]:
    out = []
    if P["tailscale"] and not P["tailscaleModule"]:
        out.append("services.tailscale runs without homelab.tailscale")
    if P["windowsEntry"] and not P["windowsDualBoot"]:
        out.append("a Windows Boot Manager entry without sam.hardware.windowsDualBoot")
    return out


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    found = problems(P)
    check(found == [], f"this host runs tailscale only through its module and has a Windows entry only through its option ({found})")
    seeds = {
        "tailscale started directly": {"tailscale": True, "tailscaleModule": False},
        "a hand-written Windows entry": {"windowsEntry": True, "windowsDualBoot": False},
    }
    for name, change in seeds.items():
        check(problems({**P, **change}) != [], f"seeded: {name} is reported")
    check(problems({**P, "tailscale": True, "tailscaleModule": True, "windowsEntry": True, "windowsDualBoot": True}) == [],
          "the modules' own use of both is not reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
