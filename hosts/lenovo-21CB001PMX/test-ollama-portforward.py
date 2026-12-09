"""lenovo's ollama-portforward (docs/adr/0089-ssh-forward-without-a-probe.md): ssh itself forwards acer's keyless
Ollama listener, with keepalives that end a session whose far end is gone and Restart=always that brings it back; no
wrapper probes it. The facts come from the host as a JSON file; each seeded break must be reported."""

import json
import shlex
import sys
from typing import Any

OWNER = "hosts/lenovo-21CB001PMX/test-ollama-portforward.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(unit: dict[str, Any]) -> list[str]:
    argv = shlex.split(unit["ExecStart"])
    opts = {argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-o"}
    out = []
    if not (argv[0].endswith("/bin/ssh") and "-N" in argv):
        out.append(f"the unit does not run ssh itself ({argv[0]})")
    if argv[-3:] != ["-L", "127.0.0.1:8080:127.0.0.1:11435", "192.168.10.110"]:
        out.append(f"the forward is {argv[-3:]}")
    if not {"BatchMode=yes", "ExitOnForwardFailure=yes", "ServerAliveInterval=20", "ServerAliveCountMax=3"} <= opts:
        out.append(f"ssh options {sorted(opts)}")
    if unit.get("Restart") != "always" or unit.get("RestartSec") != 5:
        out.append(f"restart {unit.get('Restart')}, {unit.get('RestartSec')}")
    return out


def main(path: str) -> int:
    with open(path) as f:
        unit: dict[str, Any] = json.load(f)["unit"]
    found = problems(unit)
    check(found == [], f"ssh forwards localhost:8080 to acer's keyless loopback listener, with keepalives, failing on a bound port, restarted always ({found})")
    exec_start = unit["ExecStart"]
    seeds = {
        "a wrapper around ssh": {"ExecStart": "/bin/sh -c " + shlex.quote(exec_start)},
        "no keepalives": {"ExecStart": exec_start.replace("ServerAliveCountMax=3", "ServerAliveCountMax=0").replace("ServerAliveInterval=20", "")},
        "a forward to another port": {"ExecStart": exec_start.replace("11435", "11434")},
        "no restart": {"Restart": "no"},
        "a slow restart": {"RestartSec": 60},
    }
    for name, change in seeds.items():
        check(problems({**unit, **change}) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
