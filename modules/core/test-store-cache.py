"""A fleet store cache (modules/core/store-cache.nix): harmonia binds the host's store-cache listener port, and an awake
host admits the Prometheus host on it, since Prometheus scrapes harmonia's /metrics there (harmonia_http_requests_total
by status: 200 served, 404 a path the cache does not hold). The facts come from the module as a JSON file; each seeded
break must be reported."""

import json
import sys
from typing import Any

OWNER = "modules/core/test-store-cache.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(P: dict[str, Any]) -> list[str]:
    out = []
    if P["enable"] is not True:
        out.append("harmonia is off")
    if not P["bindAddress"].endswith(f":{P['listener']['port']}"):
        out.append(f"harmonia binds {P['bindAddress']}, not the listener's port {P['listener']['port']}")
    if P["listener"]["host"] != P["host"]:
        out.append(f"the listener belongs to {P['listener']['host']}")
    scraped = P["prometheusHost"] in P["listener"]["from"]
    if scraped == P["sleeps"]:
        out.append(f"sleeps={P['sleeps']} but prometheus admitted={scraped}")
    return out


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    found = problems(P)
    check(found == [], f"{P['host']}'s store cache: harmonia on its listener port, scrapeable by Prometheus unless the host sleeps ({found})")
    seeds = {
        "harmonia off": {"enable": False},
        "another port": {"bindAddress": "[::]:1"},
        "a foreign listener": {"listener": {**P["listener"], "host": "x"}},
        "prometheus not admitted": {"listener": {**P["listener"], "from": []}, "sleeps": False},
        "a sleeping host admitting prometheus": {
            "listener": {**P["listener"], "from": [P["prometheusHost"]]},
            "sleeps": True,
        },
    }
    for name, change in seeds.items():
        check(problems({**P, **change}) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
