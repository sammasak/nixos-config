"""The edge serves no inside name (sam.fleet.zone, no Authentik): acer's own config trips no such assertion, and a
Caddy site for an inside name fails evaluation with edge.nix's message. The facts come from the module as a JSON file."""

import json
import sys
from typing import Any

OWNER = "modules/homelab/test-edge.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    marker = " is in sam.fleet.zone"
    mine = [m for m in P["failing"]["host"] if marker in m]
    check(mine == [], f"the edge host fails no inside-name assertion ({mine})")
    check(any("loki." + P["zone"] + marker in m for m in P["failing"]["edgeSite"]),
          f"seeded: an edge site for an inside name fails evaluation ({P['failing']['edgeSite']})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
