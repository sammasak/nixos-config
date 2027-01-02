"""acer's egress proxy routes run through a real Caddy, its push filter, and its guard ruleset through `nft -c`, all read
from acer's configuration; each slot host's own GitHub site (127.0.0.1) run with that host's filter and push site, and its
guard's uid rule loaded in a private network namespace. Run it as `devenv tasks run nixos:workers-eval-test`: that puts
nix, caddy, nft and unshare on PATH."""
import json
import os
import pathlib
import http.client
import http.server
import re
import socket
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from gate_probe import check, finish

ROOT = os.getcwd()

NEEDED_TOOLS = ("nix", "caddy", "nft", "unshare")


def require_tools():
    missing = [t for t in NEEDED_TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(f"test-workers-eval: not on PATH: {', '.join(missing)}; run `devenv tasks run nixos:workers-eval-test`")


# acer, the host signing its own GitHub calls, with its slots replaced by two instances behind the GitHub proxy and one
# without: the proxy's Caddyfile is in the store every guest reads
GITHUB = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.acer-swift.extendModules { modules = [ ({ lib, ... }: {
    sam.agents.enable = lib.mkForce false;
    services.devEnvironments.instances = lib.mkForce (lib.mapAttrs (_: i: i // { memory.reserved = "1G"; }) {
      gh.egress.github.repos = [ "o/r.s" ];
      gh2.egress.github.repos = [ "x/y" ];
      plain.headlessAgents = [ "claude" ];
    });
  }) ]; }).config;
  config = flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart);
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  binds = builtins.mapAttrs (_: w: builtins.attrNames w.bindMounts) c.containers;
  locks = builtins.mapAttrs (_: w: [ (w.bindMounts."/run/work-locks".hostPath or null) (w.bindMounts."/run/work-locks".isReadOnly or null) ]) c.containers;
  links = builtins.mapAttrs (_: w: builtins.filter (r: builtins.match ".*id_ed25519.*" r != null) w.config.systemd.tmpfiles.rules) c.containers;
  inherit config;
  caddy = builtins.readFile config;
}
"""


def run_eval(expr):
    return subprocess.run(["nix", "eval", "--impure", "--json", "--expr", expr], capture_output=True, text=True)


# (method, path, allowed) against the repository o/r.s; allowed requests reach the dead upstream and fail with 502, the rest are 403
GITHUB_CASES = [
    ("GET", "/repos/o/r.s/pulls", True), ("HEAD", "/repos/o/r.s/issues", True), ("GET", "/repos/o/r.s/compare/main...feat/x", True),
    ("POST", "/repos/o/r.s/pulls", True), ("PATCH", "/repos/o/r.s/pulls/12", 502), ("PATCH", "/REPOS/O/R.S/PULLS/12/", 502),
    ("POST", "/repos/o/r.s/pulls/12/comments", False), ("PATCH", "/repos/o/r.s/pulls/comments/99", False),
    ("POST", "/repos/o/r.s/pulls/12", False),
    ("POST", "/repos/o/r.s/issues/12/comments", 502), ("PATCH", "/repos/o/r.s/issues/comments/99", False),
    ("POST", "/repos/o/r.s/issues/12/assignees", 502), ("POST", "/repos/o/r.s/pulls/12/requested_reviewers", False),
    ("PATCH", "/repos/o/r.s/pulls/12/requested_reviewers", False), ("POST", "/repos/o/r.s/issues/comments/99", False),
    ("POST", "/repos/o/r.s/pulls/comments/99", False), ("PATCH", "/repos/o/r.s/issues/12/comments", 502),
    ("DELETE", "/repos/o/r.s/issues/comments/99", False), ("DELETE", "/repos/o/r.s/pulls/comments/99", False),
    ("DELETE", "/repos/o/r.s/issues/12/comments", False), ("PATCH", "/REPOS/O/R.S/ISSUES/COMMENTS/99", False),
    ("GET", "/o/r.s/info/refs?service=git-receive-pack", True), ("POST", "/o/r.s.git/git-receive-pack", 502),
    ("GET", "/repos/o/r.s/actions/secrets", False), ("GET", "/repos/o/r.s/./pulls", False), ("GET", "/repos/o/r.s/%2e%2e/pulls", False),
    ("GET", "/repos/o/other/pulls", False), ("PUT", "/repos/o/r.s/pulls/12/merge", False), ("POST", "/repos/o/r.s/merges", False),
    ("POST", "/repos/o/r.s/git/refs", False), ("PATCH", "/repos/o/r.s/git/refs/heads/main", False),
    ("DELETE", "/repos/o/r.s/git/refs/heads/main", False), ("PUT", "/repos/o/r.s/contents/x", False),
    ("DELETE", "/repos/o/r.s/contents/x", False), ("POST", "/repos/o/r.s/actions/workflows/ci.yml/dispatches", False),
    ("POST", "/repos/o/r.s/actions/runs/5/rerun", False), ("POST", "/repos/o/r.s/dispatches", False),
    ("POST", "/repos/o/r.s/releases", False), ("POST", "/repos/o/r.s/branches/main/rename", False),
    ("POST", "/repos/o/r.s/pulls/12/reviews", False), ("PUT", "/repos/o/r.s/pulls/12/update-branch", False),
    ("POST", "/repos/o/r.s/pages", False), ("DELETE", "/repos/o/r.s/issues/12", False), ("POST", "/graphql", False),
    ("POST", "/repos/o/r.s/issues/12/reactions", False), ("POST", "/repos/o/r.s/issues/comments/99/reactions", False),
    ("POST", "/repos/o/r.s/pulls/comments/99/reactions", False),
    ("POST", "/repos/o/r.s/labels", False), ("PATCH", "/repos/o/r.s/labels/approved", False),
    ("PATCH", "/repos/o/r.s/labels/bug", False), ("PATCH", "/repos/o/r.s/labels/needs-live", False),
    ("DELETE", "/repos/o/r.s/labels/approved", False), ("PUT", "/repos/o/r.s/issues/12/labels", False),
    ("POST", "/repos/o/r.s/statuses/" + "0123456789abcdef" * 2 + "01234567", False), ("POST", "/repos/o/r.s/check-runs", False),
    ("PATCH", "/repos/o/r.s/check-runs/1", False), ("POST", "/repos/o/r.s/check-suites", False),
    # a repository off the list: a public fetch passes (unsigned), a push, its advertisement or its REST does not
    ("GET", "/x/pub/info/refs?service=git-upload-pack", True), ("POST", "/x/pub.git/git-upload-pack", True),
    ("GET", "/x/pub/info/refs?service=git-receive-pack", False), ("POST", "/x/pub.git/git-receive-pack", 502),
    ("GET", "/x/pub/info/refs", False), ("POST", "/x/pub/info/refs?service=git-upload-pack", False),
    ("GET", "/x/pub/info/refs?service=git-upload-pack&service=git-receive-pack", False),
    ("GET", "/repos/x/pub", False), ("POST", "/repos/x/pub/pulls", False), ("POST", "/repos/x/pub/issues/1/comments", False),
    ("GET", "/x/pub/../r.s/info/refs?service=git-upload-pack", False),
]
ISSUE_WRITES = [("POST", "/repos/o/r.s/issues"), ("PATCH", "/repos/o/r.s/issues/12"), ("POST", "/repos/o/r.s/issues/12/labels"),
                ("POST", "/REPOS/O/R.S/ISSUES/12/LABELS/"), ("POST", "/repos/o/r.s/issues/12")]
GITHUB_CASES += [(m, p, 502) for m, p in ISSUE_WRITES]
# (path, signed) of the git requests above that reach GitHub: a listed repository's carry the token, any other's none
GITHUB_SIGNED = {"/o/r.s/info/refs": True, "/x/pub/info/refs": False, "/x/pub.git/git-upload-pack": False}


GUEST_CHECK = re.compile(r"\s*@not-the-guest not remote_ip \S+\n\s*handle @not-the-guest \{\n\s*respond 403\n\s*\}(?=\n)")


def sites_of(caddyfile):
    """Each site by its log name, from its bind line to the next site, without the guest-source check that
    check_twin_order covers."""
    blocks = re.split(r"^http://\S* \{$", caddyfile, flags=re.M)[1:]
    return {m.group(1): GUEST_CHECK.sub("", b) for b in blocks if (m := re.search(r"^\s*log (\S+)$", b, re.M))}


def site_wrong(site, upstream, cases, to="http://127.0.0.1:1"):
    """Runs the generated site of one instance in Caddy with its upstreams pointed at to (a closed port): no network is
    needed. The requests of cases that are not 403 exactly when they should be allowed; without caddy, a failure."""
    caddy = shutil.which("caddy")
    if caddy is None:
        return ["no caddy on PATH"]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    body = site.split("\n", 2)[2]
    body = re.sub(upstream, to, body)
    with tempfile.TemporaryDirectory() as d:
        conf = pathlib.Path(d, "Caddyfile")
        conf.write_text("{\n admin off\n auto_https off\n}\nhttp://127.0.0.1:%d {\n%s" % (port, body))
        proc = subprocess.Popen([caddy, "run", "--adapter", "caddyfile", "--config", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            # admin is off, so the listening socket is the only readiness signal; a slow start under gate load must
            # fail as itself, not as a refused request further down
            deadline = time.monotonic() + 30
            while True:
                if proc.poll() is not None:
                    return [f"caddy exited {proc.returncode} before listening: {proc.stderr.read()[-300:]}"]
                try:
                    socket.create_connection(("127.0.0.1", port), 0.2).close()
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        return [f"caddy did not listen on 127.0.0.1:{port} within 30 s"]
                    time.sleep(0.1)
            wrong = []
            for method, path, allowed, *more in cases:
                headers, size = more or ({}, 2)
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(method, path, body=b"x" * size if method == "POST" else None, headers=headers)
                status = conn.getresponse().status
                conn.close()
                if (status != allowed) if type(allowed) is int else (status != 403) != allowed:
                    wrong.append(f"{method} {path} -> {status}")
            return wrong
        finally:
            proc.terminate()
            proc.wait(5)


PUSH = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  lib = flake.inputs.nixpkgs.lib;
  pkgs = flake.nixosConfigurations.acer-swift.pkgs;
  acer = flake.nixosConfigurations.acer-swift.config;
  sc = acer.systemd.services.exec-pool-push-filter.serviceConfig;
  split = flake.inputs.nixpkgs.lib.splitString " " sc.ExecStart;
in {
  caddy = builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " acer.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  repos = acer.sam.agents.repos;
  ntfyPort = acer.sam.fleet.ntfy.port;
  filter = {
    inherit (sc) User DynamicUser PrivateNetwork RestrictAddressFamilies RuntimeDirectory;
    RuntimeDirectoryPreserve = sc.RuntimeDirectoryPreserve or null;
    listen = builtins.elemAt split 1;
    push = builtins.elemAt split 2;
    slots = builtins.fromJSON (builtins.readFile (builtins.elemAt split 3));
    textfile = flake.inputs.nixpkgs.lib.last split;
    exporter = acer.services.prometheus.exporters.node.extraFlags;
  };
  egressUser = acer.systemd.services.dev-env-egress.serviceConfig.User;
  egressDynamic = acer.systemd.services.dev-env-egress.serviceConfig.DynamicUser or null;
  egressRuntime = let e = acer.systemd.services.dev-env-egress.serviceConfig; in [ (e.RuntimeDirectory or null) (e.RuntimeDirectoryPreserve or null) ];
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) acer.assertions);
  guard = acer.systemd.services.dev-environments-firewall.script;
  egressListeners = acer.services.devEnvironments.egressListeners;
  guests = lib.genAttrs [ "dev1" "pi1" "agent1" ] (n:
    let
      g = acer.containers.${n}.config;
      hm = g.home-manager.users.lukas;
      egressNames = names: lib.filter (lib.hasSuffix "-egress") (builtins.attrNames names);
    in {
      anthropic = g.environment.variables.ANTHROPIC_BASE_URL or null;
      gateway = hm.sam.pi.gatewayUrl or null;
      gitUrl = builtins.attrNames (hm.programs.git.settings.url or { });
      gh = hm.xdg.configFile."gh/config.yml".text or null;
      services = egressNames g.systemd.services;
      sockets = egressNames g.systemd.sockets;
      shim = {
        listen = g.systemd.sockets.github-egress.listenStreams or [ ];
        exec = g.systemd.services.github-egress.serviceConfig.ExecStart or "";
      };
      probe = let m = builtins.match ".*(/nix/store/[a-z0-9]{32}-agent-prepare).*" (builtins.readFile g.systemd.services.agent.serviceConfig.ExecStart); in
        if n == "agent1" && m != null then builtins.readFile (builtins.head m) else "";
      bootBlocking = builtins.attrNames (lib.filterAttrs (_: s:
        (lib.elem "multi-user.target" s.wantedBy || lib.elem "default.target" s.wantedBy)
        && (lib.elem (s.serviceConfig.Type or "simple") [ "oneshot" "notify" "forking" ] || s.preStart != "" || s.serviceConfig ? ExecStartPre)
        && lib.hasInfix acer.containers.${n}.hostAddress (s.script + s.preStart)) g.systemd.services);
      otel = let e = hm.programs.claude-code.settings.env or { }; in {
        endpoint = e.OTEL_EXPORTER_OTLP_ENDPOINT or null;
        harness = e.HARNESS_OTLP_ENDPOINT or null;
        enabled = e.CLAUDE_CODE_ENABLE_TELEMETRY or null;
        disabled = e.DISABLE_TELEMETRY or null;
        resource = e.OTEL_RESOURCE_ATTRIBUTES or null;
        codex = hm.home.file.".codex/config.toml".text or "";
      };
    });
  substituters = acer.nix.settings.substituters;
  agent1 = let c = acer.containers.agent1; u = acer.systemd.services."container@agent1"; in {
    inherit (c) privateUsers extraFlags ephemeral;
    inherit (u) requires after;
    inherit (u.serviceConfig) Slice;
    binds = map (b: [ b.mountPoint b.isReadOnly ]) (builtins.attrValues c.bindMounts);
    allowed = acer.nix.settings.allowed-users;
    memory = acer.systemd.slices.environments-agents.sliceConfig.MemoryMax;
    runtime = c.config.systemd.services.agent.serviceConfig.RuntimeMaxSec;
    unit = let s = c.config.systemd.services.agent.serviceConfig; post = lib.toList s.ExecStopPost; in {
      inherit (s) ExecStopPost TimeoutStopSec ImportCredential User WorkingDirectory;
      condition = c.config.systemd.services.agent.unitConfig.ConditionCredential or null;
      group = c.config.users.users.${s.User}.group;
      stop = if post == [ ] then "" else builtins.readFile (lib.removePrefix "+" (builtins.head post));
      start = builtins.readFile s.ExecStart;
      pre = s.ExecStartPre or null;
      type = s.Type or "simple";
      hostAddress = c.hostAddress;
      bins = {
        git = "${pkgs.git}/bin/git";
        timeout = "${pkgs.coreutils}/bin/timeout";
        setpriv = "${pkgs.util-linux}/bin/setpriv";
        systemctl = "${c.config.systemd.package}/bin/systemctl";
      };
    };
  };
  ticket1 = let
    c = acer.containers.ticket1;
    g = c.config;
    agentRun = lib.findFirst (p: (p.meta.mainProgram or "") == "agent-run") null acer.environment.systemPackages;
  in {
    ephemeral = c.ephemeral;
    headless = acer.services.devEnvironments.instances.ticket1.headlessAgents;
    start = builtins.readFile g.systemd.services.agent.serviceConfig.ExecStart;
    run = builtins.readFile "${agentRun}/bin/agent-run";
    localJson = acer.environment.etc."pi-ticket/local.json".text;
    freeJson = acer.environment.etc."pi-ticket/free.json".text or null;
    sudoRules = acer.security.sudo.extraRules;
    keys = acer.systemd.services.agents-lane-key.script;
    userns = lib.mapAttrs (n: c: { inherit (c) privateUsers extraFlags; }) (lib.getAttrs [ "ticket1" "agent1" ] acer.containers);
    spoolPath = acer.systemd.paths.agent-run-spool.pathConfig;
    spoolWanted = acer.systemd.paths.agent-run-spool.wantedBy;
    spoolService = acer.systemd.services.agent-run-spool.serviceConfig;
    tmpfiles = acer.systemd.tmpfiles.rules;
    user = acer.sam.profile.username;
  };
}
"""
IDLE = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  msi = flake.nixosConfigurations.msi-ms7758.config;
  acer = flake.nixosConfigurations.acer-swift.config;
  asus = flake.nixosConfigurations.asus-b460m.config;
  switch = c: builtins.mapAttrs (n: _: builtins.filter (l: builtins.isString l && builtins.match "X-[A-Za-z]+IfChanged=.*" l != null)
    (builtins.split "\n" c.systemd.units."container@${n}.service".text)) c.services.devEnvironments.instances;
in {
  switch = builtins.mapAttrs (_: switch) { inherit msi asus acer; };
  acer = builtins.mapAttrs (n: _: acer.systemd.services."container-idle-restart-${n}".enable) acer.services.devEnvironments.instances;
  msi = builtins.mapAttrs (n: _: let u = msi.systemd.services."container-idle-restart-${n}"; in {
  inherit (u) restartTriggers wantedBy before;
  container = { inherit (msi.systemd.services."container@${n}") wantedBy restartTriggers; };
  condition = u.unitConfig.ConditionDirectoryNotEmpty or null;
  inherit (u.serviceConfig) Type ExecCondition ExecStart;
  RemainAfterExit = u.serviceConfig.RemainAfterExit or false;
  work = "${msi.services.devEnvironments.stateDir}/${n}/home/work";
  uid = msi.services.devEnvironments.uid;
}) msi.services.devEnvironments.instances;
}
"""
RECEIVE = ["/sammasak/nixos-config.git/git-receive-pack", "/SAMMASAK/nixos-config/GIT-RECEIVE-PACK", "/sammasak/skills/git-receive-pack/"]
PULLS = ["/repos/sammasak/nixos-config/pulls", "/REPOS/sammasak/nixos-config/PULLS/", "/repos/SAMMASAK/skills/pulls"]
ISSUES = [("POST", "/repos/sammasak/nixos-config/issues"), ("PATCH", "/repos/sammasak/nixos-config/issues/3"),
          ("POST", "/repos/sammasak/nixos-config/issues/3/labels"), ("POST", "/REPOS/SAMMASAK/nixos-config/ISSUES/3/LABELS/")]


def caddy_wrong(caddyfile):
    blocks, depth = [], 0
    for s in (l.strip() for l in caddyfile.splitlines() if l.strip()):
        if depth == 0:
            blocks.append([])
        blocks[-1].append(s)
        depth += s.count("{") - s.count("}")
    veth, push, loop = re.compile(r"bind 10\.233\.[0-9]{1,3}\.1"), "bind unix//run/dev-env-egress-push/push.sock", "bind 127.0.0.1"
    wrong = [b[:2] for i, b in enumerate(blocks) if not (i == 0 and b[0] == "{")
             and not (b[0] == "http:// {" and "".join(b[1:2]) == push)
             and not (re.fullmatch(r"http://:(4100|4102|4108|4110|4117) \{", b[0]) and veth.fullmatch("".join(b[1:2])))
             and not (re.fullmatch(r"http://127\.0\.0\.1:(4100|4102|4110|4112|4114|4115) \{", b[0]) and "".join(b[1:2]) == loop)]
    wrong += [s for b in blocks for s in b if re.match(r"bind\s", s) and s not in (push, loop) and not veth.fullmatch(s)]
    return wrong + (["no site"] if len(blocks) < 2 else []) + ([f"depth {depth} at the end"] if depth else [])


IDLE_TREE = ["system.slice/run-wrappers.mount", "user.slice/user-1000.slice/user@1000.service/init.scope",
             "user.slice/user-1000.slice/user@1000.service/session.slice/dbus-broker.service",
             "user.slice/user-1000.slice/user@1000.service/app.slice/dbus.socket"]
BUSY = {"an open pane's session": "user.slice/user-1000.slice/session-c23.scope",
        "an open pane's shell": "system.slice/system-container\\x2dshell.slice/container-shell@2.service",
        "a detached systemd-run --user job": "user.slice/user-1000.slice/user@1000.service/app.slice/a14-probe.service",
        "a background user scope": "user.slice/user-1000.slice/user@1000.service/background.slice/x.scope",
        "a user unit one slice deeper": "user.slice/user-1000.slice/user@1000.service/app.slice/app-x.slice/x.service",
        "a user scope two slices deeper": "user.slice/user-1000.slice/user@1000.service/app.slice/x.slice/y.slice/z.scope"}


def guard_exit(argv, tree):
    with tempfile.TemporaryDirectory() as d:
        payload = os.path.join(d, "payload")
        for rel in tree if tree is not None else []:
            os.makedirs(os.path.join(payload, rel))
        return subprocess.run([argv[0], payload, *argv[2:]], capture_output=True).returncode


def check_idle_restart():
    out = run_eval(IDLE % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    slots, acer, switch = got.get("msi", {}), got.get("acer", {}), got.get("switch", {})
    check(bool(slots), f"msi's slots each have an idle-restart unit ({out.stderr.strip()[-300:]})")
    agents = {n: on for n, on in acer.items() if n.startswith("agent") or n.startswith("ticket")}
    check(agents and not any(agents.values()) and any(on for n, on in acer.items() if n not in agents),
          f"acer's ephemeral agent and ticket containers get no idle-restart unit, its dev slots do ({acer})")
    check(sorted(switch) == ["acer", "asus", "msi"] and all(switch.values()), f"msi, asus and acer each have slots ({switch})")
    for host, units in switch.items():
        for n, lines in units.items():
            check(lines == ["X-RestartIfChanged=false"],
                  f"{host} {n}: a switch skips the running guest whatever changed in its unit, no reload and no restart ({lines})")
    for n, u in slots.items():
        container = f"container@{n}.service"
        argv = u["ExecCondition"].split()
        check(u["restartTriggers"] == [] and u["before"] == [container]
              and u["condition"] == "!" + u["work"] and u["Type"] == "oneshot" and u["RemainAfterExit"] is False
              and u["ExecStart"].endswith(f"/systemctl --no-block try-restart {container}")
              and argv[0].endswith("/bin/find") and argv[1] == f"/sys/fs/cgroup/environments.slice/{container}/payload",
              f"{n}: every start and every switch restart it, so a second start runs again, only while work/ is empty, judged from the host's "
              f"cgroup tree ({u})")
        check("machines.target" in u["container"]["wantedBy"] and u["container"]["restartTriggers"] == [],
              f"{n}: machines.target starts it at boot and a switch never reloads it into a new guest system ({u['container']})")
        busy = {what: guard_exit(argv, IDLE_TREE + [rel]) for what, rel in BUSY.items()}
        check(guard_exit(argv, IDLE_TREE) == 0 and all(busy.values()) and guard_exit(argv, None) != 0,
              f"{n}: the guard passes a lingering user manager alone, skips {', '.join(BUSY)}, and skips when the "
              f"slot's cgroup tree is unreadable ({busy})")


def check_push_filter():
    out = run_eval(PUSH % {"root": json.dumps(ROOT)})
    acer = json.loads(out.stdout) if out.returncode == 0 else {}
    f = acer.get("filter", {})
    slots = f.get("slots", {})
    check(slots and all(v == {"repos": acer.get("repos"), "branches": PANE_BRANCHES if n == "acer-swift-host" else ["pool"]}
                        and n.startswith("acer-swift-") for n, v in slots.items()) and "acer-swift-host" in slots
          and f.get("User") == acer.get("egressUser") == "dev-env-egress" and f.get("DynamicUser") is True
          and acer.get("egressDynamic") is True and f.get("PrivateNetwork") is True and f.get("RestrictAddressFamilies") == ["AF_UNIX"],
          f"acer's filter reads each slot's repositories and branch prefixes, pool alone for a guest and pool, fix, feat, dash and docs for the host's own site, with no network, as the proxy's dynamic user dev-env-egress, so the sockets share one uid and lukas owns none ({f or out.stderr.strip()[-300:]})")
    ticket = acer.get("ticket1", {})
    sites = sites_of(acer.get("caddy", ""))
    lane_ticket = sites.get("lane-ticket1", "")
    lane_agent = sites.get("lane-agent1", "")
    sudo = [command for rule in ticket.get("sudoRules", []) for command in rule.get("commands", [])]
    check(ticket.get("ephemeral") is True and ticket.get("headless") == []
          and "slots=(agent1)" in ticket.get("run", "") and 'slot=ticket1' in ticket.get("run", "")
          and not any("agent-run" in command.get("command", "") for command in sudo),
          f"ticket1 is an ephemeral guest with no headless agent; ordinary dispatch lists agent1 alone and no sudo rule grants agent-run (an owner gate) ({ticket.get('ephemeral')}, {ticket.get('headless')}, {sudo})")
    userns = ticket.get("userns", {})
    check(set(userns) == {"ticket1", "agent1"} and all(
              type(u["privateUsers"]) is int and u["privateUsers"] >= 65536 and u["privateUsers"] % 65536 == 0
              and "--private-users-ownership=auto" in u["extraFlags"] for u in userns.values())
          and len({u["privateUsers"] for u in userns.values()}) == 2,
          f"ticket1 and agent1 run in their own user namespace: uid 0 inside is an unprivileged host range base, never 0 ({userns})")
    service, user = ticket.get("spoolService", {}), ticket.get("user", "")
    rules = ticket.get("tmpfiles", [])
    check(ticket.get("spoolPath") == {"DirectoryNotEmpty": "/run/agents/spool/new"} and ticket.get("spoolWanted") == ["paths.target"]
          and service.get("Type") == "oneshot" and service.get("ExecStart", "").endswith("/bin/agent-run --spool")
          and "User" not in service and "DynamicUser" not in service
          and f"d /run/agents/spool/new 0700 {user} root -" in rules and f"d /run/agents/spool/tmp 0700 {user} root 1h" in rules
          and "d /run/agents/inbox 0700 root root 1h" in rules and "d /run/agents/spool 0755 root root -" in rules and "d /run/agents/results 0755 root root 1h" in rules,
          f"--local dispatch is a spool: {user} writes only spool/tmp and spool/new under a root-owned spool, a path unit starts the root agent-run-spool.service, which drains into a root-only inbox ({ticket.get('spoolPath')}, {service}, {[r for r in rules if '/run/agents/' in r]})")
    local = json.loads(ticket.get("localJson", "{}"))
    host_site = sites.get("ticket-free-host", "")
    check(ticket.get("freeJson") is None and not host_site and "127.0.0.1:4114" not in acer.get("caddy", "")
          and not any("pi_ticket_free_key" in v for v in sites.values()) and "pi-ticket-free" not in ticket.get("keys", ""),
          "the free hosted ticket route is off by default: no free.json, no 4114 signer, no free key extracted or signed")
    prepare_site = sites.get("ticket-prepare-host", "")
    check("http://127.0.0.1:4115 {" in acer.get("caddy", "") and "pi_ticket_prepare_key" in prepare_site
          and "pi_ticket_free_key" not in prepare_site and "pi_lane_key" not in prepare_site,
          "local preparation has only the local ticket key on loopback")
    for host_site in (host_site, prepare_site):
        if not host_site:
            continue
        wrong = site_wrong(host_site, r"http://[0-9.]+:\d+", [
            ("POST", "/v1/chat/completions", 502), ("GET", "/v1/chat/completions", False),
            ("POST", "/v1/models", False), ("GET", "/status", False)])
        check(not wrong, f"ticket endpoint accepts only completion POSTs ({wrong})")
    check(local.get("agent_run", "").endswith("/bin/agent-run") and local.get("repos") == acer.get("repos")
          and local.get("model") and local.get("gateway") and local.get("paddock")
          and 'Bearer {file./run/credentials/dev-env-egress.service/pi_ticket_key}' in lane_ticket
          and 'Bearer {file./run/credentials/dev-env-egress.service/pi_lane_key}' in lane_agent
          and "pi_ticket_key" not in lane_agent
          and '"pi-lane"' in ticket.get("keys", "") and '"pi-ticket"' in ticket.get("keys", ""),
          f"ticket1 has its local dispatch settings and uses only pi-ticket while agent1 retains pi-lane ({local}, {lane_ticket[-250:]}, {lane_agent[-250:]})")
    start = ticket.get("start", "")
    check("--project \"$PROJECT\"" in start and "--check-timeout \"$CHECK_TIMEOUT\"" in start
          and "--runner 'devenv shell --'" in start and "PI_OFFLOAD_SPILL=" in start
          and "PI_OFFLOAD_HARNESS=" in start and "PI_OFFLOAD_TARGET=" in start and "PICODE_EP=" in start
          and "bash -eo pipefail -c \"$check\"" in start
          and all(field in start for field in ("served_models", "models", "pi_tokens", "tokens_in", "tokens_out", "tool_errors", "stop_reason")),
          f"ticket1 preflights the exact check before inference, invokes pi-offload with project, timeout, devenv runner and spill, then emits telemetry without patch paths ({start[-900:]})")
    d = "/run/exec-pool-push-filter-metrics"
    check(f.get("textfile") == f"{d}/push-filter.prom" and f.get("RuntimeDirectory") == ["exec-pool-push-filter", d.removeprefix("/run/")]
          and f"--collector.textfile.directory={d}" in f.get("exporter", []),
          f"acer's filter counts its pushes in a textfile of its own runtime directory, which node-exporter reads ({ {k: f.get(k) for k in ('textfile', 'RuntimeDirectory')} })")
    preserved = {n: p for n, p in (("exec-pool-push-filter", f.get("RuntimeDirectoryPreserve")),
                                   ("dev-env-egress", (acer.get("egressRuntime") or [None, None])[1]))
                 if p not in (None, False, "no")}
    check(f.get("DynamicUser") is True and acer.get("egressDynamic") is True and not preserved,
          f"no DynamicUser unit on the egress path preserves its runtime directories: systemd would put them under "
          f"/run/private (root 0700), out of the other unit's and node-exporter's reach ({preserved})")
    sites = sites_of(acer.get("caddy", ""))
    check(f.get("listen") == "/run/exec-pool-push-filter" and "X-Pool-Slot" not in acer.get("caddy", ""),
          f"acer's filter listens in its own runtime directory, one socket per slot, and no site names a slot by a header ({f.get('listen')})")
    for slot in slots:
        n = slot.removeprefix("acer-swift-")
        site = sites.get(f"github-{n}", "")
        check(set(re.findall(r"unix/(\S+)", site)) == {f"/run/exec-pool-push-filter/{slot}.sock"},
              f"{n}'s site proxies to the filter's socket of {slot} and to no other socket ({sorted(set(re.findall(r'unix/(.+)', site)))})")
        if n == "host":
            continue
        if n == "ticket1":
            with tempfile.TemporaryDirectory() as t:
                stub = re.sub(r"unix/\S+", f"unix/{t}/filter.sock", site)
                cases = ([("POST", path, 502) for path in RECEIVE] + [("POST", path, False) for path in PULLS]
                         + [(method, path, False) for method, path in ISSUES]
                         + [("GET", "/repos/sammasak/nixos-config/issues", False), ("POST", "/graphql", False),
                            ("GET", "/sammasak/nixos-config/info/refs?service=git-upload-pack", 502)])
                wrong = site_wrong(stub, r"https://(api\.)?github\.com", cases) if site else ["no site"]
                check(not wrong and site.find("handle @receive {") < site.find("handle @git {"),
                      f"ticket1 can fetch and use the pool push filter while REST and GraphQL are denied ({wrong})")
            continue
        check(site.find("handle @receive {") < site.find("handle @git {")
              and -1 < site.find("handle @pulls {") < site.find("handle @read {")
              and -1 < site.find("handle @pullEdit {") < site.find("handle @read {") and "@write" not in site,
              f"{n}'s site sends receive-pack and pull request creation and edit to the filter as {slot}, ahead of its git and read routes, and has no direct write route")
        filtered_slot(f"acer's {n}", site, r"https://(api\.)?github\.com")
    push_site("acer", sites.get("github-push", ""), r"https://(api\.)?github\.com", True)
    push = "/run/dev-env-egress-push/push.sock"
    check(f.get("push") == push and f"bind unix/{push}\n" in sites.get("github-push", "") and acer.get("egressRuntime") == ["dev-env-egress-push", None],
          f"the filter calls back on the push site's socket in the proxy's own runtime directory dev-env-egress-push, which is not preserved ({f.get('push')}, {acer.get('egressRuntime')})")
    check_ntfy_site(sites.get("ntfy-host", ""), acer.get("ntfyPort"))
    caddy = acer.get("caddy", "")
    check(not caddy_wrong(caddy) and all(caddy_wrong(caddy + s) for s in CADDY_SEEDS),
          f"acer's proxy Caddyfile is its global options, the push site bound to its unix socket, sites on an egress port bound to a guest veth's host address (10.233.<i>.1), and the host's own anthropic, gateway, ntfy and github sites (hostEgress) on 127.0.0.1, no other bind; a site on every address, an egress port or the host's github site on the LAN address, a guest's unix socket or a loopback site with no bind is caught ({caddy_wrong(caddy)})")
    check_guard(acer, out.stderr.strip()[-300:])
    check_guest_ip(acer.get("guests", {}), {e["veth"].removeprefix("ve-"): e["hostAddress"] for e in acer.get("egressListeners", [])})
    check_otel(acer.get("guests", {}), {e["veth"].removeprefix("ve-"): e["hostAddress"] for e in acer.get("egressListeners", [])}, sites)
    check_twin_order(acer.get("caddy", ""))
    check_agent1(acer.get("agent1", {}))


def check_agent1(a):
    unit = "dev-environments-firewall.service"
    check(a.get("requires") == [unit] and unit in a.get("after", []), f"acer's container@agent1 requires and starts after the guard's unit ({a.get('requires')}, {a.get('after')})")
    base, binds = a.get("privateUsers"), a.get("binds", [])
    check(isinstance(base, int) and 0x70000000 <= base < 1 << 31 and base % 65536 == 0 and "--private-users-ownership=auto" in a.get("extraFlags", [])
          and binds and all(m.endswith(":idmap") == ro for m, ro in binds),
          f"acer's agent1 runs in its own 65536-id block from 0x70000000 with its root tree mapped; its read-only binds are id-mapped, its writable ones not ({base}, {a.get('extraFlags')}, {binds})")
    check(isinstance(base, int) and set(a.get("allowed", [])) >= {"vu-agent1-1000", str(base + 1000)},
          f"acer's host daemon allows agent1's user by name and by its bare mapped uid ({a.get('allowed')})")
    check(all(f"--load-credential={f}:/run/agents/agent1/{f}" in a.get("extraFlags", []) for f in ("spec.env", "prompt.md", "check"))
          and not any(m.startswith("/task") for m, _ in binds),
          f"acer's agent1 takes the task files as nspawn credentials and binds no /task ({a.get('extraFlags')}, {binds})")
    check(a.get("ephemeral") is True, f"acer's agent1 container has an ephemeral root ({a.get('ephemeral')})")
    check(a.get("runtime") == "2h" and a.get("Slice") == "environments-agents.slice" and a.get("memory") == "6G",
          f"acer's agent runs at most 2 h, in the agents slice capped at 6G ({a.get('runtime')}, {a.get('Slice')}, {a.get('memory')})")
    check_agent_stop(a.get("unit", {}))


FAKE = r"""import itertools, json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps([name, *args]) + "\n")
if name == "git" and args[2] == "push":
    with open(log) as f:
        pushes = sum(e[0] == "git" and e[3] == "push" for e in map(json.loads, f))
    sys.exit(pushes <= int(os.environ.get("FAKE_PUSH_FAILS", "0")))
if name == "git":
    sys.exit(int(os.environ.get({"diff": "FAKE_DIRTY", "commit": "FAKE_COMMIT_FAIL"}.get(args[2], "-"), "0")))
if name == "timeout":
    os.execv(args[1], args[1:])
if name == "setpriv":
    rest = list(itertools.dropwhile(lambda a: a.startswith("--"), args))
    os.execv(rest[0], rest)
"""
STORE_TOOL = re.compile(r"/nix/store/[^\s/]+/bin/(?:systemctl|setpriv|git)(?![\w.-])|/nix/store/[^\s/]+-agent-park(?![\w.-])")
PUSH_ARGS = ["push", "origin", "HEAD:refs/heads/pool/t-9"]
ALWAYS = str(10 ** 9)


def agent_script(u, which, git_dir=True, **env):
    b, work, stop = u.get("bins", {}), u.get("WorkingDirectory", "").removeprefix("-"), u.get("stop", "")
    park = re.search(r"/nix/store/[^\s/]+-agent-park(?![\w.-])", stop)
    if not (work and park and all(b.get(k) for k in ("git", "timeout", "setpriv", "systemctl"))):
        return None, f"not run: no work tree, park path or tool path ({work}, {park}, {b})", []
    with tempfile.TemporaryDirectory() as t:
        fakes = pathlib.Path(t, "bin")
        fakes.mkdir()
        for n in ("git", "timeout", "setpriv", "systemctl", "sleep"):
            (fakes / n).write_text(f"#!{sys.executable}\n{FAKE}")
            (fakes / n).chmod(0o755)
        tree = pathlib.Path(t, "work")
        (tree / ".git" if git_dir else tree).mkdir(parents=True)
        texts = {"park": pathlib.Path(park.group(0)).read_text(), "stop": stop}
        subs = {"park": {b["git"]: f"{fakes}/git", b["timeout"]: f"{fakes}/timeout", work: str(tree)},
                "stop": {park.group(0): f"{t}/park", b["setpriv"]: f"{fakes}/setpriv", b["systemctl"]: f"{fakes}/systemctl", work: str(tree)}}
        shells = {}
        for k, text in texts.items():
            for old, new in subs[k].items():
                text = text.replace(old, new)
            shell = shells[k] = text.split("\n", 1)[0].removeprefix("#!")
            left = [m.group(0) for m in STORE_TOOL.finditer(text)]
            if left or not re.fullmatch(r"/nix/store/[^\s/]+/bin/bash", shell):
                return None, f"not run: the {k} copy still holds {left} or its shell is {shell}", []
            pathlib.Path(t, k).write_text(text)
            pathlib.Path(t, k).chmod(0o755)
        log = pathlib.Path(t, "log")
        proc = subprocess.Popen([shells[which], f"{t}/{which}"],
                                env={"PATH": f"{fakes}:{os.environ['PATH']}", "FAKE_LOG": str(log), "ID": "t-9", **env},
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            err = proc.communicate(timeout=30)[1]
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            rc, err = None, "timed out after 30 s: " + proc.communicate()[1][-300:]
        return rc, err, [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []


def pushes(log):
    return [e[3:] for e in log if e[0] == "git" and e[3] == "push"]


def timed(log):
    return [e[1] for e in log if e[0] == "timeout" and e[5:] == PUSH_ARGS]


def systemctl(log):
    return [e[1:] for e in log if e[0] == "systemctl"]


def span_seconds(span):
    units = {"": 1, "s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600}
    parts = re.findall(r"(\d+)\s*([a-z]*)", str(span))
    return sum(int(n) * units[u] for n, u in parts) if parts and all(u in units for _, u in parts) else None


def check_agent_stop(u):
    post = u.get("ExecStopPost")
    check(isinstance(post, list) and len(post) == 1 and post[0].startswith("+"),
          f"acer's agent unit has exactly one ExecStopPost entry and it runs privileged with +, so no failing entry before it skips the push ({post})")
    check(u.get("ImportCredential") == ["spec.env", "prompt.md", "check"] and u.get("condition") == "spec.env",
          f"acer's agent unit imports spec.env, prompt.md and check as credentials and runs only with spec.env ({u.get('ImportCredential')}, {u.get('condition')})")
    start = u.get("start", "")
    check(u.get("pre") is None and u.get("type") == "simple",
          f"acer's agent unit runs nothing before its start forks (no ExecStartPre, Type simple), so the guest's boot and nspawn's READY never wait on the host's veth address, which nixos-containers adds in ExecStartPost ({u.get('pre')}, {u.get('type')})")
    wait, prep = start.find(f"http://{u.get('hostAddress')}:"), start.find("-agent-prepare")
    check(-1 < wait < prep < start.find('exec < "'),
          f"acer's agent-start waits for its host address before agent-prepare's lane probe and clone, and only then reads the prompt (wait at {wait}, prepare at {prep})")
    load = start.find('. "${CREDENTIALS_DIRECTORY:-/run/credentials/agent.service}/spec.env"')
    check(-1 < start.find("set -a") < load < start.find("$MODEL"),
          f"acer's agent-start exports spec.env from its credentials before it reads MODEL (set -a at {start.find('set -a')}, load at {load}, first $MODEL at {start.find('$MODEL')})")
    lines = start.splitlines()
    decide = [ln for ln in lines if "$result ==" in ln and ln.strip().endswith("then exit 0; fi")] + [ln for ln in lines if ln.strip() == 'exit "$rc"']
    shell = start.split("\n", 1)[0].removeprefix("#!")
    cases = [("failed", 1, "", 0), ("invalid", 2, "", 0), ("garbage", 1, "", 1), ("passed", 0, "", 0), ("error", 70, "", 70),
             ("error", 70, "oracle-unavailable", 0), ("error", 70, "stuck", 70), ("error", 1, "oracle-unavailable", 1)]
    got = [subprocess.run([shell, "-c", f"result={r}; rc={c}; stop={s}\n" + "\n".join(decide)]).returncode if len(decide) == 3 else None
           for r, c, s, _ in cases]
    check(got == [w for *_, w in cases],
          f"acer's agent-start exit decision, run alone: (failed,1) (invalid,2) (garbage,1) (passed,0) exit 0,0,1,0; an internal (error,70) keeps 70, "
          f"and (error,70) with stop_reason oracle-unavailable (pi-offload's check hit the heavy-lock wait, exit 75) exits 0, so the slot ends cleanly "
          f"while a real internal error still fails container@agent1 ({got}, {decide})")
    check('echo "agent: result=$result rc=$rc${stop:+ stop_reason=$stop}"' in start,
          "acer's agent-start logs the task result with pi-offload's stop_reason when there is one")

    rc, err, log = agent_script(u, "park", FAKE_PUSH_FAILS="2")
    check(rc == 0 and pushes(log) == [PUSH_ARGS] * 3 and timed(log) == ["100"] * 3 and [e for e in log if e[0] == "sleep"] == [["sleep", "10"]] * 2
          and "fail" not in err.lower(),
          f"park, its push failing twice, pushes pool/t-9 three times, each under timeout 100, pausing 10 s twice, and exits 0 quietly (exit {rc}, {len(pushes(log))} pushes, timeouts {timed(log)}, sleeps {[e for e in log if e[0] == 'sleep']}, stderr {err.strip()[-200:]!r})")

    rc, err, log = agent_script(u, "park", FAKE_PUSH_FAILS=ALWAYS)
    sleeps = [e for e in log if e[0] == "sleep"]
    check(rc not in (0, None) and pushes(log) == [PUSH_ARGS] * 5 and len(sleeps) == 4
          and any("pool/t-9" in l and "fail" in l for l in err.splitlines()),
          f"park, its push always failing, pushes five times with four pauses, exits non-zero and names pool/t-9 as failed on stderr (exit {rc}, {len(pushes(log))} pushes, {len(sleeps)} sleeps, stderr {err.strip()[-200:]!r})")
    limits = [int(x) for x in timed(log) if x.isdigit()]
    worst = len(pushes(log)) * max(limits) + sum(int(e[1]) for e in sleeps if len(e) > 1 and e[1].isdigit()) if limits and rc is not None else None
    stop_sec = span_seconds(u.get("TimeoutStopSec"))
    check(worst is not None and stop_sec is not None and worst < stop_sec,
          f"TimeoutStopSec covers park's worst case as run, attempts times the per-attempt timeout plus the pauses ({worst} s < {stop_sec} s from {u.get('TimeoutStopSec')!r})")

    rc, err, log = agent_script(u, "park", FAKE_DIRTY="0")
    check(rc == 0 and not any(e[0] == "git" and e[3] == "commit" for e in log) and pushes(log) == [PUSH_ARGS],
          f"park with a clean index commits nothing and still pushes (exit {rc}, {[e[3] for e in log if e[0] == 'git']})")
    rc, err, log = agent_script(u, "park", FAKE_DIRTY="1", FAKE_PUSH_FAILS="2")
    order = [e[3] for e in log if e[0] == "git" and e[3] in ("commit", "push")]
    check(rc == 0 and order == ["commit", "push", "push", "push"],
          f"park with a dirty index commits once, before the first push, not once per attempt (exit {rc}, {order})")
    rc, err, log = agent_script(u, "park", FAKE_DIRTY="1", FAKE_COMMIT_FAIL="1")
    check(rc not in (0, None) and not pushes(log), f"park whose commit fails exits non-zero and pushes nothing (exit {rc}, {len(pushes(log))} pushes)")

    rc, err, log = agent_script(u, "stop", git_dir=False, SERVICE_RESULT="success")
    check(rc == 0 and log == [["systemctl", "poweroff", "--no-block"]],
          f"stop with no .git in the work tree powers off at once and runs no park ({rc}, {log[:4]})")
    rc, err, log = agent_script(u, "stop", SERVICE_RESULT="success")
    priv = [e for e in log if e[0] == "setpriv"]
    check(rc == 0 and systemctl(log) == [["poweroff", "--no-block"]] and pushes(log) == [PUSH_ARGS] and len(priv) == 1 and log.index(priv[0]) == 0
          and f"--reuid={u.get('User')}" in priv[0] and f"--regid={u.get('group')}" in priv[0],
          f"stop after a successful run pushes through setpriv as {u.get('User')}:{u.get('group')} and powers off, with no systemctl exit (exit {rc}, systemctl {systemctl(log)}, setpriv {priv[:1]})")
    rc, err, log = agent_script(u, "stop", SERVICE_RESULT="timeout")
    check(rc not in (0, None) and systemctl(log) == [["exit", "1", "--no-block"]] and pushes(log) == [PUSH_ARGS],
          f"stop after a run that timed out still pushes, then exits the container with 1 and fails, without powering off (exit {rc}, systemctl {systemctl(log)})")
    for reason in ("timeout", "exit-code"):
        rc, err, log = agent_script(u, "stop", TICKET="1", SERVICE_RESULT=reason)
        check(rc == 0 and log == [["systemctl", "poweroff", "--no-block"]],
              f"local ticket ending with {reason} powers down without pushing ({rc}, {log[:4]})")
    rc, err, log = agent_script(u, "stop", TICKET="1", SERVICE_RESULT="success", FAKE_DIRTY="1")
    commits = [e for e in log if e[0] == "git" and e[3] == "commit"]
    check(rc == 0 and len(commits) == 1 and "Pi-Run: t-9" in commits[0] and pushes(log) == [PUSH_ARGS],
          f"only a successful ticket parks its changes with the task id ({rc}, {commits})")
    rc, err, log = agent_script(u, "stop", SERVICE_RESULT="success", FAKE_PUSH_FAILS=ALWAYS)
    check(rc not in (0, None) and systemctl(log) == [["exit", "1", "--no-block"]] and len(pushes(log)) == 5,
          f"stop whose park cannot push exits the container with 1 and fails, without powering off (exit {rc}, systemctl {systemctl(log)}, {len(pushes(log))} pushes)")


def filtered_slot(what, site, upstream_re):
    GitHubRecorder.seen, GitHubRecorder.overrides = [], []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    # point the site at a socket in a temp dir that nothing serves, so a receive-pack is a 502, never GitHub's
    with tempfile.TemporaryDirectory() as t:
        local = re.sub(r"unix/\S+", f"unix/{t}/filter.sock", site)
        check(set(re.findall(r"unix/(\S+)", local.split("\n", 2)[2])) == {f"{t}/filter.sock"},
              f"{what} site under test proxies to no socket outside its temp dir")
        try:
            cases = ([("POST", p, 502) for p in RECEIVE + PULLS] + [("POST", "/graphql", False)]
                               + [(m, p, 502) for m, p in ISSUES]
                               + [("POST", "/repos/sammasak/nixos-config/labels", False),
                                  ("PATCH", "/repos/sammasak/nixos-config/labels/bug", False),
                                  ("GET", "/repos/sammasak/nixos-config/labels", True),
                                  ("GET", "/sammasak/nixos-config/info/refs?service=git-receive-pack", True),
                                  ("POST", "/repos/sammasak/nixos-config/issues/1/comments", 502),
                                  ("POST", "/repos/sammasak/nixos-config/issues/1/assignees", 502),
                                  ("PATCH", "/repos/sammasak/nixos-config/pulls/12", 502),
                                  ("PATCH", "/REPOS/SAMMASAK/nixos-config/PULLS/12/", 502),
                                  ("POST", "/repos/sammasak/nixos-config/pulls/12/requested_reviewers", False),
                                  ("POST", "/repos/sammasak/nixos-config/pulls/12/comments", False),
                                  ("PATCH", "/repos/sammasak/nixos-config/issues/comments/5", False),
                                  ("PATCH", "/repos/sammasak/nixos-config/pulls/comments/5", False),
                                  ("POST", "/repos/x/pub/pulls", False), ("POST", "/REPOS/x/pub/PULLS/", False),
                                  ("POST", "/repos/sammasak/nixos-config/statuses/" + "0" * 40, False),
                                  ("POST", "/repos/sammasak/nixos-config/check-runs", False),
                                  ("PATCH", "/repos/sammasak/nixos-config/check-runs/1", False),
                                  ("POST", "/repos/sammasak/nixos-config/check-suites", False),
                                  ("GET", "/repos/sammasak/nixos-config/pulls?override", True,
                                   {"X-HTTP-Method-Override": "PATCH"}, 2)])
            wrong = site_wrong(local, upstream_re, cases, f"http://127.0.0.1:{upstream.server_port}")
        finally:
            upstream.shutdown()
    check(GitHubRecorder.overrides == [] and "/repos/sammasak/nixos-config/pulls?override" in [p for p, _ in GitHubRecorder.seen],
          f"{what} site strips a client's X-HTTP-Method-Override before GitHub ({GitHubRecorder.overrides})")
    check(wrong == [] and not any("receive-pack" in p.split("?")[0] or p.lower().rstrip("/").endswith(("/pulls", "/issues/3/labels", "/issues", "/issues/3", "/comments", "/assignees"))
                                  or p.startswith("/graphql") or re.search(r"/pulls/[0-9]+/?$", p, re.I) for p, _ in GitHubRecorder.seen)
          and not any("/issues/1/" in p for p, _ in GitHubRecorder.seen),
          f"{what} site lets no receive-pack, pull request creation or edit, issue write, comment, assignment or GraphQL past the filter, refuses another repository's and the repository's labels, a comment's edit, review comments and reviewer requests, and still passes the ref listing and other API calls ({wrong})")


def push_site(host, push, upstream_re, signed):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        wrong = site_wrong(push, upstream_re, [
            ("POST", "/sammasak/nixos-config.git/git-receive-pack", 200), ("POST", "/sammasak/skills/git-receive-pack", 200),
            ("POST", "/x/pub/git-receive-pack", False), ("GET", "/sammasak/skills/git-receive-pack", False),
            ("POST", "/sammasak/skills/git-upload-pack", False), ("POST", "/repos/sammasak/skills/pulls", True),
            ("POST", "/repos/x/pub/pulls", False), ("GET", "/repos/sammasak/skills/pulls", False),
            ("POST", "/repos/sammasak/skills/issues/1/comments", True), ("POST", "/repos/sammasak/skills/pulls/1/comments", False),
            ("POST", "/repos/sammasak/skills/issues/1/assignees", True),
            ("POST", "/sammasak/skills/../x/git-receive-pack", False), ("POST", "/sammasak%2fskills/git-receive-pack", False),
            ("POST", "/graphql", False), ("GET", "/graphql", False), ("POST", "/graphql/x", False),
            ("POST", "/repos/sammasak/skills/issues", True), ("PATCH", "/repos/sammasak/skills/issues/3", True),
            ("POST", "/repos/sammasak/skills/issues/3/labels", True), ("POST", "/repos/x/pub/issues", False),
            ("POST", "/REPOS/SAMMASAK/skills/ISSUES/3/LABELS/", True),
            ("POST", "/repos/sammasak/skills/labels", False), ("PATCH", "/repos/sammasak/skills/labels/bug", False),
            ("PUT", "/repos/sammasak/skills/issues/3/labels", False),
            ("PATCH", "/repos/sammasak/skills/pulls/3", 200), ("POST", "/repos/sammasak/skills/pulls/3", False),
            ("GET", "/repos/sammasak/skills/pulls/3", False), ("PATCH", "/repos/x/pub/pulls/3", False),
        ], f"http://127.0.0.1:{upstream.server_port}") if push else ["no push site"]
    finally:
        upstream.shutdown()
    check(wrong == [] and GitHubRecorder.seen and all(bool(a) == signed for _, a in GitHubRecorder.seen),
          f"{host}'s push site {'signs' if signed else 'forwards, unsigned,'} a listed repository's receive-pack and pull request creation and edit, issue write, comment, assignment and GraphQL, alone; the two receive-packs answer 200 because the site forwards them to the recorder, which answers 200 ({wrong})")


def check_github_proxy(site):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as t:
        try:
            wrong = site_wrong(re.sub(r"unix/\S+", f"unix/{t}/filter.sock", site), r"https://(api\.)?github\.com", GITHUB_CASES,
                               f"http://127.0.0.1:{upstream.server_port}")
        finally:
            upstream.shutdown()
    check(wrong == [], f"the GitHub site lets agents do pull request work and git, fetch any other repository, sends issue writes, comments and assignments, pull request edits, GraphQL and every receive-pack to the filter, and refuses the repository's labels, merges, refs, contents, workflows, releases, reviews, comment edits, review comments, reviewer requests, dot segments and anything but a fetch off the list ({wrong})")
    seen = {p.split("?")[0]: a for p, a in GitHubRecorder.seen if p.split("?")[0] in GITHUB_SIGNED}
    check(seen.keys() == GITHUB_SIGNED.keys() and all(bool(seen[p]) == signed for p, signed in GITHUB_SIGNED.items()),
          f"a listed repository's git requests reach GitHub with the token, another's with no Authorization ({seen})")


class GitHubRecorder(http.server.BaseHTTPRequestHandler):
    """GitHub as the site's upstream: each path that reached it and the Authorization it carried, each body, and each
    method override header that reached it. It answers any origin, as GitHub's API does."""
    seen = []
    overrides = []
    bodies = []

    def answer(self):
        body = b""
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            while (n := int(self.rfile.readline().split(b";")[0], 16)) > 0:
                body += self.rfile.read(n)
                self.rfile.readline()
            self.rfile.readline()
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        GitHubRecorder.seen.append((self.path, self.headers.get("Authorization")))
        GitHubRecorder.bodies.append(body)
        GitHubRecorder.overrides += self.headers.get_all("X-HTTP-Method-Override") or []
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = do_HEAD = answer

    def log_message(self, *_):
        pass


TOKEN_ROUTES = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  caddy = c: builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  acer = flake.nixosConfigurations.acer-swift;
  withClaude = (acer.extendModules { modules = [ ({ lib, ... }: { services.devEnvironments.instances.agent1.headlessAgents = lib.mkForce [ "claude" ]; }) ]; }).config;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) withClaude.assertions);
  acer = caddy withClaude;
}
"""
ODD_PATHS = ["/V1/messages", "/x/v1/messages", "/v1//messages", "/v1/%6dessages", "/v1/messages/../models", "/v1/messages%2f..%2fmodels", "/v1/messages\\..\\models", "/v1/./messages"]
API_PATHS = ["/api/oauth/usage/x", "/api/oauth/usage/", "/API/oauth/usage", "/api/oauth/profile", "/api/hello", "/x/api/oauth/usage"]


def check_ntfy_site(site, port):
    """acer's ntfy site (hostEgress) publishes to the fleet topics alone, POST or PUT, with the publish token it loads
    as a credential, and refuses anything else, homelab-owner included (only lenovo's egress pages the owner) and
    homelab-coordinator (only Alertmanager pages the coordinator); the agents' skill posts here with no header of their own."""
    topics = [t for t in re.findall(r'"([a-z-]+)"', pathlib.Path(ROOT, "modules/homelab/ntfy-topics.nix").read_text())
              if t not in ("homelab-owner", "homelab-coordinator")]
    with tempfile.TemporaryDirectory() as d:
        token = pathlib.Path(d, "ntfy_publish_token")
        token.write_text("test-token")
        site = site.replace("/run/credentials/dev-env-egress.service/ntfy_publish_token", str(token))
        GitHubRecorder.seen = []
        stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        try:
            cases = ([("POST", f"/{t}", 200) for t in topics] + [("PUT", f"/{topics[0]}", 200)]
                     + [(m, p, False) for m, p in [("GET", f"/{topics[0]}"), ("POST", "/"), ("POST", "/homelab-other"),
                                                    ("POST", "/homelab-owner"), ("PUT", "/homelab-owner"),
                                                    ("POST", "/homelab-coordinator"),
                                                    ("POST", f"/{topics[0]}/json"), ("POST", f"//{topics[0]}"),
                                                    ("GET", f"/{topics[0]}/json?poll=1"), ("DELETE", f"/{topics[0]}")]])
            wrong = (site_wrong(site, rf"http://[0-9.]+:{port}", cases, f"http://127.0.0.1:{stub.server_port}")
                     if site and port else ["no site" if not site else "no ntfy port in the facts"])
        finally:
            stub.shutdown()
    auth = {a for _, a in GitHubRecorder.seen}
    check(len(topics) == 4 and wrong == [] and auth == {"Bearer test-token"},
          f"acer's ntfy site (127.0.0.1:4112) publishes to {topics} by POST or PUT with the loaded publish token, and "
          f"refuses a read, another topic, homelab-owner, homelab-coordinator, the root, a subpath, a doubled slash and DELETE ({wrong}, {sorted(auth, key=str)})")


def check_token_routes():
    out = run_eval(TOKEN_ROUTES % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [], f"acer with a headless claude agent fails no assertion ({got.get('failing', out.stderr.strip()[-300:])})")
    host, route, upstream = "acer", "anthropic", r"https://api\.anthropic\.com"
    expected = [("POST", "/v1/messages?beta=true", 200), ("GET", "/v1/models", 200), ("GET", "/v1/models?after=a%2Fb//c", 200)]
    sites = sites_of(got.get(host, ""))
    for user, usage in (("agent1", False), ("host", 200)):
        allowed = expected + [("GET", "/api/oauth/usage", usage)]
        site = sites.get(f"{route}-{user}", "")
        GitHubRecorder.seen = []
        stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        try:
            cases = allowed + [(expected[0][0], p, False) for p in ODD_PATHS + API_PATHS + ["/api/oauth/usage"]] + [("GET", p, False) for p in API_PATHS]
            wrong = site_wrong(site, upstream, cases, f"http://127.0.0.1:{stub.server_port}") if site else ["no site"]
        finally:
            stub.shutdown()
        reached = {p for p, _ in GitHubRecorder.seen}
        check(wrong == [] and reached <= {p for _, p, a in allowed if a == 200},
              f"{host}'s {route} route for {user} answers {allowed} and refuses a path outside a lower-case /v1/, an escape, dot segment, doubled slash or backslash in it, and any other /api/ path or method ({wrong}, reached {sorted(reached)})")


def check_guest_ip(guests, hosts):
    """The guests call their egress on their veth's host address; the only proxyd left is gh's unix-socket shim."""
    dev, pi, agent = (guests.get(n, {}) for n in ("dev1", "pi1", "agent1"))
    d, p, a = (hosts.get(n, "") for n in ("dev1", "pi1", "agent1"))
    blocking = {n: guests.get(n, {}).get("bootBlocking") for n in ("dev1", "pi1", "agent1")}
    check(all(v == [] for v in blocking.values()),
          f"no guest unit in the boot transaction (wanted by multi-user or default, and oneshot, notify, forking or with a pre-start) names its veth host address, which comes up only after the guest's boot ({blocking})")
    check(d and dev.get("anthropic") == f"http://{d}:4100" and agent.get("anthropic") == f"http://{a}:4100" and pi.get("anthropic") is None,
          f"a claude guest's ANTHROPIC_BASE_URL is its veth host address, port 4100; a pi guest has none ({dev.get('anthropic')}, {agent.get('anthropic')}, {pi.get('anthropic')})")
    check(p and pi.get("gateway") == f"http://{p}:4110", f"pi1's gateway is http://{p}:4110 ({pi.get('gateway')})")
    check(all(g.get("gitUrl") == [f"http://{h}:4102/"] for g, h in ((dev, d), (pi, p), (agent, a))),
          f"git's insteadOf points at each guest's own 10.233.<i>.1:4102 ({[g.get('gitUrl') for g in (dev, pi, agent)]})")
    check(a and f"http://{a}:4108/livez" in agent.get("probe", ""), f"agent1's lane probe calls http://{a}:4108")
    check(all(g.get("services") == ["github-egress"] and g.get("sockets") == ["github-egress"] for g in (dev, pi, agent)),
          f"no anthropic, gateway or lane proxyd is left in a guest, only gh's shim ({[(g.get('services'), g.get('sockets')) for g in (dev, pi, agent)]})")
    check(all(g.get("shim", {}).get("listen") == ["/run/github-egress.sock"] and g.get("shim", {}).get("exec", "").endswith(f"systemd-socket-proxyd {h}:4102")
              and g.get("gh") == "http_unix_socket: /run/github-egress.sock\n" for g, h in ((dev, d), (pi, p), (agent, a))),
          f"gh's shim listens on the guest's /run/github-egress.sock and forwards to its own 10.233.<i>.1:4102 ({[g.get('shim') for g in (dev, pi, agent)]})")


def check_otel(guests, hosts, sites):
    """A claude guest's Claude Code, hooks and Codex export to its own otel egress, which passes only POST /v1/metrics
    and /v1/logs to the host's relay, stamped with the guest's name; a pi or ticket guest has no route and no export."""
    refused = [("GET", "/v1/metrics", False), ("PUT", "/v1/logs", False)] + [("POST", p, False) for p in (
        "/v1/traces", "/v1/logs/", "/V1/logs", "/x/v1/logs", "/v1//logs", "/v1/%6cogs", "/v1/metrics/../logs", "/", "/v1/messages")]
    for n in ("dev1", "agent1"):
        h, g, site = hosts.get(n, ""), guests.get(n, {}).get("otel", {}), sites.get(f"otel-{n}", "")
        url = f"http://{h}:4117"
        codex = re.findall(r'"otlp-http" = \{ endpoint = "([^"]+)"', g.get("codex", ""))
        check(h and g.get("endpoint") == g.get("harness") == url and g.get("enabled") == "1" and g.get("disabled") is None
              and g.get("resource") == "host.name=acer-swift" and codex == [f"{url}/v1/metrics"],
              f"{n}'s Claude Code, its hooks and Codex export to {url} as host acer-swift ({ {k: v for k, v in g.items() if k != 'codex'} }, codex {codex})")
        wrong = site_wrong(site, r"http://127\.0\.0\.1:4319", [("POST", "/v1/metrics", True), ("POST", "/v1/logs", True)] + refused) if site else ["no site"]
        check(not wrong and f"header_up X-Otel-Worker {n}\n" in site,
              f"{n}'s otel site stamps X-Otel-Worker {n} and passes only POST /v1/metrics and /v1/logs to the relay on 127.0.0.1:4319 ({wrong})")
    pi = guests.get("pi1", {}).get("otel", {})
    check(not any(f"otel-{n}" in sites for n in ("pi1", "ticket1")) and pi.get("endpoint") is None and pi.get("harness") is None,
          f"pi1 and ticket1 get no otel site and pi1's Claude settings export nothing ({sorted(s for s in sites if s.startswith('otel-'))}, {pi.get('endpoint')})")


def first_routes(routes):
    """The routes Caddy runs first for a site: through the single-route subroutes an address-only site is wrapped in."""
    while len(routes) == 1 and not routes[0].get("match") and [h.get("handler") for h in routes[0].get("handle", [])] == ["subroute"]:
        routes = routes[0]["handle"][0].get("routes", [])
    return routes


def guest_check_wrong(listen, routes):
    """Why the first route of the server on 10.233.<i>.1:<port> that can answer (a request-header edit cannot) is not
    `not remote_ip 10.233.<i>.2 -> 403`, else None."""
    guest = re.fullmatch(r"10\.233\.([0-9]+)\.1:[0-9]+", listen)
    if not guest:
        return f"{listen} is no veth host address"
    answering = [r for r in first_routes(routes) if any(h.get("handler") != "headers" for h in r.get("handle", []))]
    first = answering[:1]
    want = [{"not": [{"remote_ip": {"ranges": [f"10.233.{guest[1]}.2"]}}]}]
    codes = re.findall(r'"status_code": ?"?([0-9]+)', json.dumps(first[0].get("handle", []))) if first else []
    if not first or first[0].get("match") != want or codes != ["403"]:
        return f"{listen}: first route {json.dumps(first)[:300]}"
    return None


def check_twin_order(caddyfile):
    """caddy adapt of the evaluated Caddyfile: in every server on a guest veth's host address the guest-source check is
    the first route that can answer, ahead of any handle block of the site (a catch-all handle would otherwise answer
    first); only request-header edits may run before it."""
    caddy = shutil.which("caddy")
    with tempfile.TemporaryDirectory() as d:
        conf = pathlib.Path(d, "Caddyfile")
        conf.write_text(caddyfile)
        res = subprocess.run([caddy or "caddy", "adapt", "--config", str(conf), "--adapter", "caddyfile"],
                             capture_output=True, text=True, env=dict(os.environ, HOME=d)) if caddy else None
    if res is None or res.returncode != 0:
        check(False, f"caddy adapt reads acer's Caddyfile ({res.stderr.strip()[-300:] if res else 'no caddy'})")
        return
    servers = json.loads(res.stdout)["apps"]["http"]["servers"]
    twins = {addr: srv.get("routes", []) for srv in servers.values() for addr in srv.get("listen", []) if addr.startswith("10.233.")}
    wrong = [w for w in (guest_check_wrong(addr, r) for addr, r in sorted(twins.items())) if w]
    check(len(twins) >= 4 and wrong == [],
          f"in each of the {len(twins)} servers on a guest veth's host address the first route that can answer is the 403 to any source but that guest ({wrong})")
    seeded = {"routes": [{"handle": [{"handler": "subroute", "routes": [
        {"handle": [{"handler": "static_response", "status_code": 403}]},
        {"match": [{"not": [{"remote_ip": {"ranges": ["10.233.1.2"]}}]}], "handle": [{"handler": "static_response", "status_code": 403}]}]}]}]}
    check(guest_check_wrong("10.233.1.1:4102", seeded["routes"]) is not None,
          "seeded: a twin whose catch-all handle comes before the guest check is caught")


def check_guard(acer, err):
    check(acer.get("failing") == [], f"acer-swift as committed fails no assertion ({acer.get('failing', err)})")
    script = acer.get("guard", "")
    ruleset = script.partition("<<'EOF'\n")[2].partition("\nEOF")[0]
    rules = [l.strip() for l in ruleset.splitlines() if l.strip()]
    check(rules[:3] == ["add table inet dev-environments", "delete table inet dev-environments", "table inet dev-environments {"]
          and any(re.fullmatch(r"ip daddr \S+ drop", l) for l in rules) and rules[-3:] == ["ct state new drop", "}", "}"]
          and [rules[i + 1] for i, l in enumerate(rules) if l.startswith("type filter hook")][:1] == ['iifname != "ve-*" accept']
          and "chain forward {" in rules and rules[rules.index("chain forward {") + 3] == "meta nfproto ipv6 drop",
          f"acer's guard replaces its table in one transaction; both chains guard every ve-* veth first, the forward chain drops IPv6 next and new connections last ({rules})")
    caches = [f"ip daddr {h} tcp dport {p} accept" for h, p in (re.fullmatch(r"http://([0-9.]+):([0-9]+)/?", u).groups() for u in acer.get("substituters", []) if u.startswith("http://"))]
    start = rules.index("chain forward {") + 3 if "chain forward {" in rules else 0
    forward = rules[start:rules.index("}", start)] if start else []
    check(len(caches) == 1 and forward == ["meta nfproto ipv6 drop", "meta l4proto { tcp, udp } th dport 53 accept", *caches]
          + [f"ip daddr {n} drop" for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")],
          f"acer's forward chain drops IPv6, accepts only DNS and its LAN store cache, then drops 10/8, 172.16/12, 192.168/16 and 169.254/16 ({forward})")
    start = rules.index("chain input {") + 2 if "chain input {" in rules else 0
    inp = rules[start:rules.index("}", start)] if start else []
    listeners = acer.get("egressListeners", [])
    ports = sorted({p for e in listeners for p in e["ports"]})
    drop = re.fullmatch(r'ip daddr 10\.233\.0\.0/16 tcp dport \{ ([0-9, ]+) \} iifname != "ve-\*" drop', inp[0] if inp else "")
    accepts = [re.fullmatch(r'iifname "(ve-[a-z0-9-]+)" ip daddr (10\.233\.[0-9]+\.1) tcp dport \{ ([0-9, ]+) \} accept', rule) for rule in inp]
    got = {m[1]: (m[2], sorted(int(p) for p in m[3].split(", "))) for m in accepts if m}
    check(drop is not None and sorted(int(p) for p in drop[1].split(", ")) == ports == [4100, 4102, 4108, 4110, 4117]
          and inp[1:2] == ['iifname != "ve-*" accept'],
          f"acer's input chain first drops the egress ports to 10.233.0.0/16 from anything but a veth, then passes non-veth traffic ({inp[:2]})")
    want = {e["veth"]: (e["hostAddress"], sorted(e["ports"])) for e in listeners}
    last = max((i for i, m in enumerate(accepts) if m), default=-1)
    check(want and got == want and -1 < last < inp.index("ct state new drop") == len(inp) - 1,
          f"acer's input chain admits each egressed guest to its own veth host address and services only, before the new-connection drop ({got} vs {want})")
    check(got.get("ve-pi1", ("", []))[1] == [4102, 4110] and got.get("ve-dev1", ("", []))[1] == [4100, 4102, 4117]
          and got.get("ve-agent1", ("", []))[1] == [4100, 4102, 4108, 4117],
          f"a pi guest's accept lists only github and the gateway (4102, 4110); a claude guest's anthropic, github and otel, and agent1's also its lane ({got})")
    check(got.get("ve-ticket1", ("", []))[1] == [4102, 4108],
          "ticket1 reaches only GitHub and the ticket lane through its veth")
    nft, unshare = shutil.which("nft"), shutil.which("unshare")
    if nft and unshare and ruleset:
        with tempfile.NamedTemporaryFile("w", suffix=".nft") as f:
            f.write(ruleset)
            f.flush()
            res = subprocess.run([unshare, "-rn", nft, "-c", "-f", f.name], capture_output=True, text=True)
        check(res.returncode == 0, f"nft --check accepts the ruleset ({res.stderr.strip()[-300:]})")
    else:
        check(False, f"nft --check accepts the ruleset (nft {nft}, unshare {unshare}, ruleset {len(ruleset)} chars)")


SIGNER = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  lib = flake.inputs.nixpkgs.lib;
  failing = c: map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  wiring = c: let
    dev = c.services.devEnvironments;
    u = c.systemd.services.dev-env-egress.serviceConfig;
    filter = lib.splitString " " c.systemd.services.exec-pool-push-filter.serviceConfig.ExecStart;
    egressUnits = names: lib.filter (lib.hasPrefix "dev-env-egress") (builtins.attrNames names);
  in {
    load = u.LoadCredential;
    order = { inherit (c.systemd.services.dev-env-egress) requires after; };
    guardAlert = c.systemd.services.dev-environments-firewall.onFailure;
    pre = u.ExecStartPre or [ ];
    services = egressUnits c.systemd.services;
    paths = egressUnits c.systemd.paths;
    secrets = lib.filter (lib.hasPrefix "github_egress_") (builtins.attrNames c.sops.secrets);
    caddy = builtins.readFile (lib.last (lib.splitString " " u.ExecStart));
    failing = failing c;
    filter = {
      exe = builtins.head filter;
      text = builtins.readFile (builtins.head filter);
      slots = builtins.fromJSON (builtins.readFile (builtins.elemAt filter 3));
    };
    guard = c.systemd.services.dev-environments-firewall.script;
    inherit (dev) uid;
    inherit (dev.egress.github) port;
    repos = c.sam.workers.repos;
    inherit (c.networking) hostName;
  };
  seeded = flake.nixosConfigurations.acer-swift.extendModules { modules = [ {
    sam.workers.ghTokenFile = null;
    sam.fleet.listeners.github-egress = { host = "acer-swift"; port = 4190; from = [ "msi-ms7758" ]; };
    services.devEnvironments.instances.host = { };
    sam.fleet.listeners.gh-sign = { host = "acer-swift"; port = 4102; from = [ "msi-ms7758" ]; };
    services.devEnvironments.egress.ntfy.secrets = {
      gh-hosts = "/home/lukas/.config/gh/hosts.yml";
      gh-runtime = "/run/user/1000/gh/hosts.yml";
      gh-climb = "/run/secrets/../../home/lukas/.config/gh/hosts.yml";
    };
  } ]; };
  slotHosts = [ "acer-swift" "asus-b460m" "lenovo" "msi-ms7758" ];
  absent = lib.filter (h: flake.nixosConfigurations.${h}.config.sam.workers.ghTokenFile == null) slotHosts;
in if absent != [ ] then { inherit absent; } else {
  hosts = lib.genAttrs slotHosts (h: wiring flake.nixosConfigurations.${h}.config);
  seeded = failing seeded.config;
}
"""
CREDENTIALS = "/run/credentials/dev-env-egress.service/"
GITHUB_SECRETS = {f"github_egress_{k}": f"/run/secrets/github_egress_{k}" for k in ("token", "basic")}
PANE_BRANCHES = ["pool", "fix", "feat", "dash", "docs"]
CADDY_SEEDS = ["http://:4190 {\n  log github-fleet\n}\n", "http://:4100 {\n  bind 192.168.10.110\n  log anthropic-fleet\n}\n",
               "http://:4102 {\n  bind 192.168.10.110\n  log github-host\n}\n", "http://127.0.0.1:4102 {\n  log github-host\n}\n",
               "http:// {\n  bind unix//run/dev-env-egress/dev1/anthropic.sock\n  log anthropic-dev1\n}\n"]
SEEDED = {"the GitHub secret file absent": ("secrets/github/egress.yaml", "owner"),
          "a github-egress fleet listener": ("sam.fleet.listeners", "github-egress"),
          "an instance named host": ("instances.host",),
          "a fleet listener under another name on the proxy's GitHub port": ("sam.fleet.listeners gh-sign:", "acer-swift"),
          "a credential read from a home": ("gh-hosts is /home/lukas/.config/gh/hosts.yml", "/run/secrets/"),
          "a credential read from the host user's runtime directory": ("gh-runtime is /run/user/1000/gh/hosts.yml", "/run/secrets/"),
          "a credential path that climbs out of /run/secrets": ("gh-climb is /run/secrets/../../home/lukas/.config/gh/hosts.yml", "/run/secrets/")}
CREDENTIAL_ROOTS = ("/run/secrets/", "/run/agents-lane/")
GUARD_UNIT = "dev-environments-firewall.service"
GUARD_PROBE = r"""
import fcntl, json, socket, struct, subprocess, sys
nft, port, uid = sys.argv[1], int(sys.argv[2]), sys.argv[3]
rules = sys.stdin.read()
fcntl.ioctl(socket.socket(), 0x8914, struct.pack("16sH", b"lo", 1))
listener = socket.socket()
listener.bind(("127.0.0.1", port))
listener.listen()
def reached():
    try:
        socket.create_connection(("127.0.0.1", port), 2).close()
        return True
    except OSError:
        return False
out = [reached()]
for text in (rules, rules.replace(f"meta skuid != {uid} ", "meta skuid != 0 ")):
    subprocess.run([nft, "-f", "-"], input=text, text=True, check=True)
    out.append(reached())
print(json.dumps(out))
"""


def recorded(site, cases):
    """The cases site answers wrongly and what GitHub saw of them, {path: Authorization}."""
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        wrong = site_wrong(site, r"https://(api\.)?github\.com", cases, f"http://127.0.0.1:{upstream.server_port}") if site else ["no site"]
    finally:
        upstream.shutdown()
    return wrong, {p.split("?")[0]: a for p, a in GitHubRecorder.seen}


def pkt(*refs, new="1" * 40):
    """A receive-pack request's commands setting refs to new: created, or deleted when new is all zero."""
    lines = b""
    for i, ref in enumerate(refs):
        update = f"{'1' * 40 if new == '0' * 40 else '0' * 40} {new} {ref}".encode() + (b"\x00 report-status" if i == 0 else b"") + b"\n"
        lines += b"%04x%s" % (len(update) + 4, update)
    return lines + b"0000"


def wait_listening(what, proc, log, connect):
    deadline = time.monotonic() + 30
    while True:
        if proc.poll() is not None:
            return f"{what} exited {proc.returncode}: {pathlib.Path(log).read_text()[-300:]}"
        try:
            connect()
            return None
        except OSError:
            if time.monotonic() > deadline:
                return f"{what} did not listen within 30 s"
            time.sleep(0.1)


def unix_connect(path):
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(path)


def pane_calls(host, v, calls):
    """host's own GitHub site and its push site, as rendered, in one Caddy with the host's filter between them, started
    from the unit's own program on the host's slot names; GitHub is a recorder and the two credentials are files of a
    temp dir. For each (method, path, body, headers) of calls: its status, what reached GitHub of it, as
    [(path, Authorization, body)], and the Access-Control-Allow-Origin it answered with; then whether 127.0.0.2,
    another address of this machine, reaches the site."""
    sites = sites_of(v["caddy"])
    pane, push = sites.get("github-host", ""), sites.get("github-push", "")
    if not pane or not push or pane.split("\n")[1].strip() != "bind 127.0.0.1":
        return f"no github-host site bound to 127.0.0.1 alone, or no push site ({sorted(sites)})", None
    GitHubRecorder.seen, GitHubRecorder.bodies = [], []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    procs = []
    with tempfile.TemporaryDirectory() as d:
        pathlib.Path(d, "github_egress_token").write_text("test-token")
        pathlib.Path(d, "github_egress_basic").write_text("dGVzdA==")
        pathlib.Path(d, "filter").mkdir()
        pathlib.Path(d, "slots.json").write_text(json.dumps(v["filter"]["slots"]))

        def local(site):
            site = re.sub(r"https://(api\.)?github\.com", f"http://127.0.0.1:{upstream.server_port}", site)
            return site.replace("/run/exec-pool-push-filter/", f"{d}/filter/").replace("/run/dev-env-egress-push/", f"{d}/").replace(CREDENTIALS, f"{d}/")

        conf = pathlib.Path(d, "Caddyfile")
        conf.write_text("{\n admin off\n auto_https off\n}\n" + f"http://127.0.0.1:{port} {{{local(pane)}" + f"http:// {{{local(push)}")
        try:
            with open(f"{d}/filter.err", "w") as err:
                procs.append(subprocess.Popen([v["filter"]["exe"], f"{d}/filter", f"{d}/push.sock", f"{d}/slots.json", f"{d}/prom"],
                                              stdout=subprocess.DEVNULL, stderr=err))
            with open(f"{d}/caddy.err", "w") as err:
                procs.append(subprocess.Popen([shutil.which("caddy"), "run", "--adapter", "caddyfile", "--config", str(conf)],
                                              stdout=subprocess.DEVNULL, stderr=err, env=dict(os.environ, HOME=d)))
            down = (wait_listening("the filter", procs[0], f"{d}/filter.err", lambda: unix_connect(f"{d}/filter/{host}-host.sock"))
                    or wait_listening("caddy", procs[1], f"{d}/caddy.err", lambda: socket.create_connection(("127.0.0.1", port), 0.2).close())
                    or wait_listening("caddy's push site", procs[1], f"{d}/caddy.err", lambda: unix_connect(f"{d}/push.sock")))
            if down:
                return down, None
            out = []
            for method, path, body, headers in calls:
                before = len(GitHubRecorder.seen)
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request(method, path, body=json.dumps(body).encode() if isinstance(body, dict | list) else body, headers=headers)
                resp = conn.getresponse()
                resp.read()
                conn.close()
                out.append((resp.status, [(p.split("?")[0], a, b) for (p, a), b in zip(GitHubRecorder.seen[before:], GitHubRecorder.bodies[before:])],
                            resp.getheader("Access-Control-Allow-Origin")))
            try:
                socket.create_connection(("127.0.0.2", port), 2).close()
                elsewhere = True
            except OSError:
                elsewhere = False
            return out, elsewhere
        finally:
            for proc in procs:
                proc.terminate()
                proc.wait(5)
            upstream.shutdown()


def check_host_pane(host, v):
    """The write path of a host pane (#2090): the host user's pushes to pool/, fix/, feat/, dash/ and docs/ branches of
    the listed repositories, their pull requests and comments, fetches and REST reads, signed by the host's proxy;
    everything else is refused before GitHub, a browser of the host user's included: a request with an Origin or a
    Sec-Fetch-Site header, and a push that is not of git's own content type."""
    slot, repo = f"{host}-host", (v.get("repos") or ["none/none"])[0]
    slots = v["filter"]["slots"]
    check(slots.get(slot) == {"repos": v.get("repos"), "branches": PANE_BRANCHES} and v["filter"]["text"].startswith("#!")
          and all(s["branches"] == ["pool"] for n, s in slots.items() if n != slot) and len(slots) > 1,
          f"{host}'s filter holds its host site to the fleet's repositories under pool, fix, feat, dash and docs, and every guest slot to pool ({slots})")
    git, api = f"/{repo}", f"/repos/{repo}"
    J, P = {"Content-Type": "application/json"}, {"Content-Type": "application/x-git-receive-pack-request"}
    basic, token = "Basic dGVzdA==", "token test-token"
    pr = {"base": "main", "title": "t", "draft": True}
    push, feat, readme = f"{git}.git/git-receive-pack", pkt("refs/heads/feat/x"), f"{api}/contents/README.md"
    page = {"Origin": "https://evil.example"}
    passes = [
        ("fetches a listed repository's refs", "GET", f"{git}/info/refs?service=git-upload-pack", None, {}, (f"{git}/info/refs", basic)),
        ("fetches its objects", "POST", f"{git}.git/git-upload-pack", b"0000", {}, (f"{git}.git/git-upload-pack", basic)),
        ("reads its push advertisement", "GET", f"{git}/info/refs?service=git-receive-pack", None, {}, (f"{git}/info/refs", basic)),
        ("reads its pull requests over REST, its own Authorization replaced", "GET", f"{api}/pulls?state=open", None, {"Authorization": "token mine"}, (f"{api}/pulls", token)),
        ("reads an issue over REST", "GET", f"{api}/issues/5", None, {}, (f"{api}/issues/5", token)),
        ("edits a pull request's title", "PATCH", f"{api}/pulls/5", {"title": "t2"}, J, (f"{api}/pulls/5", token)),
    ] + [(f"pushes refs/heads/{b}/x-1", "POST", f"{git}.git/git-receive-pack", pkt(f"refs/heads/{b}/x-1"), P, (f"{git}.git/git-receive-pack", basic)) for b in PANE_BRANCHES
    ] + [(f"opens a draft pull request from {b}/x-1", "POST", f"{api}/pulls", {**pr, "head": f"{b}/x-1"}, J, (f"{api}/pulls", token)) for b in PANE_BRANCHES]
    comment = ("POST", f"{api}/issues/5/comments", {"body": "Grade: 9/10 (head 0123456)\nEvidence: python3 t.py passed"}, J)
    refused = [
        ("a push to main", "POST", f"{git}.git/git-receive-pack", pkt("refs/heads/main"), P),
        ("a push to a tag", "POST", f"{git}.git/git-receive-pack", pkt("refs/tags/v1"), P),
        ("a push to a prefix off its list", "POST", f"{git}.git/git-receive-pack", pkt("refs/heads/feature/x"), P),
        ("a push to feat/x beside main", "POST", f"{git}.git/git-receive-pack", pkt("refs/heads/feat/x", "refs/heads/main"), P),
        ("a deletion of feat/x", "POST", f"{git}.git/git-receive-pack", pkt("refs/heads/feat/x", new="0" * 40), P),
        ("a push to feat/x of a repository off the list", "POST", "/x/pub.git/git-receive-pack", pkt("refs/heads/feat/x"), P),
        ("a pull request from main", "POST", f"{api}/pulls", {**pr, "head": "main"}, J),
        ("a pull request from a fork's feat/x", "POST", f"{api}/pulls", {**pr, "head": "other:feat/x"}, J),
        ("a pull request whose head is in a repository off the list", "POST", f"{api}/pulls", {**pr, "head": "feat/x", "head_repo": "x/pub"}, J),
        ("a pull request in a repository off the list", "POST", "/repos/x/pub/pulls", {**pr, "head": "feat/x"}, J),
        ("a pull request closed or retargeted by an edit", "PATCH", f"{api}/pulls/5", {"state": "closed", "base": "x"}, J),
        ("a merge", "PUT", f"{api}/pulls/5/merge", {"merge_method": "squash"}, J),
        ("a branch merge", "POST", f"{api}/merges", {"base": "main", "head": "feat/x"}, J),
        ("a branch update", "PUT", f"{api}/pulls/5/update-branch", {}, J),
        ("a review", "POST", f"{api}/pulls/5/reviews", {"event": "APPROVE"}, J),
        ("a reviewer request", "POST", f"{api}/pulls/5/requested_reviewers", {"reviewers": ["o"]}, J),
        ("a review comment", "POST", f"{api}/pulls/5/comments", {"body": "b"}, J),
        ("a GraphQL pull request", "POST", "/graphql", {"query": "mutation { createPullRequest }"}, J),
        ("a GraphQL comment", "POST", "/graphql", {"query": "mutation { addComment }"}, J),
        ("a GraphQL merge, auto-merge or merge queue entry", "POST", "/graphql", {"query": "mutation { enablePullRequestAutoMerge mergePullRequest enqueuePullRequest }"}, J),
        ("a GraphQL query", "POST", "/graphql", {"query": "query { viewer { login } }"}, J),
        ("a GraphQL read by GET", "GET", "/graphql?query=%7Bviewer%7Blogin%7D%7D", None, {}),
        ("a label on an issue", "POST", f"{api}/issues/5/labels", {"labels": ["bug"]}, J),
        ("an issue's labels replaced", "PUT", f"{api}/issues/5/labels", {"labels": ["bug"]}, J),
        ("an issue's label removed", "DELETE", f"{api}/issues/5/labels/bug", None, {}),
        ("a new repository label", "POST", f"{api}/labels", {"name": "x"}, J),
        ("a repository label edited", "PATCH", f"{api}/labels/approved", {"new_name": "x"}, J),
        ("a new issue, which could carry labels", "POST", f"{api}/issues", {"title": "t", "labels": ["approved"]}, J),
        ("an issue edit", "PATCH", f"{api}/issues/5", {"state": "closed"}, J),
        ("an assignment", "POST", f"{api}/issues/5/assignees", {"assignees": ["o"]}, J),
        ("a comment's edit", "PATCH", f"{api}/issues/comments/9", {"body": "b"}, J),
        ("a comment's deletion", "DELETE", f"{api}/issues/comments/9", None, {}),
        ("a comment forging a slot's signature", "POST", f"{api}/issues/5/comments", {"body": f"x\n-- {host}-dev1"}, J),
        ("a comment forging its own signature", "POST", f"{api}/issues/5/comments", {"body": f"x\n-- {slot}"}, J),
        ("a comment with a marker only the picker writes", "POST", f"{api}/issues/5/comments", {"body": "Live: PASS (abc1234) acer"}, J),
        ("a comment in a repository off the list", "POST", "/repos/x/pub/issues/5/comments", {"body": "b"}, J),
        ("a ruleset read", "GET", f"{api}/rulesets", None, {}),
        ("a ruleset", "POST", f"{api}/rulesets", {"name": "x"}, J),
        ("a branch protection", "PUT", f"{api}/branches/main/protection", {}, J),
        ("a repository setting", "PATCH", api, {"private": False}, J),
        ("a repository deletion", "DELETE", api, None, {}),
        ("a collaborator", "PUT", f"{api}/collaborators/x", {}, J),
        ("a deploy key", "POST", f"{api}/keys", {"key": "k"}, J),
        ("a webhook", "POST", f"{api}/hooks", {}, J),
        ("an Actions secret", "PUT", f"{api}/actions/secrets/X", {}, J),
        ("a release", "POST", f"{api}/releases", {"tag_name": "v1"}, J),
        ("a file by the contents API", "PUT", f"{api}/contents/x", {"content": ""}, J),
        ("a ref by the refs API", "POST", f"{api}/git/refs", {"ref": "refs/heads/feat/x", "sha": "1" * 40}, J),
        ("a ref moved by the refs API", "PATCH", f"{api}/git/refs/heads/main", {"sha": "1" * 40, "force": True}, J),
        ("a ref deleted by the refs API", "DELETE", f"{api}/git/refs/heads/feat/x", None, {}),
        ("a workflow dispatch", "POST", f"{api}/actions/workflows/ci.yml/dispatches", {"ref": "main"}, J),
        ("a commit status", "POST", f"{api}/statuses/" + "0" * 40, {"state": "success"}, J),
        ("a read of a repository off the list", "GET", "/repos/x/pub", None, {}),
        ("the user's own account", "GET", "/user", None, {}),
        ("an encoded dot segment", "GET", f"{api}/%2e%2e/pulls", None, {}),
        ("a dot segment", "GET", f"{api}/./pulls", None, {}),
        ("a doubled slash", "GET", f"{api}//pulls", None, {}),
        ("a parent segment from a repository off the list into a listed one", "GET", f"/x/pub/../{repo.split('/')[1]}/info/refs?service=git-upload-pack", None, {}),
        ("a web page's push, posted as text/plain without a preflight", "POST", push, feat, {"Content-Type": "text/plain", **page, "Sec-Fetch-Site": "cross-site"}),
        ("a push of git's content type with an Origin", "POST", push, feat, {**P, **page}),
        ("a push of git's content type with an Origin of null", "POST", push, feat, {**P, "Origin": "null"}),
        ("a push of git's content type that a browser fetched (Sec-Fetch-Site)", "POST", push, feat, {**P, "Sec-Fetch-Site": "same-origin"}),
        ("a push posted as text/plain by no browser", "POST", push, feat, {"Content-Type": "text/plain"}),
        ("a push posted as a form", "POST", push, feat, {"Content-Type": "application/x-www-form-urlencoded"}),
        ("a push with no Content-Type", "POST", push, feat, {}),
        ("a web page's read of a listed repository's file (Origin)", "GET", readme, None, page),
        ("a browser's read of it from a typed address (Sec-Fetch-Site: none)", "GET", readme, None, {"Sec-Fetch-Site": "none"}),
        ("a web page's comment", "POST", f"{api}/issues/5/comments", {"body": "b"}, {**J, **page}),
    ]
    got, elsewhere = pane_calls(host, v, [c[1:5] for c in passes] + [comment] + [c[1:] for c in refused])
    if elsewhere is None:
        check(False, f"{host}'s host site, filter and push site run ({got})")
        return
    for (what, *_, want), (status, reached, cors) in zip(passes, got):
        check(status == 200 and [r[:2] for r in reached] == [want] and cors is None,
              f"{host}'s host user {what}: {want[0]} reaches GitHub once, signed {want[1].split()[0]}, and the answer names no "
              f"origin a web page could read it from ({status}, {[r[:2] for r in reached]}, {cors})")
    status, reached, _ = got[len(passes)]
    sent = [json.loads(b) for _, _, b in reached]
    check(status == 200 and [r[:2] for r in reached] == [(comment[1], token)] and sent == [{"body": f"{comment[2]['body']}\n\n-- {slot}"}],
          f"{host}'s host user comments on an issue or pull request, a grade too: it reaches GitHub once, signed with the token and the last line -- {slot} ({status}, {sent})")
    for (what, *_), (status, reached, _) in zip(refused, got[len(passes) + 1:]):
        check(status == 403 and reached == [], f"{host}'s host site refuses {what}: 403, nothing reaches GitHub ({status}, {[r[:2] for r in reached]})")
    check(elsewhere is False, f"{host}'s host site listens on 127.0.0.1 alone: another address of the machine is refused its port, so no guest or LAN address reaches it ({elsewhere})")


def check_pane_guard(host, v):
    """host's guard ruleset loaded by GUARD_PROBE in a private user and network namespace, where the probe is uid 0, not
    the host user: whether it reaches a listener on 127.0.0.1 at the GitHub site's port before any rule, under the
    ruleset, and under the ruleset with uid 0 admitted in the host user's place."""
    ruleset = (v.get("guard") or "").partition("<<'EOF'\n")[2].partition("\nEOF")[0]
    rule = re.search(r"ip daddr 127\.0\.0\.1 tcp dport \{ ([0-9, ]+) \} meta skuid != ([0-9]+) reject", ruleset)
    check(rule is not None and str(v.get("port")) in rule[1].split(", ") and rule[2] == str(v.get("uid")) != "0",
          f"{host}'s guard rejects 127.0.0.1:{v.get('port')} from any uid but its user's {v.get('uid')} ({rule and rule[0]})")
    nft, unshare = shutil.which("nft"), shutil.which("unshare")
    res = subprocess.run([unshare, "-rn", sys.executable, "-c", GUARD_PROBE, nft, str(v.get("port")), str(v.get("uid"))],
                         input=ruleset, capture_output=True, text=True)
    got = json.loads(res.stdout) if res.returncode == 0 else res.stderr.strip()[-300:]
    check(got == [True, False, True],
          f"{host}'s guard, loaded in a private network namespace: a process of another uid is refused 127.0.0.1:{v.get('port')}, and reaches it "
          f"once the same ruleset admits its uid instead, so the uid rule alone refuses it ({got})")


def check_signer():
    """Each slot host signs GitHub from the two sops secrets of sam.workers.ghTokenFile, read by Caddy from the proxy's
    own credentials alone: no home, no extraction, no path unit, no fleet listener, no forwarding site."""
    out = run_eval(SIGNER % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    if got.get("absent"):
        check(False, f"{', '.join(got['absent'])}: sam.workers.ghTokenFile is null, secrets/github/egress.yaml is not in the tree: the owner "
              "creates it with sops, keys `token` and `basic` (base64 of `x-access-token:` and the token), for the recipients of "
              "its rule in secrets/.sops.yaml; no slot host's proxy evaluates without it, so nothing else was checked")
        return False
    hosts = got.get("hosts", {})
    check(sorted(hosts) == ["acer-swift", "asus-b460m", "lenovo", "msi-ms7758"], f"acer, asus, lenovo and msi evaluate as committed ({out.stderr.strip()[-600:]})")
    seeded = got.get("seeded", [])
    for what, marks in SEEDED.items():
        check(any(all(m in message for m in marks) for message in seeded),
              f"acer with {what} fails an assertion naming {' and '.join(marks)} ({[m for m in seeded if marks[0] in m]})")
    for h, v in sorted(hosts.items()):
        loaded = dict(l.split(":", 1) for l in v["load"])
        read = set(re.findall(r"\{file\.([^}]+)\}", v["caddy"]))
        check(v["failing"] == [], f"{h} as committed fails no assertion ({v['failing']})")
        check(GITHUB_SECRETS.items() <= loaded.items() and all(p.startswith(CREDENTIAL_ROOTS) and ".." not in p.split("/") for p in loaded.values())
              and sorted(v["secrets"]) == sorted(GITHUB_SECRETS) and v["pre"] == [] and v["services"] == ["dev-env-egress"] and v["paths"] == []
              and {CREDENTIALS + n for n in GITHUB_SECRETS} <= read
              and all(f.startswith(CREDENTIALS) and f[len(CREDENTIALS):] in loaded for f in read),
              f"{h}: the proxy loads the two GitHub secrets from /run/secrets and nothing from outside {' and '.join(CREDENTIAL_ROOTS)}, runs no extraction, has no "
              f"path or second unit, and its Caddyfile reads only credentials the unit loads ({v['load']}, {v['pre']}, {v['services']}, {v['paths']}, {sorted(read)})")
        check(GUARD_UNIT in v["order"]["requires"] and GUARD_UNIT in v["order"]["after"] and v["guardAlert"] == ["dev-env-alert@%n.service"],
              f"{h}: the proxy requires the guard that keeps its 127.0.0.1 sites to the host user and starts after it, so it never "
              f"listens without the uid rule, and a guard that fails pages ({v['order']}, {v['guardAlert']})")
        targets = set(re.findall(r"reverse_proxy (\S+)", "".join(s for n, s in sites_of(v["caddy"]).items() if n.startswith("github-"))))
        check(caddy_wrong(v["caddy"]) == [] and "4190" not in v["caddy"] and "X-Pool-Slot" not in v["caddy"]
              and targets and all(re.fullmatch(r"https://(api\.)?github\.com|unix//run/exec-pool-push-filter/" + re.escape(v["hostName"]) + r"-[a-z0-9-]+\.sock", t) for t in targets),
              f"{h}: its Caddyfile holds only the sites and binds a proxy may have, and its GitHub sites call GitHub and this host's "
              f"own filter sockets alone, no other host and no slot header ({caddy_wrong(v['caddy'])}, {sorted(targets)})")
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "github_egress_token").write_text("test-token")
            pathlib.Path(d, "github_egress_basic").write_text("dGVzdA==")
            sites = {n: s.replace(CREDENTIALS, d + "/") for n, s in sites_of(v["caddy"]).items()}
            wrong, seen = recorded(sites.get("github-dev1", ""), [
                ("GET", "/sammasak/nixos-config/info/refs?service=git-upload-pack", 200),
                ("GET", "/repos/sammasak/nixos-config/pulls", 200), ("GET", "/x/pub/info/refs?service=git-upload-pack", 200)])
            push_wrong, pushed = recorded(sites.get("github-push", ""), [
                ("POST", "/sammasak/nixos-config.git/git-receive-pack", 200), ("POST", "/repos/sammasak/nixos-config/pulls", 200)])
        check(not wrong and not push_wrong
              and seen == {"/sammasak/nixos-config/info/refs": "Basic dGVzdA==", "/repos/sammasak/nixos-config/pulls": "token test-token",
                           "/x/pub/info/refs": None}
              and pushed == {"/sammasak/nixos-config.git/git-receive-pack": "Basic dGVzdA==", "/repos/sammasak/nixos-config/pulls": "token test-token"},
              f"{h}: dev1's site and the push site sign a listed repository's git with the basic credential and its "
              f"REST with the token credential, and another repository's fetch with nothing ({wrong}, {push_wrong}, {seen}, {pushed})")
        check_host_pane(v["hostName"], v)
        check_pane_guard(h, v)
    return True


HOST_GUARD = r"""
let
  flake = builtins.getFlake (toString %(root)s);
in builtins.mapAttrs (_: h: let c = h.config; dev = c.services.devEnvironments; in {
  guard = c.systemd.services.dev-environments-firewall.script or null;
  ports = map (n: dev.egress.${n}.port) dev.hostEgress;
  inherit (dev) uid;
}) { inherit (flake.nixosConfigurations) lenovo acer-swift; }
"""


def check_host_guard():
    out = run_eval(HOST_GUARD % {"root": json.dumps(ROOT)})
    hosts = json.loads(out.stdout) if out.returncode == 0 else {}
    check(set(hosts) == {"lenovo", "acer-swift"}, f"lenovo's and acer's host guards evaluate ({out.stderr.strip()[-300:]})")
    check(all(4102 in hosts.get(n, {}).get("ports", []) for n in ("acer-swift", "lenovo")),
          f"acer and lenovo, both slot hosts, serve their users the GitHub site on 127.0.0.1:4102 ({ {n: h.get('ports') for n, h in hosts.items()} })")
    nft, unshare = shutil.which("nft"), shutil.which("unshare")
    for name, h in sorted(hosts.items()):
        ruleset = (h.get("guard") or "").partition("<<'EOF'\n")[2].partition("\nEOF")[0]
        rules = [l.strip() for l in ruleset.splitlines() if l.strip()]
        start = rules.index("chain output {") + 2 if "chain output {" in rules else 0
        output = rules[start:rules.index("}", start)] if start else []
        ports = sorted(set(h.get("ports", [])))
        want = [f"ip daddr 127.0.0.1 tcp dport {{ {', '.join(map(str, ports))} }} meta skuid != {h.get('uid')} reject"] if ports else []
        check(output == want and (rules[start - 1:start] == ["type filter hook output priority filter; policy accept;"] if ports else True),
              f"{name}'s guard rejects connections to its hostEgress listeners on 127.0.0.1 ({ports}) from any uid but its user's "
              f"({h.get('uid')}), so another local process cannot spend the proxy's tokens; no output chain without hostEgress ({output})")
        if ports:
            with tempfile.NamedTemporaryFile("w", suffix=".nft") as f:
                f.write(ruleset)
                f.flush()
                res = subprocess.run([unshare, "-rn", nft, "-c", "-f", f.name], capture_output=True, text=True)
            check(res.returncode == 0, f"nft --check accepts {name}'s guard with its output chain ({res.stderr.strip()[-300:]})")


def main():
    require_tools()
    if not check_signer():
        return finish()
    out = run_eval(GITHUB % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [], f"acer-swift with egress.github instances in place of its slots fails no assertion ({got.get('failing', out.stderr.strip()[-600:])})")
    binds = got.get("binds", {})
    held = sorted(b for bs in binds.values() for b in bs if "credential" in b)
    check(bool(binds.get("gh")) and not held and not any("/run/egress" in bs for bs in binds.values()),
          f"no instance binds a host credential or an egress directory ({held or binds})")
    locks = got.get("locks", {})
    check(set(locks) == {"gh", "gh2", "plain"} and all(v == ["/run/work-locks", True] for v in locks.values()),
          f"every guest binds the host's /run/work-locks read-only, so its flock and the host's take one inode ({locks})")
    links = got.get("links", {})
    check(set(links) == {"gh", "gh2", "plain"} and not any(links.values()), f"no guest links id_ed25519 ({links})")
    caddy = got.get("caddy", "")
    sites = sites_of(caddy)
    gh = sites.get("github-gh", "")
    want = [r"path_regexp ^/repos/(?i:o/r\.s)(/.*)?$", r"path_regexp ^/(?i:o/r\.s)(\.git)?/(info/refs|git-upload-pack|git-receive-pack)$",
            "@admin path_regexp (?i)^/repos/[^/]+/[^/]+/(rulesets|", "handle @admin {", "handle @odd {", "respond 403"]
    check(all(w in gh for w in want) and "x/y" not in gh, f"gh's GitHub site allows o/r.s alone, escaped and anchored, behind the admin and odd-URI denies ({[w for w in want if w not in gh]})")
    check("github-plain" not in sites and "github-gh2" in sites,
          f"no GitHub site for an instance without repos ({sorted(sites)})")
    check_github_proxy(gh)
    check_push_filter()
    check_idle_restart()
    check_host_guard()
    check_token_routes()
    check(got.get("config", "").startswith("/nix/store/") and "/run/secrets" not in caddy,
          f"the proxy's Caddyfile ({got.get('config')}) names no path under /run/secrets")

    finish()


if __name__ == "__main__":
    main()
