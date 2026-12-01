"""lenovo's tailscale (modules/homelab/tailscale.nix): only lenovo runs it, turned on by homelab.tailscale.enable
from the homelab-server role; the route and SSH preferences go through upstream services.tailscale.extraSetFlags
(tailscaled-set), and the autoconnect's tailscale up repeats them, since up refuses to drop a preference set
before; upstream's autoconnect stays off (no authKeyFile), and a switch does not restart ours."""
import shlex

import gate_probe
from gate_probe import check, finish

P = gate_probe.section("tailscale")
on = sorted(h for h, e in P["enabled"].items() if e)
check(on == ["lenovo"], f"only lenovo enables services.tailscale ({on})")
check(P["option"].get("lenovo") is True, f"lenovo sets homelab.tailscale.enable ({P['option'].get('lenovo')})")
want = [f"--advertise-routes={P['lanCidr']}", "--accept-routes", "--ssh"]
check(P["extraSetFlags"] == want, f"extraSetFlags advertise the LAN, accept routes and serve SSH ({P['extraSetFlags']})")
check(P["authKeyFile"] is None, "upstream authKeyFile unset, so its autoconnect never sends the key over a pending re-auth")
check(P["restartIfChanged"] is False, f"a switch does not restart tailscale-autoconnect ({P['restartIfChanged']})")
check(P["port"] in P["udpPorts"], f"the firewall opens tailscaled's port {P['port']} ({P['udpPorts']})")
def words(line):
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    return list(lex)


ups = [words(line) for line in P["script"].splitlines() if " up --authkey=file:" in line]
check(len(ups) == 1, f"the autoconnect runs one tailscale up with the authkey ({len(ups)})")
tail = [t for t in ups[0] if t.startswith("--") and not t.startswith("--authkey")] if ups else []
check(tail == want, f"that tailscale up repeats extraSetFlags ({tail})")

finish()
