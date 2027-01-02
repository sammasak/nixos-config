"""A fleet store cache (modules/core/store-cache.nix): harmonia binds the host's store-cache listener port, and an awake
host, or a sleeping one another host pulls from, admits the Prometheus host on it, since Prometheus scrapes harmonia's /metrics there (harmonia_http_requests_total
by path and status: on /{hash}.narinfo 200 is a path the cache holds, 404 one it does not). The Prometheus host's own
facts (modules/homelab/monitoring/prometheus.nix) carry the store-cache scrape job, whose targets must be exactly the
caches' listeners from sam.fleet that admit it. The facts come from the module as a JSON file; each seeded break must be
reported."""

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
    pulled = any(h != P["prometheusHost"] for h in P["listener"]["from"])
    if scraped != (not P["sleeps"] or pulled):
        out.append(f"sleeps={P['sleeps']}, pulled from={pulled} but prometheus admitted={scraped}")
    return out


def scrape_problems(S: dict[str, Any]) -> list[str]:
    if len(S["jobs"]) != 1:
        return [f"{len(S['jobs'])} store-cache scrape jobs, not one"]
    got = sorted(S["jobs"][0]["targets"])
    want = sorted(S["expected"])
    return [] if got == want else [f"store-cache scrape targets {got}, not the caches admitting Prometheus {want}"]


def main_scrape(S: dict[str, Any]) -> int:
    found = scrape_problems(S)
    check(found == [] and S["expected"] != [], f"the store-cache scrape job targets the caches admitting Prometheus ({found})")
    job = S["jobs"][0] if S["jobs"] else {"job_name": "store-cache", "targets": []}
    seeds = {
        "no job": {"jobs": []},
        "two jobs": {"jobs": S["jobs"] * 2},
        "a missing target": {"jobs": [{**job, "targets": job["targets"][1:]}]},
        "a foreign target": {"jobs": [{**job, "targets": job["targets"] + ["x:1"]}]},
    }
    for name, change in seeds.items():
        check(scrape_problems({**S, **change}) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    if "scrape" in P:
        return main_scrape(P["scrape"])
    found = problems(P)
    check(found == [], f"{P['host']}'s store cache: harmonia on its listener port, scrapeable by Prometheus unless the host sleeps and nobody pulls from it ({found})")
    seeds = {
        "harmonia off": {"enable": False},
        "another port": {"bindAddress": "[::]:1"},
        "a foreign listener": {"listener": {**P["listener"], "host": "x"}},
        "prometheus not admitted": {"listener": {**P["listener"], "from": []}, "sleeps": False},
        "a sleeping host nobody pulls from admitting prometheus": {
            "listener": {**P["listener"], "from": [P["prometheusHost"]]},
            "sleeps": True,
        },
        "a sleeping host a puller reaches not admitting prometheus": {
            "listener": {**P["listener"], "from": ["puller"]},
            "sleeps": True,
        },
    }
    for name, change in seeds.items():
        check(problems({**P, **change}) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
