"""lenovo's ollama-portforward (docs/adr/0089-ssh-forward-without-a-probe.md): ssh itself forwards acer's keyless
Ollama listener, with keepalives that end a session whose far end is gone and Restart=always that brings it back; no
wrapper probes it."""
import shlex

import gate_probe
from gate_probe import check, finish

unit = gate_probe.section("ollama-portforward")["unit"]
argv = shlex.split(unit["ExecStart"])
opts = {argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-o"}

check(argv[0].endswith("/bin/ssh") and "-N" in argv, f"the unit runs ssh itself, no supervisor around it ({argv[0]})")
check(argv[-3:] == ["-L", "127.0.0.1:8080:127.0.0.1:11435", "192.168.10.110"],
      f"it forwards localhost:8080 to acer's keyless loopback listener ({argv[-3:]})")
check({"BatchMode=yes", "ExitOnForwardFailure=yes", "ServerAliveInterval=20", "ServerAliveCountMax=3"} <= opts,
      f"ssh exits when the forward cannot bind or three keepalives go unanswered ({sorted(opts)})")
check(unit.get("Restart") == "always" and unit.get("RestartSec") == 5,
      f"systemd restarts the forward whenever ssh exits ({unit.get('Restart')}, {unit.get('RestartSec')})")

finish()
