"""The host's rendered ssh_known_hosts and ssh_config (modules/core/ssh-known-hosts.nix): every name and address of each
deploy node is pinned to its verified key alone, loopback to the host's own key alone, no line names a host by
wildcard, marker (@cert-authority, @revoked) or hash; the config has no Match block but the gpg agent's exec line and
sets StrictHostKeyChecking, UpdateHostKeys, HostName, VerifyHostKeyDNS and the known-hosts keywords
(GlobalKnownHostsFile, UserKnownHostsFile, KnownHostsCommand, HostKeyAlias) only in its trailing `Host *` blocks; and
the client, as `ssh -G` resolves the rendered config for each pinned name and a name outside the fleet, fails closed
with no other known-hosts file, the user's default one, no known-hosts command or alias, and no Include. On the real artifacts each of the review's planted breaks must be caught under its
own label; a seeded host's facts (flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts
come from the module as a JSON file."""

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
HEADER = re.compile(r"(?i)\s*(host|match)(?:\s*=\s*|\s+)(.*)")
KEYWORD = re.compile(r"(?i)\s*([a-z][a-z0-9]*)(?:\s*=|\s)")
PINNING = {"stricthostkeychecking", "updatehostkeys", "hostname", "verifyhostkeydns"}
KNOWN = {"globalknownhostsfile", "userknownhostsfile", "knownhostscommand", "hostkeyalias"}
GPG = re.compile(r"host \* exec \S+/bin/bash -c '\S+/bin/gpg-connect-agent --quiet updatestartuptty /bye >/dev/null 2>&1'")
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


def blocks(config: str) -> list[tuple[str, str, set[str]]]:
    """(kind, arguments, keywords) per block of an ssh_config, its quotes stripped as ssh strips them, the lines before
    the first Host or Match as kind ''; a line that is neither a header nor a keyword line is kind '?', a break."""
    out: list[tuple[str, str, set[str]]] = [("", "", set())]
    for line in config.replace('"', "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if m := HEADER.match(line):
            out.append((m[1].lower(), m[2].strip(), set()))
        elif m := KEYWORD.match(line):
            out[-1][2].add(m[1].lower())
        else:
            out.append(("?", line.strip(), set()))
    return out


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
    bs = blocks(c["sshConfig"])
    last = max(i for i, (kind, args, _) in enumerate(bs) if not (kind == "host" and args == "*"))
    outside = [keys for i, (kind, args, keys) in enumerate(bs) if i <= last or args != "*"]
    if any(kind == "?" or kind == "match" and (not GPG.fullmatch(args) or keys) for kind, args, keys in bs) or any(
            keys & PINNING for keys in outside):
        found.add("open")
    if any(keys & KNOWN for keys in outside):
        found.add("files")
    user_files = resolved("", "outside.invalid").get("userknownhostsfile")
    aliases = {h.strip('"') for kind, args, _ in bs if kind == "host" for h in args.split()
               if not re.search(r"[*?!]", h)}
    for host in sorted({n for p in pins.values() for n in p["names"]} | {"outside.invalid", "github.com"} | aliases):
        g = resolved(c["sshConfig"], host)
        if g.get("stricthostkeychecking") != "true" or g.get("updatehostkeys") != "false" \
                or g.get("verifyhostkeydns", "false") != "false":
            found.add("open")
        if g.get("globalknownhostsfile") != "/etc/ssh/ssh_known_hosts" or not user_files \
                or g.get("userknownhostsfile") != user_files or "knownhostscommand" in g or "hostkeyalias" in g:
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
    ("strict-no-behind-host-equals", "sshConfig",
     lambda t: "Host=acer2\n  HostName 192.168.10.235\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-in-match-originalhost", "sshConfig",
     lambda t: "Match originalhost acer3\n  HostName 192.168.10.235\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-for-root", "sshConfig", lambda t: "Match localuser root\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-for-deploy", "sshConfig", lambda t: "Match user deploy\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-for-a-wildcard", "sshConfig", lambda t: "Host 10.*\n  StrictHostKeyChecking no\n" + t, "open"),
    ("strict-no-in-the-global-section", "sshConfig", lambda t: "StrictHostKeyChecking no\n" + t, "open"),
    ("known-hosts-command-for-msi", "sshConfig",
     lambda t: "Host 192.168.10.235 msi msi-ms7758\n  KnownHostsCommand /tmp/kh-cmd %H\n" + t, "files"),
    ("known-hosts-command-global", "sshConfig", lambda t: "KnownHostsCommand /tmp/kh-cmd %H\n" + t, "files"),
    ("host-key-alias-for-msi", "sshConfig", lambda t: "Host 192.168.10.235\n  HostKeyAlias lenovo-21CB001PMX\n" + t,
     "files"),
    ("known-hosts-files-for-a-wildcard", "sshConfig",
     lambda t: "Host 10.*\n  GlobalKnownHostsFile /tmp/kh\n  UserKnownHostsFile /tmp/kh\n" + t, "files"),
    ("user-known-hosts-under-tmp", "sshConfig", lambda t: t.rstrip("\n") + "\nHost *\n  UserKnownHostsFile /tmp/x/.ssh/known_hosts "
     "/tmp/x/.ssh/known_hosts2\n", "files"),
    ("quoted-host-header-appended", "sshConfig",
     lambda t: t.rstrip("\n") + '\n"Host" 10.*\n  "StrictHostKeyChecking" no\n', "open"),
    ("quoted-keyword-in-a-wildcard", "sshConfig", lambda t: 'Host 10.*\n  "KnownHostsCommand" /tmp/kh %H\n' + t, "files"),
    ("a-line-no-parser-reads", "sshConfig", lambda t: "Host 10.*\n  +StrictHostKeyChecking no\n" + t, "open"),
    ("verify-host-key-dns-trailing", "sshConfig", lambda t: t.rstrip("\n") + "\nHost *\n  VerifyHostKeyDNS yes\n", "open"),
    ("verify-host-key-dns", "sshConfig", lambda t: "Host 192.168.10.235\n  VerifyHostKeyDNS yes\n" + t, "open"),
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
