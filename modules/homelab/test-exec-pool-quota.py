"""The queue's declarative quota policy JSON and installer unit (modules/homelab/exec-pool-quota.nix): the defaults of the
host that runs the queue, and a configured fixture evaluated through extendModules. The facts come from the module as a
JSON file; each seeded break must be reported."""

import copy
import json
import sys
from typing import Any

OWNER = "modules/homelab/test-exec-pool-quota.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(P: dict[str, Any]) -> list[str]:
    out = []

    def need(ok: bool, what: str) -> None:
        if not ok:
            out.append(what)

    default = P["default"]
    policy, service = default["policy"], default["service"]
    need(policy["enabled"] is False, "quota policy defaults disabled")
    need(policy["reserveBps"] == 1500, "default reserve is 15 percent")
    need(policy["observationMaxAgeSecs"] == 3600, "default observation freshness is one hour")
    need(policy["burstAllowanceTokens"] == 0, "default pacing burst is zero")
    need(policy["accounts"] == {} and policy["classes"] == {} and policy["routes"] == [],
         "default policy has no implicit accounts, classes, or routes")
    need(service["user"] == "exec_pool" and service["group"] == "exec_pool",
         "installer uses the queue's Unix-socket database role")
    need("quota-policy --file " in service["execStart"] and "--reason" in service["execStart"],
         "installer invokes the auditable quota-policy CLI")
    need("exec-pool-migrate.service" in service["after"] and "exec-pool-migrate.service" in service["requires"],
         "policy installer is ordered after and requires migrations")
    need(service["remainAfterExit"] is True and service["hasRestartTriggers"],
         "policy installation remains active and restarts on policy changes")
    need(all(name in service["before"] for name in P["expectedConsumers"]),
         "default policy install precedes the local runners")
    need("exec-pool-quota-policy.service" not in default["runnerRequires"],
         "disabled quota policy does not add a fail-closed runner dependency")

    cfg = P["configured"]
    configured = cfg["policy"]
    need(configured["accounts"]["unknown-budget"]["budget"] is None,
         "unknown account budget remains null instead of becoming an allowance")
    budget = configured["accounts"]["operator-proxy"]["budget"]
    need(budget["source"] == "operatorBudget" and budget["units"] == "tokenProxy",
         "operator estimates are explicitly tokenProxy and never provider allowance")
    need(budget["allowance"] is None and budget["usagePercent"] == 42,
         "percentage metadata does not synthesize an absolute allowance")
    need(budget["exhausted"] is False and budget["resetConfirmed"] is True,
         "exhaustion and reset confirmation remain explicit observation metadata")
    observation = configured["accounts"]["native-observation"]["budget"]
    need(observation["source"] == "observationOnly" and observation["units"] == "unknown",
         "native percentage and reset observations retain observation-only provenance and units")
    need(observation["allowance"] is None and observation["usagePercent"] == 42,
         "observation-only percentages carry no inferred absolute allowance")
    need("exec-pool-shipper.service" in cfg["serviceBefore"], "policy installer precedes the enabled shipper")
    for consumer in (cfg["runner"], cfg["shipper"]):
        need("exec-pool-quota-policy.service" in consumer["after"] and "exec-pool-quota-policy.service" in consumer["requires"],
             "enabled quota policy is required by each local consumer")
    route = configured["routes"][0]
    need(route["qualified"] is False and route["maxRisk"] == "low", "routes default to unqualified low-risk ceiling")
    return out


def seeded(P: dict[str, Any], edit: Any) -> list[str]:
    Q = copy.deepcopy(P)
    edit(Q)
    return problems(Q)


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    found = problems(P)
    check(found == [], f"the quota policy defaults, the installer unit and the configured fixture hold ({found})")
    breaks = {
        "the policy enabled by default": lambda Q: Q["default"]["policy"].update(enabled=True),
        "a different default reserve": lambda Q: Q["default"]["policy"].update(reserveBps=0),
        "an implicit account": lambda Q: Q["default"]["policy"]["accounts"].update(x={}),
        "the installer as root": lambda Q: Q["default"]["service"].update(user="root"),
        "no migration ordering": lambda Q: Q["default"]["service"].update(requires=[]),
        "the installer after the runners": lambda Q: Q["default"]["service"].update(before=[]),
        "a runner that fails closed on a disabled policy": lambda Q: Q["default"].update(runnerRequires=["exec-pool-quota-policy.service"]),
        "an invented allowance": lambda Q: Q["configured"]["policy"]["accounts"]["operator-proxy"]["budget"].update(allowance=100),
        "an unknown budget turned into an allowance": lambda Q: Q["configured"]["policy"]["accounts"]["unknown-budget"].update(budget={}),
        "a consumer that does not require the policy": lambda Q: Q["configured"]["runner"].update(requires=[]),
        "a route that is qualified by default": lambda Q: Q["configured"]["policy"]["routes"][0].update(qualified=True),
    }
    for name, edit in breaks.items():
        check(seeded(P, edit) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
