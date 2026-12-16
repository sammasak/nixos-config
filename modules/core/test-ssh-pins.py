"""The host's rendered ssh_known_hosts and ssh_config (modules/core/ssh-known-hosts.nix): every name and address of
each deploy node is pinned to its verified key alone, loopback to the host's own key alone, no line names a host by
wildcard, marker (@cert-authority, @revoked) or hash; and the client, as `ssh -G` resolves the rendered config for each
pinned name and a name outside the fleet, fails closed with no other known-hosts file and no Include. On the real
artifacts each of the review's planted breaks must be caught under its own label; a seeded host's facts
(flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts come from the module as a JSON file."""

import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Any

OWNER = "modules/core/test-ssh-pins.py"
LOOPBACK = ["localhost", "127.0.0.1", "::1"]
SSH = "ssh"
USER_FILES = re.compile(r"\S*/\.ssh/known_hosts \S*/\.ssh/known_hosts2")
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def resolved(config: str, host: str) -> dict[str, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
        f.write(config)
    try:
        out = subprocess.run([SSH, "-F", f.name, "-G", host], capture_output=True, text=True, check=False)
    finally:
        os.unlink(f.name)
    return dict(line.split(" ", 1) for line in out.stdout.splitlines() if " " in line) if out.returncode == 0 else {}


def problems(c: dict[str, Any], pins: dict[str, Any], own: str | None) -> set[str]:
    allowed = {"github.com"} | {n for p in pins.values() for n in p["names"]} | (set(LOOPBACK) if own else set())
    keys: dict[str, set[str]] = {}
    found = set()
    for line in c["knownHosts"].splitlines():
        parts = line.split()
        if not parts or line.lstrip().startswith("#"):
            continue
        names = parts[0].split(",")
        if parts[0].startswith(("@", "|")) or len(parts) < 3 or any(n not in allowed for n in names):
            found.add("unpinned")
            continue
        for name in names:
            keys.setdefault(name, set()).add(" ".join(parts[1:3]))
    if any(keys.get(n) != {p["key"]} for p in pins.values() for n in p["names"]):
        found.add("unpinned")
    want = {pins[own]["key"]} if own else None
    if any(keys.get(n) != want for n in LOOPBACK):
        found.add("loopback")
    if re.search(r"(?im)^\s*include\b", c["sshConfig"]):
        found.add("files")
    aliases = {h for line in c["sshConfig"].splitlines() if re.match(r"(?i)\s*host\s", line)
               for h in line.split()[1:] if not re.search(r"[*?!]", h)}
    for host in sorted({n for p in pins.values() for n in p["names"]} | {"outside.invalid", "github.com"} | aliases):
        g = resolved(c["sshConfig"], host)
        if g.get("stricthostkeychecking") != "true" or g.get("updatehostkeys") != "false":
            found.add("open")
        if g.get("globalknownhostsfile") != "/etc/ssh/ssh_known_hosts" or not USER_FILES.fullmatch(
                g.get("userknownhostsfile", "")):
            found.add("files")
    return found


SEEDS = [
    ("strict-no-in-a-host-block", "sshConfig", lambda t: "Host 192.168.10.235\n  StrictHostKeyChecking=no\n" + t,
     "open"),
    ("strict-no-for-github", "sshConfig", lambda t: "Host github.com\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-behind-an-alias", "sshConfig",
     lambda t: "Host acer\n  HostName 192.168.10.235\n  StrictHostKeyChecking no\n" + t, "open"),
    ("second-global-known-hosts-file", "sshConfig",
     lambda t: "GlobalKnownHostsFile /etc/ssh/ssh_known_hosts /etc/ssh/extra_known_hosts\n" + t, "files"),
    ("user-known-hosts-file", "sshConfig", lambda t: "UserKnownHostsFile /tmp/known_hosts\n" + t, "files"),
    ("include", "sshConfig", lambda t: "Include /etc/ssh/ssh_config.d/*\n" + t, "files"),
    ("wildcard-line", "knownHosts",
     lambda t: t + "* ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n", "unpinned"),
    ("cert-authority-line", "knownHosts",
     lambda t: t + "@cert-authority * ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n",
     "unpinned"),
]


def main(path: str) -> int:
    global SSH
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    SSH = P["ssh"]
    got = problems(P, P["pins"], P["own"])
    planted = set(P["planted"])
    check(got == planted, ("seeded, each planted break caught: " if planted else "")
          + f"{P['hostName']}: every node's names and addresses pinned to its key alone, loopback to its own, the "
          f"client fails closed with no other known-hosts file (found {sorted(got)}, planted {sorted(planted)})")
    if not planted:
        for name, field, plant, label in SEEDS:
            got = problems(P | {field: plant(P[field])}, P["pins"], P["own"])
            check(label in got, f"seed {name} on the real artifact: caught as {label} (found {sorted(got)})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
