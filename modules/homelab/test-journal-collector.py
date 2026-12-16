"""The host's rendered journal fragment of Alloy (modules/homelab/journal-collector.nix): it reads journald and no
other source, references no secret, and its drop stages never ship Authentik's, user units' or login sessions' lines
or a line naming ak's command. A seeded host's facts (flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts come from the
module as a JSON file."""

import json
import re
import sys
from typing import Any

OWNER = "modules/homelab/test-journal-collector.py"
KINDS = {"loki.relabel", "loki.process", "loki.source.journal", "loki.write"}
SECRET = re.compile(r"sys\.env|local\.file|remote\.|basic_auth|bearer|password|/run/secrets", re.I)
PRIVATE = {"authentik.service": True, "authentik-worker.service": True, "user@1000.service": True,
           "user@0.service": True, "session": True, "authentik-migrate.service": False, "sshd.service": False,
           "user-runtime-dir@1000.service": False, "transient": False}
AK = {"lukas : USER=root ; COMMAND=/run/current-system/sw/bin/ak shell -c print(1)": True,
      "Started run-u9.service - /nix/store/y-authentik/bin/ak worker.": True,
      "(command continued) the tail of a long ak -c snippet": True,
      "Started lint.service - tweak shellcheck over the scripts.": False}
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(path: str) -> set[str]:
    with open(path) as f:
        raw = f.read()
    conf = re.sub(r"\s*=\s*", " = ", re.sub(r"\s+", " ", raw))
    found = set()
    kinds = re.findall(r'(?:^| )([a-z_]+(?:\.[a-z_]+)+) "[^"]*" \{', conf)
    if not set(kinds) <= KINDS or kinds.count("loki.source.journal") != 1:
        found.add("source")
    if SECRET.search(raw):
        found.add("secret")
    private = re.search(r'stage\.match \{ selector = "\{unit = ~\\"([^"\\]+)\\"\}" action = "drop"', conf)
    rx = private[1] if private else "(?!)"
    if {u: re.fullmatch(rx, u) is not None for u in PRIVATE} != PRIVATE:
        found.add("private")
    ak = re.search(r'stage\.match \{ selector = "\{job = \\"host-journal\\"\} \|~ \\"([^"\\]+)\\"" action = "drop"', conf)
    if {line: bool(ak and re.search(ak[1], line)) for line in AK} != AK:
        found.add("private")
    return found


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    got = problems(P["fragment"])
    planted = set(P["planted"])
    check(got == planted, ("seeded, each planted break caught: " if planted else "") + f"{P['hostName']}'s journal fragment reads journald alone, references no secret, drops Authentik's, user units' and ak's lines"
          + f" (found {sorted(got)}, planted {sorted(planted)})")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
