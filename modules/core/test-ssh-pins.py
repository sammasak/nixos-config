"""The host's rendered ssh_known_hosts and ssh_config (modules/core/ssh-known-hosts.nix): every name and address of
each deploy node is pinned to its verified key alone, loopback to the host's own key alone, and the client fails
closed. A seeded host's facts (flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts come from the module as a JSON file."""

import json
import sys
from typing import Any

OWNER = "modules/core/test-ssh-pins.py"
LOOPBACK = ["localhost", "127.0.0.1", "::1"]
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(c: dict[str, Any], pins: dict[str, Any], own: str | None) -> set[str]:
    keys: dict[str, set[str]] = {}
    for line in c["knownHosts"].splitlines():
        parts = line.split()
        if len(parts) >= 3 and not line.startswith("#"):
            for name in parts[0].split(","):
                keys.setdefault(name, set()).add(" ".join(parts[1:3]))
    found = set()
    for d, p in pins.items():
        if any(keys.get(n) != {p["key"]} for n in p["names"]):
            found.add("unpinned")
    want = {pins[own]["key"]} if own else None
    if any(keys.get(n) != want for n in LOOPBACK):
        found.add("loopback")
    strict, update, block = [], [], None
    for line in c["sshConfig"].splitlines():
        words = line.split()
        if len(words) >= 2 and words[0].lower() in ("host", "match"):
            block = words[1:]
        elif len(words) >= 2 and words[0].lower() == "stricthostkeychecking":
            strict.append((block, words[1].lower()))
        elif len(words) >= 2 and words[0].lower() == "updatehostkeys":
            update.append(words[1].lower())
    if not strict or any(v != "yes" for _, v in strict) or ["*"] not in [b for b, _ in strict] or update != ["no"]:
        found.add("open")
    return found


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    got = problems(P, P["pins"], P["own"])
    planted = set(P["planted"])
    check(got == planted, ("seeded, each planted break caught: " if planted else "") + f"{P['hostName']}: every node's names and addresses pinned to its key alone, loopback to its own, the client fails closed"
          + f" (found {sorted(got)}, planted {sorted(planted)})")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
