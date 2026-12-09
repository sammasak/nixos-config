#!/usr/bin/env python3
"""The fleet's ntfy and Loki ports and its host list, held to their definitions: no tracked file but
modules/core/fleet.nix (and every file under modules/homelab/monitoring/rules/tests/, the rule unit tests) names either
port (one allowlisted line, with its reason), ntfy or Loki on a port off its sam.fleet fact fails an assertion, every
host's rendered firewall admits each sam.fleet listener's port from exactly its callers' addresses and opens nothing
the listeners and public entries do not list (an open port, an upstream openFirewall, a stray rule and a trusted
interface each fail evaluation), black-pi's inside-names probe covers exactly the tcp names on awake hosts whose
rendered firewall admits it, each listener's service binds its port, no tracked file names a listener or ntfy by
its evaluated address:port instead of its inside name <name>.<zone>:<port>, lenovo's sam.herdr.machines and jump
hosts must be the runtime hosts of flake-modules/hosts.nix: one left out, one the table no longer has, and the table
with asus-b460m removed each fail evaluation; a collector on a host without a fleet address fails too, and every host with a power window is a deploy.nodes attribute of its own name."""
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import gate_probe
from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
LENOVO = "lenovo-21CB001PMX"
SERIES_LABELS = "modules/homelab/monitoring/rules/tests/"
PAIR_ALLOWED = {
    "docs/records/": "dated records of what was run, as it was run",
    SERIES_LABELS: "Prometheus series labels: a scrape's instance is its address",
    "pkgs/platform-record/platform_record.py": "a record must ship with DNS down; its default is held to sam.fleet.listeners.loki.url",
    "pkgs/scorecard/scorecard.py": "its defaults are held to sam.fleet's urls; scorecard reads with DNS down too",
}
LITERAL = re.compile(r"(?<![0-9.])([0-9]{1,3}(?:[.][0-9]{1,3}){3}:[0-9]+)(?![0-9])")


P = gate_probe.section("fleet-contract")
ports = P["ports"]
check(sorted(ports) == ["loki", "ntfy"] and all(isinstance(p, int) for p in ports.values()), f"the fleet's ports are read {ports}")

# (path, port name, text the line must contain) -> why that one line may keep the literal
ALLOWED = {
    ("pkgs/platform-record/platform_record.py", "loki", 'LOKI_DEFAULT = "http://'):
        "run from the Justfile without Nix; its default is held to the evaluated sam.fleet.listeners.loki.url below",
    ("pkgs/scorecard/scorecard.py", "loki", 'DEFAULT_LOKI = "http://'):
        "devenv's nixpkgs has no evaluated fleet; its default is held to sam.fleet.listeners.loki.url below",
}


def literals(files):
    """files: [(path, text)] -> [(path, line number, port name, line)] naming a fleet port outside its definition"""
    found = []
    for path, text in files:
        if path.startswith(SERIES_LABELS):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for name, port in ports.items():
                if not re.search(rf"(?<![0-9]){port}(?![0-9])", line):
                    continue
                if path == "modules/core/fleet.nix" and line.strip() == f"port = {port};":
                    continue
                if any((path, name) == (p, k) and marker in line for p, k, marker in ALLOWED):
                    continue
                found.append((path, n, name, line.strip()))
    return found


tracked = [p for p in subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], check=True, stdout=subprocess.PIPE,
                                     text=True).stdout.split("\0") if p]
every = [(p, (ROOT / p).read_text(errors="ignore")) for p in tracked if (ROOT / p).is_file()]
files = [(p, t) for p, t in every if not p.endswith(".md") and p != "flake.lock"]
check(len(files) > 100 and any(p == "modules/core/fleet.nix" for p, _ in files), f"the tracked tree is read ({len(files)} files)")
defined = [p for p, t in files if p == "modules/core/fleet.nix" for port in ports.values() if f"port = {port};" in t]
check(len(defined) == 2, "modules/core/fleet.nix defines both ports")
hits = literals(files)
check(hits == [], "no tracked file but fleet.nix and the rule unit tests names the ntfy or Loki port: " + "; ".join(f"{p}:{n} ({k}) {l}" for p, n, k, l in hits))
for (path, name, marker), why in ALLOWED.items():
    lines = [l for l in dict(files).get(path, "").splitlines() if re.search(rf"(?<![0-9]){ports[name]}(?![0-9])", l)]
    check(len(lines) == 1 and marker in lines[0], f"allowlisted {path} names the {name} port on its one marked line only ({why})")
helper = (ROOT / "pkgs/platform-record/platform_record.py").read_text()
check(f'LOKI_DEFAULT = "{P["lokiUrl"]}"' in helper,
      f"platform-record's default Loki is the evaluated sam.fleet.listeners.loki.url ({P['lokiUrl']})")
seeded = literals(files + [("modules/homelab/x.nix", f'  listen = ":{ports["ntfy"]}";'),
                           ("pkgs/platform-record/platform_record.py", f'READY = "http://loki:{ports["loki"]}/ready"'),
                           (SERIES_LABELS + "x.yaml", f'instance="loki.fleet.sammasak.dev:{ports["loki"]}"')])
check([(p, k) for p, _, k, _ in seeded] == [("modules/homelab/x.nix", "ntfy"), ("pkgs/platform-record/platform_record.py", "loki")],
      f"seeded: a module naming the ntfy port, and a second Loki literal in the allowlisted script, are found, a rule "
      f"test's series label is not ({seeded})")


def pair_literals(files, table):
    """files: [(path, text)] -> [(path, line number, literal, its inside name)]"""
    found = []
    for path, text in files:
        if path == "flake.lock" or path.startswith(tuple(PAIR_ALLOWED)):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in LITERAL.finditer(line):
                if m[1] in table:
                    found.append((path, n, m[1], table[m[1]]))
    return found


table = {}
for p in sorted(P["pairs"], key=lambda p: p["name"]):
    table[p["literal"]] = f'{table[p["literal"]]} or {p["name"]}' if p["literal"] in table else p["name"]
check(len(table) >= 10 and all(".fleet." in n for n in table.values()), f"the evaluated listener pairs are read ({len(table)})")
named = pair_literals(every, table)
check(named == [], "no tracked file names a listener by its address:port: "
      + "; ".join(f"{p}:{n} names {lit}, use its inside name {name}" for p, n, lit, name in named))
lit = next(iter(table))
seeded = pair_literals([("docs/x.md", f"curl http://{lit}/ready"), ("docs/records/x.md", f"ran http://{lit}/")], table)
check([(p, l) for p, _, l, _ in seeded] == [("docs/x.md", lit)],
      f"seeded: a runbook naming {lit} is found, a dated record is not ({seeded})")

F = P["failing"]
check(len(F["hosts"]) >= 6 and all(m == [] for m in F["hosts"].values()), f"every host passes its assertions ({F['hosts']})")
check(any("modules/homelab/edge.nix serves" in m and "but sam.fleet.sites is" in m for m in F["siteUnlisted"]),
      f"seeded: sam.fleet.sites without herman on acer fails edge.nix ({F['siteUnlisted']})")
check(any("probeExceptions names ntfy, which sam.fleet.sites does not list" in m for m in F["probeExceptionUnlisted"]),
      f"seeded: sam.fleet.sites without ntfy on black-pi fails blackbox.nix ({F['probeExceptionUnlisted']})")

# Every host's rendered rules, read here without the Nix check (modules/core/network.nix): per listener port the
# accepted sources are its callers' addresses, once each; every other accepting line is loopback or a lan public entry.
# A cross-read of accept lines only: unhooking, flushing and policy rules are the Nix check's alone.
L, PUB, FW, ADDR = P["listeners"], P["public"], P["firewall"], P["addresses"]
scorecard = (ROOT / "pkgs/scorecard/scorecard.py").read_text()
prometheus = f"http://{ADDR[L['prometheus']['host']][0]}:{L['prometheus']['port']}"
check(f'DEFAULT_LOKI = "{P["lokiUrl"]}"' in scorecard and f'DEFAULT_PROMETHEUS = "{prometheus}"' in scorecard,
      f"the scorecard's defaults are the evaluated sam.fleet.listeners.loki.url and Prometheus listener "
      f"({P['lokiUrl']}, {prometheus})")
RULE = re.compile(r"^iptables -w -A nixos-fw -s (\S+) -p (tcp|udp) --dport ([0-9]+) -j nixos-fw-accept$")
INPUT_ACCEPT = re.compile(r"(-j|-g|--jump|--goto)(\s+|=)?(nixos-fw-accept|ACCEPT|\$)|(^|\s)(-g|--goto)(\s|=)|-[AI] +(nixos-fw|INPUT) .*-j +RETURN")
LOOPBACK = re.compile(r"(^|\s)(-i|--in-interface)\s+lo(\s|$)")
FORWARD = re.compile(r"-[AI] +(FORWARD|nixos-filter-forward)( |$)|-t +(nat|mangle|raw)( |$)")
mine = lambda host: [p for p in PUB if p["host"] in (None, host)]
check(len(FW) >= 6 and all(fw["enable"] and fw["backend"] == "iptables" for fw in FW.values()),
      f"every host runs the iptables firewall, the backend these checks read ({ {h: fw['backend'] for h, fw in FW.items()} })")
check(all(p["why"].strip() for p in PUB) and "loki" in L and L["loki"]["from"] == sorted(h for h in ADDR if h != "black-pi"),
      f"every public entry gives its reason, and Loki's callers are every other fleet host ({L.get('loki')})")
for host, fw in sorted(FW.items()):
    lines = [c.strip().replace("'", "").replace('"', "") for l in fw["extraCommands"].replace("\\\n", " ").splitlines()
             for c in re.split(r";|&&|\|\|", l)]
    accepted = [l for l in lines if INPUT_ACCEPT.search(l) and not FORWARD.search(l) and not (LOOPBACK.search(l) and "!" not in l)]
    scoped = [RULE.match(l) for l in accepted]
    want = sorted((a, l["proto"], l["port"]) for l in L.values() if l["host"] == host for h in l["from"] for a in ADDR[h])
    got = sorted((m[1], m[2], int(m[3])) for m in scoped if m and (m[2], int(m[3])) in {(l["proto"], l["port"]) for l in L.values() if l["host"] == host})
    rest = [l for l, m in zip(accepted, scoped) if not m or (m[1], m[2], int(m[3])) not in want]
    lan = [l for l in rest if (m := RULE.match(l)) and m[1] == P["lanCidr"]
           and any(p["lan"] and p["port"] == int(m[3]) and p["proto"] == m[2] for p in mine(host))]
    check(got == want, f"{host} admits each listener port from exactly its callers' addresses ({got} vs {want})")
    check(rest == lan, f"{host} accepts nothing else but lan public entries: {[l for l in rest if l not in lan]}")
    opened = [(i, proto, port) for i, sc in [(None, fw)] + list(fw["interfaces"].items()) for proto in ("tcp", "udp")
              for port in sc[f"allowed{proto.upper()}Ports"] + [f"{r['from']}-{r['to']}" for r in sc[f"allowed{proto.upper()}PortRanges"]]]
    stray = [o for o in opened if not any(not p["lan"] and p["port"] == o[2] and p["proto"] == o[1]
                                          and p["interface"] in (None, o[0]) for p in mine(host))]
    trusted = [i for i in fw["trustedInterfaces"] if i != "lo" and not any(p["port"] is None and p["interface"] == i for p in mine(host))]
    check(stray == [] and trusted == [], f"{host} opens and trusts only public entries ({opened}, {fw['trustedInterfaces']})")

PI = "black-pi"
def admits_pi(e):
    fw = FW[e["host"]]
    sources = set(ADDR[PI]) | {P["lanCidr"]}
    return e["host"] == PI or e["port"] in fw[f"allowed{e['proto'].upper()}Ports"] or any(
        (m := RULE.match(l.strip())) and m[1] in sources and m[2] == e["proto"] and int(m[3]) == e["port"]
        for l in fw["extraCommands"].splitlines())
inside = sorted(n for n, e in {**L, "ntfy": P["ntfyEndpoint"]}.items()
                if e["proto"] == "tcp" and not P["sleeps"][e["host"]] and admits_pi(e))
check(sorted(P["insideNames"]) == inside and "ntfy" in inside,
      f"black-pi's inside-names job probes exactly the tcp names on awake hosts whose rendered firewall admits it "
      f"({sorted(P['insideNames'])} vs {inside})")

# lenovo's firewall admits AdGuard and ntfy from lanCidr and tailscale0 (lan entries) and udp 53 from its own guests' veths (#1257)
dns = {(p["port"], p["proto"], p["interface"]): p["lan"] for p in mine(LENOVO) if p["port"] in (53, 853, ports["ntfy"])}
dnsRules = [f"iptables -w -A nixos-fw -s {P['lanCidr']} -p {proto} --dport {port} -j nixos-fw-accept" for (port, proto, _), lan in dns.items() if lan]
lenovoOpen = {i: {k: v for k, v in sc.items() if v} for i, sc in FW[LENOVO]["interfaces"].items() if any(sc.values())}
check(dns == {(53, "udp", None): True, (853, "tcp", None): True, (ports["ntfy"], "tcp", None): True, (53, "udp", "ve-+"): False}
      and all(r in FW[LENOVO]["extraCommands"] for r in dnsRules)
      and lenovoOpen == {"ve-+": {"allowedUDPPorts": [53]}}
      and 53 not in FW[LENOVO]["allowedUDPPorts"] + FW[LENOVO]["allowedTCPPorts"]
      and ports["ntfy"] not in FW[LENOVO]["allowedTCPPorts"]
      and "tailscale0" in FW[LENOVO]["trustedInterfaces"],
      f"lenovo's firewall admits its AdGuard and ntfy ports from {P['lanCidr']} and tailscale0, and udp 53 from its guests' veths, "
      f"no source else; ntfy's edge site is not this rule ({dns}, {lenovoOpen})")
others = sorted((h, i) for h, fw in FW.items() if h != LENOVO for i, sc in fw["interfaces"].items() if i.startswith("ve-") and any(sc.values()))
check(others == [], f"no other host opens a port to its guests' veths: their queries leave it masqueraded ({others})")
trustedVeths = sorted((h, i) for h, fw in FW.items() for i in fw["trustedInterfaces"] if i.startswith("ve-"))
check(trustedVeths == [], f"no host trusts its guests' veths: a guest reaches only the ports opened to it ({trustedVeths})")

# Each serving module takes its port from its listener (or asserts it: store-cache, loki, the gateway's
# toml), so a new listener is one edit in modules/core/fleet.nix. scripts/gate-probe.nix `bound` reads the ports it
# can as a drift check: an override off the listener's port (mkForce) fails here; a listener it does not read is fine.
def drift(bound, listeners):
    return {n: (int(p), listeners.get(n, {}).get("port")) for n, p in bound.items() if int(p) != listeners.get(n, {}).get("port")}


check(len(P["bound"]) >= 15 and drift(P["bound"], L) == {},
      f"every service the probe reads binds its listener's port ({ {n: (P['bound'][n], L.get(n, {}).get('port')) for n in P['bound']} })")
fewer = dict(P["bound"])
fewer.pop("prometheus")
check(drift(fewer, L) == {}, "seeded: a listener the probe does not read (prometheus dropped from bound) needs no second edit")
check(drift(dict(P["bound"], prometheus=9091), L) == {"prometheus": (9091, L["prometheus"]["port"])},
      "seeded: prometheus bound off its listener's port (9091) is caught")
OPENS = "firewall opens what sam.fleet does not list"
for seed, host, marker, what in [("openPort", "acer-swift", '"port":9999', "allowedTCPPorts = [ 9999 ] on acer"),
                                 ("upstreamOpen", "msi-ms7758", "--dport 9100", "the node exporter's upstream openFirewall on msi"),
                                 ("strayRule", LENOVO, "192.168.10.50", "a hand-written accept rule on lenovo"),
                                 ("trusted", "black-pi", "eth0", "trustedInterfaces = [ eth0 ] on black-pi"),
                                 ("dnsAnySource", LENOVO, '"port":53', "AdGuard's 53/udp and 853/tcp to any source on lenovo"),
                                 ("lokiAnySource", "black-pi", f'"port":{ports["loki"]}', "Loki in black-pi's allowedTCPPorts"),
                                 ("ntfyElsewhere", "msi-ms7758", f'--dport {ports["ntfy"]}', "ntfy on msi, off its public entry's host")]:
    check(any(f"{host}'s {OPENS}" in m and marker in m for m in F[seed]), f"seeded: {what} fails ({F[seed]})")
check(any('"port":853' in m for m in F["dnsAnySource"]), f"seeded: lenovo's 853/tcp to any source is named too ({F['dnsAnySource']})")
check(any("sam.firewall.lanPorts on acer-swift names" in m and '"port":9998' in m for m in F["lanUnlisted"])
      and any(f"acer-swift's {OPENS}" in m and "--dport 9998" in m for m in F["lanUnlisted"]),
      f"seeded: sam.firewall.lanPorts = [ 9998 ] on acer, no lan public entry, fails ({F['lanUnlisted']})")
renderers = sorted(f for f in subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "mkDualBackendFirewall", "--", "*.nix"],
                                             capture_output=True, text=True, check=True).stdout.split())
check(renderers == ["lib/firewall.nix", "modules/core/network.nix"],
      f"only network.nix renders firewall rules; a module opening a lan port sets sam.firewall.lanPorts ({renderers})")
N = P["ntfy"]
check(N["options"] == ["enable"] and N["baseUrl"] == f"https://ntfy.{N['domain']}",
      f"homelab.ntfy declares only enable, no removed-option shim, and lenovo's base-url is the edge site's ({N})")
check(any("sam.fleet.listeners.loki is served here" in m and "loopback" in m for m in F["lokiLoopback"]),
      f"seeded: black-pi's Loki on loopback fails ({F['lokiLoopback']})")
check(any("naked-pi has no sam.fleet listener node-exporter-naked-pi" in m for m in F["exporterOffFleet"]),
      f"seeded: node-exporter on naked-pi, which is not a fleet host, fails with node-exporter.nix's message, not an "
      f"attribute error ({F['exporterOffFleet']})")
# scripts/deferred-checks.py reads the fleet's host names from fleet.nix's text, not by evaluating it: the same names
spec = importlib.util.spec_from_file_location("deferred_checks", ROOT / "scripts" / "deferred-checks.py")
deferred_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deferred_checks)
check(deferred_checks.fleet_hosts(ROOT) == set(P["addresses"]),
      f"deferred-checks.py's text parse of fleet.nix names the hosts sam.fleet.hosts evaluates to "
      f"({sorted(deferred_checks.fleet_hosts(ROOT))} vs {sorted(P['addresses'])})")
check(any("naked-pi has no address in sam.fleet.hosts" in m for m in F["collectorOffFleet"]),
      f"seeded: a collector on naked-pi, which has no fleet address, fails ({F['collectorOffFleet']})")

runtime = ["acer-swift", "asus-b460m", "msi-ms7758"]
check(P["windowed"] and set(P["windowed"]) <= set(P["deployNodes"]),
      f"every sam.fleet host with a power window is a deploy.nodes attribute of the same name, as deploy-approved's window lookup needs ({P['windowed']}, {P['deployNodes']})")
check(sorted(P["machines"]) == runtime and sorted(P["jumpHosts"].values()) == runtime,
      f"lenovo's machines and jump hosts are the runtime hosts ({P['machines']}, {P['jumpHosts']})")
check(any("sam.herdr.machines targets acer-swift msi-ms7758, not the runtime hosts" in m for m in F["machineForgotten"]),
      f"seeded: a runtime host left out of sam.herdr.machines fails ({F['machineForgotten']})")
check(any("services.devEnvironments.jumpHosts names" in m and "old-host" in m for m in F["jumpHostRemoved"]),
      f"seeded: a jump host hosts.nix does not have fails ({F['jumpHostRemoved']})")

caches = {h: f"http://{ADDR[h][0]}:{L[f'store-cache-{h}']['port']}" for h, k in P["cacheKeys"].items() if k}
for h, use in sorted(P["cacheUse"].items()):
    awake = {c for c in caches if c != h and not P["sleeps"][c]} if P["substitutes"].get(h) else set()
    got = {c for c, url in caches.items() if url in use["subs"]}
    trusted = {c for c in caches if P["cacheKeys"][c] in use["keys"]}
    senders = {c for c in caches if P["sleeps"][c]} if h == P["storeUploadReceiver"] else set()
    check(got == awake and trusted == awake | senders
          and all(h in L[f"store-cache-{c}"]["from"] for c in awake),
          f"{h} substitutes from, trusts and is admitted by the awake store caches exactly when sam.fleet says it "
          f"substitutes, and only the upload receiver trusts the sleeping caches' keys ({sorted(got)}, trusted "
          f"{sorted(trusted)}, want {sorted(awake)} + {sorted(senders)})")
check(P["substitutes"].get("black-pi") and "black-pi" in P["cacheUse"] and P["cacheKeys"].get("black-pi") is None,
      "black-pi substitutes from the fleet's caches without serving one")

# The table itself with asus-b460m removed: lenovo still lists it, so both of its assertions fail.
with tempfile.TemporaryDirectory() as tmp:
    for p in tracked:
        src = ROOT / p
        if src.is_file():
            (pathlib.Path(tmp) / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, pathlib.Path(tmp) / p)
    table = pathlib.Path(tmp) / "flake-modules/hosts.nix"
    lines = table.read_text().splitlines(keepends=True)
    kept = [l for l in lines if not l.lstrip().startswith("asus-b460m = ")]
    check(len(kept) == len(lines) - 1, "seeded: asus-b460m's entry is removed from the copied hosts.nix")
    table.write_text("".join(kept))
    expr = (f'let c = (builtins.getFlake "path:{tmp}").nixosConfigurations.lenovo.config; '
            'in map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions)')
    r = subprocess.run(["nix", "eval", "--impure", "--json", "--expr", expr], capture_output=True, text=True, check=False,
                       env=dict(os.environ))
    out = r.stdout + r.stderr
    check(r.returncode == 0 and "sam.herdr.machines targets acer-swift msi-ms7758 asus-b460m, not the runtime hosts" in out
          and "services.devEnvironments.jumpHosts names" in out,
          f"seeded: asus-b460m removed from hosts.nix fails lenovo's machines and jump-host assertions ({out[-400:]!r})")

finish()
