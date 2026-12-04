#!/usr/bin/env python3
"""Check the queue's declarative quota policy JSON and installer unit through the NixOS gate probe."""

import gate_probe
from gate_probe import check, finish


probe = gate_probe.section("exec-pool-quota")
default = probe["default"]
policy = default["policy"]
service = default["service"]

check(policy["enabled"] is False, "quota policy defaults disabled")
check(policy["reserveBps"] == 1500, "default reserve is 15 percent")
check(policy["observationMaxAgeSecs"] == 3600, "default observation freshness is one hour")
check(policy["burstAllowanceTokens"] == 0, "default pacing burst is zero")
check(policy["accounts"] == {} and policy["classes"] == {} and policy["routes"] == [],
      "default policy has no implicit accounts, classes, or routes")
check(service["user"] == "exec_pool" and service["group"] == "exec_pool",
      "installer uses the queue's Unix-socket database role")
check("quota-policy --file " in service["execStart"] and "--reason" in service["execStart"],
      "installer invokes the auditable quota-policy CLI")
check("exec-pool-migrate.service" in service["after"] and "exec-pool-migrate.service" in service["requires"],
      "policy installer is ordered after and requires migrations")
check(service["remainAfterExit"] is True and service["restartTriggers"],
      "policy installation remains active and restarts on policy changes")
check(all(name in service["before"] for name in probe["expectedConsumers"]),
      "default policy install precedes the local runners")
check("exec-pool-quota-policy.service" not in default["runnerRequires"],
      "disabled quota policy does not add a fail-closed runner dependency")

configured = probe["configured"]["policy"]
check(configured["accounts"]["unknown-budget"]["budget"] is None,
      "unknown account budget remains null instead of becoming an allowance")
budget = configured["accounts"]["operator-proxy"]["budget"]
check(budget["source"] == "operatorBudget" and budget["units"] == "tokenProxy",
      "operator estimates are explicitly tokenProxy and never provider allowance")
check(budget["allowance"] is None and budget["usagePercent"] == 42,
      "percentage metadata does not synthesize an absolute allowance")
check(budget["exhausted"] is False and budget["resetConfirmed"] is True,
      "exhaustion and reset confirmation remain explicit observation metadata")
observation = configured["accounts"]["native-observation"]["budget"]
check(observation["source"] == "observationOnly" and observation["units"] == "unknown",
      "native percentage and reset observations retain observation-only provenance and units")
check(observation["allowance"] is None and observation["usagePercent"] == 42,
      "observation-only percentages carry no inferred absolute allowance")
check("exec-pool-shipper.service" in probe["configured"]["serviceBefore"],
      "policy installer precedes the enabled shipper")
for consumer in (probe["configured"]["runner"], probe["configured"]["shipper"]):
    check("exec-pool-quota-policy.service" in consumer["after"]
          and "exec-pool-quota-policy.service" in consumer["requires"],
          "enabled quota policy is required by each local consumer")
route = configured["routes"][0]
check(route["qualified"] is False and route["maxRisk"] == "low",
      "routes default to unqualified low-risk ceiling")

finish()
