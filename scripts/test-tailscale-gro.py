"""lenovo's UDP GRO forwarding for tailscale (modules/homelab/tailscale.nix): a drop-in to udev's 99-default.link
turns rx-udp-gro-forwarding on and rx-gro-list off, under a systemd that knows both keys (260 or later), no oneshot
runs ethtool, and no .link of lenovo's own sorts before 99-default.link, which would take the links it matches away
from the drop-in."""
import configparser
import json
import pathlib
import re
import sys

from gate_probe import check, finish

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
ini = configparser.ConfigParser()
ini.optionxform = str
ini.read_string(P["dropIn"] or "")
link = dict(ini["Link"]) if ini.has_section("Link") else {}
check(link == {"GenericReceiveOffloadUDPForwarding": "true", "GenericReceiveOffloadList": "false"},
      f"the 99-default.link drop-in sets UDP GRO forwarding on and GRO list off, nothing else ({link})")
check(not P["oneshot"], "no tailscale-gro-tune oneshot runs ethtool")
digits = re.match(r"\d+", P["systemdVersion"])
major = int(digits[0]) if digits else 0
check(major >= 260, f"lenovo's systemd {P['systemdVersion']} reads GenericReceiveOffload{{List,UDPForwarding}}= (260 or later)")
early = sorted(n for n in P["links"] if n < "99-default.link")
check(not early, f"no lenovo .link sorts before 99-default.link ({early})")

finish()
