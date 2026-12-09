"""lenovo's tailscale (modules/homelab/tailscale.nix): turned on by homelab.tailscale.enable (the check exists only where
services.tailscale runs, and the gate expects it on lenovo alone); the route and SSH preferences go through upstream
services.tailscale.extraSetFlags (tailscaled-set), and the autoconnect's tailscale up repeats them, since up refuses to
drop a preference set before; upstream's autoconnect stays off (no authKeyFile), and a switch does not restart ours.
The facts come from the module as a JSON file; each seeded break must be reported."""

import json
import shlex
import sys
from typing import Any

OWNER = "modules/homelab/test-tailscale.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def words(line: str) -> list[str]:
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    return list(lex)


def problems(P: dict[str, Any]) -> list[str]:
    out = []
    want = [f"--advertise-routes={P['lanCidr']}", "--accept-routes", "--ssh"]
    if P["option"] is not True:
        out.append("homelab.tailscale.enable is not set")
    if P["extraSetFlags"] != want:
        out.append(f"extraSetFlags: {P['extraSetFlags']}")
    if P["authKeyFile"] is not None:
        out.append("upstream authKeyFile is set")
    if P["restartIfChanged"] is not False:
        out.append("a switch restarts tailscale-autoconnect")
    if P["port"] not in P["udpPorts"]:
        out.append("the firewall does not open tailscaled's port")
    ups = [words(line) for line in P["script"].splitlines() if " up --authkey=file:" in line]
    if len(ups) != 1:
        out.append(f"{len(ups)} tailscale up with the authkey")
    elif [t for t in ups[0] if t.startswith("--") and not t.startswith("--authkey")] != want:
        out.append("tailscale up does not repeat extraSetFlags")
    return out


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    found = problems(P)
    check(found == [], f"lenovo's tailscale: LAN routes, accept routes and SSH through extraSetFlags, repeated by the autoconnect's up, no upstream authKeyFile, no restart on a switch, the port open ({found})")
    seeds = {
        "the option off": {"option": False},
        "a flag dropped": {"extraSetFlags": P["extraSetFlags"][:-1]},
        "upstream's key sending on": {"authKeyFile": "/run/secrets/x"},
        "a restart on every switch": {"restartIfChanged": True},
        "the port shut": {"udpPorts": []},
        "an up that forgets the flags": {"script": P["script"].replace(" --ssh", "")},
        "no up at all": {"script": ""},
    }
    for name, change in seeds.items():
        check(problems({**P, **change}) != [], f"seeded: {name} is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
