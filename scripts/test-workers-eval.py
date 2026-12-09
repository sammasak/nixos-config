"""The developer-environment core (modules/workers/core.nix) rejects a wrong configuration at evaluation: each case is
one small NixOS evaluation of only that module on a stub host. A valid host passes, and the agent's command line
survives quotes, backslashes and newlines through the guest's login shell (fish and bash).
Run it as `devenv tasks run nixos:workers-eval-test`: that puts nix, fish, bash, caddy, git, find, nft and unshare on PATH."""
import atexit
import fcntl
import hashlib
import json
import os
import pathlib
import http.client
import http.server
import re
import socket
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from gate_probe import check, finish

ROOT = os.getcwd()

NEEDED_TOOLS = ("nix", "nix-store", "git", "find", "bash", "fish", "caddy", "nft", "unshare")


def require_tools():
    missing = [t for t in NEEDED_TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(f"test-workers-eval: not on PATH: {', '.join(missing)}; run `devenv tasks run nixos:workers-eval-test`")

BASE = r"""
{ lib, pkgs, ... }: {
  boot.isContainer = true;
  system.stateVersion = "25.11";
  networking.hostName = "box";
  services.openssh.enable = true;
  programs.ssh.knownHosts.box = { hostNames = [ "box" ]; publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ17UFIIh7VzaEykstxZC3QaPDrya+YSS0wMtTAggp4q"; };
  users.users.alice = { isNormalUser = true; uid = 1000; linger = true; };
  services.devEnvironments = {
    user = "alice";
    guestModules = [ { system.stateVersion = "25.11"; } ];
    pool.memory = "8G";
    sessionSurface = { name = "surface"; script = w: pkgs.writeShellScriptBin "surface-${w.name}" "true"; };
    instances.ok = { model = "sonnet"; prompt = "Fix it's \"quoted\"\nand go."; };
  };
}
"""

EXPR = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  sys = flake.inputs.nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [ "${flake}/modules/workers/core.nix" (%(base)s) ({ lib, ... }: %(case)s) ];
  };
in %(what)s
"""
FAILING = "map (a: a.message) (builtins.filter (a: !a.assertion) sys.config.assertions)"
# the same, of the module under test only: every message ASSERTED expects is its own, and the host's other
# assertions are what make a case cost seconds
OWN = ('map (a: a.message) (builtins.filter (a: !a.assertion) (builtins.concatMap (d: d.value) (builtins.filter '
       '(d: builtins.match ".*/modules/workers/core(/[a-z0-9/-]+)?[.]nix" d.file != null) sys.options.assertions.definitionsWithLocations)))')

# (name, module, expected message substring); each must fail an assertion
ASSERTED = [
    ("model without an agent", '{ services.devEnvironments.instances.ok = { agent = "none"; prompt = lib.mkForce null; }; }', 'ok.model is set but agent is "none"'),
    ("prompt without an agent", '{ services.devEnvironments.instances.ok = { agent = "none"; model = lib.mkForce null; }; }', 'ok.prompt is set but agent is "none"'),
    ("prompt without a surface", "{ services.devEnvironments.sessionSurface = lib.mkForce null; }", "prompt needs a sessionSurface"),
    ("docked with an agent", "{ services.devEnvironments.instances.ok.sessionDock = true; }", "ok.sessionDock is set but agent is not"),
    ("docked with nothing to attach to", '{ services.devEnvironments.instances.ok = { sessionDock = true; agent = "none"; prompt = lib.mkForce null; }; }', "ok.sessionDock is set but services.devEnvironments.dock is null"),
    ("reserves above pool", "{ services.devEnvironments.instances = { a = { }; b = { }; c = { }; d = { }; }; }", "adds up to 10240M, more than pool.memory 8192M"),
    ("hash collision", "{ services.devEnvironments.instances = { eal = { }; ea1 = { }; }; }", "two names hash to one address"),
    ("host's own name", "{ networking.hostName = lib.mkForce \"ok\"; programs.ssh.knownHosts.box.hostNames = [ \"ok\" ]; }", "the name is this host's own"),
    ("networking.hosts clash", '{ networking.hosts."192.168.1.5" = [ "ok.box" ]; }', "networking.hosts already maps the name"),
    ("container declared twice", "{ containers.ok.extraFlags = [ ]; }", "containers.ok is also declared elsewhere"),
    ("subnet on an interface", '{ networking.interfaces.eth0.ipv4.addresses = [ { address = "10.233.7.1"; prefixLength = 24; } ]; }', "10.233.0.0/16 holds an address of this host (10.233.7.1)"),
    ("retired and declared", '{ services.devEnvironments.retired = [ "ok" ]; }', "retired: ok is also declared in instances"),
    ("blocked networks on a flushing nftables", '{ networking.nftables = { enable = true; flushRuleset = true; }; services.devEnvironments.blockedNetworks = [ "192.168.1.0/24" ]; }', "blockedNetworks cannot be used with networking.nftables.flushRuleset"),
    ("agent started by an interpreter", '{ services.devEnvironments.agents.aider.command = [ "/usr/bin/python3" "-m" "aider" ]; }', "agents.aider.command: its first element names the process a reset waits for"),
    ("unknown user", '{ services.devEnvironments = { user = lib.mkForce "bob"; uid = 1000; }; }', "bob is not a normal user"),
    ("uid differs", "{ services.devEnvironments.uid = 1001; }", "uid 1001 is not users.users.alice.uid"),
    ("no linger", "{ users.users.alice.linger = lib.mkForce false; }", "needs users.users.alice.linger = true"),
    ("jump to an unknown host", '{ services.devEnvironments.jumpHosts.far = "nowhere"; }', "nowhere must be pinned"),
    ("jump prefix", '{ services.devEnvironments.jumpHosts.Far = "box"; }', "jumpHosts.Far: the prefix is"),
    ("guest without sshd", "{ services.devEnvironments.guestModules = [ { services.openssh.enable = lib.mkForce false; } ]; }", "a guest module disabled sshd"),
    ("unknown credential", '{ services.devEnvironments.instances.ok.credentials = [ "nope" ]; }', "credentials names one that"),
    ("rootInGuest on the default allowed-users", "{ services.devEnvironments.instances.ok.rootInGuest = true; }", "rootInGuest adds its guest user to nix.settings.allowed-users"),
    ("rootInGuest without a gid", '{ services.devEnvironments.instances.ok.rootInGuest = true; nix.settings.allowed-users = [ "alice" ]; users.groups.users.gid = lib.mkForce null; }',
     "rootInGuest maps alice's group users, which declares no gid"),
    ("credential name", '{ services.devEnvironments.credentials."a b" = "/etc/x"; }', 'credentials.a b: a file name'),
]

# (name, module, expected stderr substring); each must fail the evaluation on its type
TYPED = [
    ("name pattern", "{ services.devEnvironments.instances.Bad = { }; }", "pattern [a-z][a-z0-9-]{0,10}"),
    ("name length", "{ services.devEnvironments.instances.abcdefghijkl = { }; }", "pattern [a-z][a-z0-9-]{0,10}"),
    ("unknown agent", '{ services.devEnvironments.instances.ok.agent = "gpt"; }', "is not of type `one of \"none\", \"claude\", \"codex\""),
    ("size syntax", '{ services.devEnvironments.instances.ok.memory.reserved = "6GB"; }', "instances.ok.memory.reserved' is not of type"),
    ("model charset", '{ services.devEnvironments.instances.ok.model = "a b"; }', "instances.ok.model' is not of type"),
    ("empty prompt", '{ services.devEnvironments.instances.ok.prompt = ""; }', "instances.ok.prompt' is not of type"),
    ("zero cores", "{ services.devEnvironments.instances.ok.cpu.reserved = 0; }", "cpu.reserved' is not of type"),
    ("cidr syntax", '{ services.devEnvironments.blockedNetworks = [ "10.0.0.0" ]; }', "blockedNetworks"),
    ("state dir outside /var/lib", '{ services.devEnvironments.stateDir = "/home"; }', "stateDir' is not of type"),
    ("retired name", '{ services.devEnvironments.retired = [ "Bad" ]; }', "retired.\"[definition 1-entry 1]\"' is not of type"),
]

# the fleet adapter (modules/workers/default.nix) on msi with an instance of the test's own (the host may declare none): lazy, so still cheap
FLEET = r"""
let c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.%(host)s.extendModules { modules = [ ({ lib, ... }: %(case)s) ]; }).config;
in map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions)
"""
FLEET_INSTANCE = "{ services.devEnvironments.instances.t = { }; }"
# an instance that sets nothing, on a host without nativeOtel: the default must be off there
NO_OTEL = r"""
let c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.msi-ms7758.extendModules { modules = [ ({ lib, ... }: { sam.profile.nativeOtel = lib.mkForce false; services.devEnvironments.instances.t = { }; }) ]; }).config;
in { failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions); guest = c.containers.t.config.sam.claude.telemetry.enable; sockets = builtins.attrNames c.containers.t.config.systemd.sockets; }
"""
ASUS_ON = "asus-b460m, its pool on"
GAMING_ASSERTIONS = "imports = [ ({ config, ... }: { assertions = config.specialisation.gaming.configuration.assertions or [ ]; }) ];"
FLEET_CASES = [
    ("claude without the token secret", "{ sam.hostSecrets.enable = lib.mkForce false; services.devEnvironments.instances.t = { }; }", "claude instance's calls are signed with the host's sops secret"),
    # acer signs its own GitHub calls; msi, asus and lenovo forward them to acer's sidecar (FORWARD)
    ("github without a gh login", '{ sam.workers.ghHostsFile = lib.mkForce null; services.devEnvironments.instances.t.egress.github.repos = [ "o/r" ]; }',
     "signed with the token in sam.workers.ghHostsFile", "acer-swift"),
    ("github keeping the gh login", '{ sam.workers.ghHostsFile = "/home/lukas/hosts.yml"; services.devEnvironments.instances.t = { egress.github.repos = [ "o/r" ]; credentials = [ "gh-hosts.yml" ]; }; }',
     "gets no gh-hosts.yml"),
    ("an instance naming the private ssh key", '{ services.devEnvironments.instances.t.credentials = [ "id_ed25519" ]; }', "credentials names one that"),
    ("the private ssh key as a credential, spelled oddly",
     '{ imports = [ ({ config, ... }: { services.devEnvironments.credentials.key = builtins.replaceStrings [ "/.ssh/" ] [ "/./.ssh//" ] config.services.devEnvironments.paths.clientKey; }) ]; services.devEnvironments.instances.t = { }; }',
     "credentials.key ("),
    ("the home holding the private ssh key as a credential",
     '{ imports = [ ({ config, ... }: { services.devEnvironments.credentials.home = config.services.devEnvironments.paths.home; }) ]; services.devEnvironments.instances.t = { }; }',
     "credentials.home ("),
    ("a .. path to the private ssh key as a credential",
     '{ imports = [ ({ config, ... }: { services.devEnvironments.credentials.up = config.services.devEnvironments.paths.home + "/x/../.ssh/id_ed25519"; }) ]; services.devEnvironments.instances.t = { }; }',
     "credentials.up ("),
    ("own refs with GraphQL", '{ services.devEnvironments.instances.t.egress.github = { repos = [ "o/r" ]; graphql = true; ownRefs = "/run/m.json"; }; }',
     "GraphQL's createPullRequest it cannot hold to the task", "acer-swift"),
    ("telemetry without nativeOtel", "{ sam.profile.nativeOtel = lib.mkForce false; services.devEnvironments.instances.t.telemetry = true; }", "runs only with sam.profile.nativeOtel"),
    ("telemetry from a guest module", "{ services.devEnvironments.instances.t.telemetry = false; services.devEnvironments.guestModules = [ { sam.claude.telemetry.enable = true; } ]; }",
     "a guest module turned on sam.claude.telemetry"),
    ("lock lanes bound writable", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".isReadOnly = lib.mkForce false; }', "/run/work-locks must be bound read-only"),
    ("lock lanes from another directory", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".hostPath = lib.mkForce "/tmp"; }', "/run/work-locks must be bound read-only"),
    ("lock lanes at another mount point", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".mountPoint = lib.mkForce "/mnt"; }', "/run/work-locks must be bound read-only"),
    ("lock lane file not made", '{ services.devEnvironments.instances.t = { }; systemd.tmpfiles.settings.work-locks."/run/work-locks/light-work.lock" = lib.mkForce { }; }', "/run/work-locks must be bound read-only"),
    ("lock lanes not shared", '{ services.devEnvironments.instances.t = { }; services.devEnvironments.sharedLocks = lib.mkForce null; }', "/run/work-locks must be bound read-only"),
    ("shipper without the queue role", '{ homelab.execPool.roles = lib.mkForce [ "runner" ]; homelab.execPool.shipper.enable = true; }',
     "enable it on the host with homelab.execPool.roles containing", "acer-swift"),
    ("shipper without a gh login", "{ homelab.execPool.shipper.enable = true; sam.workers.ghHostsFile = lib.mkForce null; }",
     "the token in sam.workers.ghHostsFile, which this host does not set", "acer-swift"),
    ("shipper host as networking.hostName", '{ homelab.execPool.shipper = { enable = true; hosts = [ "lenovo-21CB001PMX" ]; }; }',
     "each a flake attribute name of [a-z][a-z0-9-]{0,62}", "acer-swift"),
    ("a record stream named as a fleet host", '{ services.devEnvironments.prefix = lib.mkForce "black"; services.devEnvironments.instances.pi = { }; }',
     "the record stream of black-pi would equal a fleet host's name"),
    ("asus offering claude beside pi", '{ homelab.execPool.agents = lib.mkForce [ "claude" "pi" ]; }', "its full pool slots offer only pi", ASUS_ON),
    ("asus with more Pi slots than Paddock's batch", "{ homelab.execPool.slots = lib.mkForce 3; }", "2 Pi slots exceed Paddock's batch of 1", ASUS_ON),
    ("asus's Paddock slot offering pi", '{ homelab.execPool.light.agents = lib.mkForce [ "claude" "pi" ]; }', "one light slot reserved for sammasak/paddock work", ASUS_ON),
    ("asus's Paddock slot not reserved", "{ homelab.execPool.light.reservedFor = lib.mkForce null; }", "one light slot reserved for sammasak/paddock work", ASUS_ON),
    ("asus's slots claiming model-less tasks", "{ homelab.execPool.modelless = lib.mkForce true; }", "its pool slots claim no model-less task", ASUS_ON),
    ("asus's pool off while acer admits it", "{ homelab.execPool.enable = lib.mkForce false; }", "exactly while its pool is on", ASUS_ON),
    ("asus's runner with Paddock off", "{ homelab.paddock.enable = lib.mkForce false; }", "the pool runner is on while Paddock is off", ASUS_ON),
    ("asus's gaming boot keeping its runner", "{ %s specialisation.gaming.configuration.homelab.execPool = { enable = lib.mkOverride 10 true; roles = lib.mkOverride 10 [ \"runner\" ]; }; }" % GAMING_ASSERTIONS,
     "the pool runner is on while Paddock is off", ASUS_ON),
]
def fleet_host(case):
    return case[3] if len(case) > 3 else "msi-ms7758"


USER_SECRETS = [("the relay's secret readable by a user", '{ sops.secrets.native_otlp_auth.owner = "lukas"; }', "native_otlp_auth must be owned by root with mode 0400"),
                ("the relay's rendered auth.conf readable by a user", '{ sops.templates."native-otel-relay-auth.conf".mode = "0444"; }',
                 "and so must the relay's auth.conf template")]
# acer, the host signing its own GitHub calls, with its slots replaced by two instances behind the GitHub proxy and one
# without: the proxy's Caddyfile is in the store every guest reads
GITHUB = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.acer-swift.extendModules { modules = [ ({ lib, ... }: {
    homelab.execPool = { slots = lib.mkForce 0; light.slots = lib.mkForce 0; roles = lib.mkForce [ "queue" ]; shipper.enable = lib.mkForce false; ownRefsOnly = lib.mkForce false; };
    services.devEnvironments.instances = lib.mkForce (lib.mapAttrs (_: i: i // { memory.reserved = "1G"; }) {
      gh.egress.github.repos = [ "o/r.s" ];
      gh2.egress.github.repos = [ "x/y" ];
      plain = { };
    });
  }) ]; }).config;
  config = flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart);
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  binds = builtins.mapAttrs (_: w: builtins.attrNames w.bindMounts) c.containers;
  egress = builtins.mapAttrs (_: w: w.bindMounts."/run/egress".hostPath or null) c.containers;
  locks = builtins.mapAttrs (_: w: [ (w.bindMounts."/run/work-locks".hostPath or null) (w.bindMounts."/run/work-locks".isReadOnly or null) ]) c.containers;
  links = builtins.mapAttrs (_: w: builtins.filter (r: builtins.match ".*id_ed25519.*" r != null) w.config.systemd.tmpfiles.rules) c.containers;
  inherit config;
  caddy = builtins.readFile config;
}
"""

# msi (a nativeOtel host) with an instance that sets nothing (telemetry by default), a codex one, and one that turns it
# off: what each guest gets, and the proxy's site
TELEMETRY = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ ({ lib, ... }: {
    services.devEnvironments.instances = lib.mkForce { tel = { }; cdx.agent = "codex"; plain.telemetry = false; };
  }) ]; }).config;
  egress = c.systemd.services.dev-env-egress.serviceConfig;
  guest = n: let g = c.containers.${n}.config; hm = g.home-manager.users.lukas; s = hm.programs.claude-code.settings; in {
    env = s.env;
    codex_otel = let t = hm.home.file.".codex/config.toml".text; lines = map flake.inputs.nixpkgs.lib.trim (flake.inputs.nixpkgs.lib.splitString "\n" t); in
      flake.inputs.nixpkgs.lib.hasInfix "metrics_exporter = { \"otlp-http\" = { endpoint = \"http://127.0.0.1:4319/v1/metrics\"" t
      && builtins.elem "exporter = \"none\"" lines && builtins.elem "trace_exporter = \"none\"" lines && !flake.inputs.nixpkgs.lib.hasInfix "log_user_prompt" t;
    # context discarded: the probe would otherwise build the wrapper
    codex_wrappers = map (p: builtins.unsafeDiscardStringContext p.text) (builtins.filter (p: (p.pname or p.name or "") == "codex" && p ? text) hm.home.packages);
    mode = s.permissions.defaultMode or null;
    hooks = builtins.concatMap (e: map (h: h.command) e.hooks) (builtins.concatLists (builtins.attrValues s.hooks));
    binds = map (b: b.hostPath) (builtins.attrValues c.containers.${n}.bindMounts);
    variables = g.environment.variables;
    sockets = builtins.mapAttrs (_: k: k.listenStreams) g.systemd.sockets;
    relay = g.systemd.services ? native-otel-relay;
    secrets = builtins.attrNames (g.sops.secrets or { });
  };
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  secret = { inherit (c.sops.secrets.native_otlp_auth) owner mode; };
  host = let s = c.home-manager.users.lukas.programs.claude-code.settings; in { env = s.env; mode = s.permissions.defaultMode or null; };
  pinned = builtins.pathExists "${flake.inputs.skills}/hooks/emit-work-ref.sh";
  skill_pinned = builtins.pathExists "${flake.inputs.skills}/hooks/emit-skill-use.sh";
  credentials = egress.LoadCredential;
  caddy = builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " egress.ExecStart));
  tel = guest "tel";
  cdx = guest "cdx";
  plain = guest "plain";
}
"""

# What the msi guest of FLEET_INSTANCE gets for nested sandboxes (modules/workers/nested-sandbox.nix), read from the rendered
# files; the assertions ride along so one evaluation serves both checks
FLEET_FACTS = r"""
let
  c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.msi-ms7758.extendModules { modules = [ { services.devEnvironments.instances.t = { prompt = builtins.fromJSON ''%(prompt)s''; }; } ]; }).config;
  g = c.containers.t.config;
  d = builtins.unsafeDiscardStringContext;
  ex = c.systemd.services."worker-herdr-t".serviceConfig.ExecStart;
in {
  assertions = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  managed = d g.environment.etc."claude-code/managed-settings.json".text;
  containers = d (builtins.readFile g.environment.etc."containers/containers.conf".source);
  storage = d (builtins.readFile g.environment.etc."containers/storage.conf".source);
  hostUntouched = !(c.environment.etc ? "claude-code/managed-settings.json") && !c.virtualisation.podman.enable;
  subs = { host = c.nix.settings.substituters; guest = g.nix.settings.substituters; };
  keys = { host = c.nix.settings.trusted-public-keys; guest = g.nix.settings.trusted-public-keys; };
  nixConf = { host = d c.environment.etc."nix/nix.conf".source.text; guest = d g.environment.etc."nix/nix.conf".source.text; };
  free = { min = c.nix.settings.min-free; max = c.nix.settings.max-free; };
  hook = builtins.readFile (builtins.appendContext (builtins.head (builtins.match "(.*) start" (d ex))) (builtins.getContext ex));
  evalCache = builtins.filter (n: builtins.match ".*/eval-cache.*" n != null) (builtins.attrNames c.containers.t.bindMounts);
  nixDrv = g.nix.package.drvPath;
  oomAdj = { daemon = g.systemd.services.nix-daemon.serviceConfig.OOMScoreAdjust or null; sshd = g.systemd.services.sshd.serviceConfig.OOMScoreAdjust or null; };
  gcroots = d c.systemd.services.dev-environments-gcroots.script;
  stateDir = c.services.devEnvironments.stateDir;
  gcTimer = c.systemd.timers.dev-environments-gcroots.timerConfig;
  gcUnit = { inherit (c.systemd.services.dev-environments-gcroots) before requiredBy; };
  alert = d (builtins.readFile c.services.devEnvironments.alert);
  onFailure = { container = c.systemd.services."container@t".onFailure; egress = c.systemd.services.dev-env-egress.onFailure or null; };
  rm = map (x: { deny = x.home-manager.users.lukas.programs.claude-code.settings.permissions.deny; claude = x.home-manager.users.lukas.programs.claude-code.package.version;
    env = x.environment.variables.CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS or null; }) [ g c ];
}
"""

# The two wrappers with stubs that print their argv in place of bwrap and crun (jq stays real): the store paths of both
SCRIPTS = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  stub = pkgs: name: pkgs.writeShellScriptBin name ''printf '%%s\n' "$@"; echo "env:$BASH_ENV"'';
  sys = flake.inputs.nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [
      "${flake}/modules/workers/nested-sandbox.nix"
      { boot.isContainer = true; system.stateVersion = "25.11";
        nixpkgs.overlays = [ (_: prev: { bubblewrap = stub prev "bwrap"; crun = stub prev "crun"; }) ]; }
    ];
  };
  c = sys.config;
  drv = s: builtins.head (builtins.attrNames (builtins.getContext s));
in {
  bwrap = drv c.environment.etc."claude-code/managed-settings.json".text;
  crun = drv (builtins.head c.virtualisation.containers.containersConf.settings.engine.runtimes.crun);
}
"""

# the unit whose change restarts an instance: no nixpkgs bump, resize or prompt edit may change it, a model change must
DECLARATION = r"""
let
  unit = c: c.systemd.units."dev-env-ok.service".text;
  with_ = m: unit (sys.extendModules { modules = [ m ]; }).config;
  base = unit sys.config;
in {
  storeFree = builtins.length (builtins.split "/nix/store" base) == 1;
  live = base == with_ ({ lib, ... }: { services.devEnvironments.instances.ok = { memory.reserved = "1G"; cpu.reserved = 1; prompt = lib.mkForce "other"; }; });
  restarts = base != with_ ({ lib, ... }: { services.devEnvironments.instances.ok.model = lib.mkForce "opus"; });
}
"""

NASTY = ["it's", "a\\b", "two\nlines", '$HOME;"x" (y)']
VALID_ARGV = r"""{
  services.devEnvironments = {
    shell = "%(shell)s";
    agents.nasty.command = %(argv)s;
    instances.n = { agent = "nasty"; model = "m"; };
  };
}"""


EVALUATED = {}


def run_eval(expr):
    """The expression's JSON value: from the one evaluation prefetch() made of it, else (not prefetched, or its entry threw
    there) its own nix process, which is what reports the error."""
    if EVALUATED.get(expr) is not None:
        return subprocess.CompletedProcess(["nix", "eval"], 0, EVALUATED[expr], "")
    return subprocess.run(["nix", "eval", "--impure", "--json", "--expr", expr], capture_output=True, text=True)


# evaluations per prefetch process: the old script ran one nix process at a time (two for the TYPED pool, about 230 MB
# each), so a few per process keeps the peak near that while still loading the flake once per few cases
PREFETCH_CHUNK = 4


def prefetch(exprs):
    """Evaluates the expressions (each complete and independent, as run_eval takes them) PREFETCH_CHUNK to a nix process,
    so the flake is loaded once per chunk; each value comes back as its JSON text. A chunk that fails as a whole caches nothing."""
    for start in range(0, len(exprs), PREFETCH_CHUNK):
        chunk = exprs[start:start + PREFETCH_CHUNK]
        batch = "{\n" + "".join(
            f"  \"{i}\" = let r = builtins.tryEval (builtins.toJSON (\n{e}\n)); in if r.success then builtins.unsafeDiscardStringContext r.value else null;\n"
            for i, e in enumerate(chunk)) + "}"
        out = subprocess.run(["nix", "eval", "--impure", "--json", "--expr", batch], capture_output=True, text=True)
        if out.returncode == 0:
            EVALUATED.update({e: json.loads(out.stdout)[str(i)] for i, e in enumerate(chunk)})
        else:
            # not a check: the cases still run, one process each, so only the speed-up is lost
            last = (out.stderr.strip().splitlines() or [""])[-1]
            print(f"prefetch: chunk {start // PREFETCH_CHUNK} fell back (rc {out.returncode}): {last[-300:]}", file=sys.stderr)


def stub_expr(case, what=FAILING):
    return EXPR % {"root": json.dumps(ROOT), "base": BASE, "case": case, "what": what}


def nix_eval(case, what=FAILING):
    return run_eval(stub_expr(case, what))


def nix_string(s):
    return json.dumps(s).replace("${", "\\${")


GUEST = "let g = sys.config.containers.ok.config; in { inherit (g.nix) nixPath; channel = g.nix.channel.enable; registry = g.nix.settings.flake-registry; }"
# two instances with rootInGuest next to one without: uid blocks, binds, host keys, mounts, the daemon's users
ROOT_IN_GUEST_CASE = '{ services.devEnvironments.instances = { r.rootInGuest = true; s.rootInGuest = true; }; nix.settings.allowed-users = [ "alice" ]; }'
ROOT_IN_GUEST = ('{ allowed = sys.config.nix.settings.allowed-users; trusted = sys.config.nix.settings.trusted-users or [ ]; '
                 'mounts = builtins.mapAttrs (_: f: f.options) (flake.inputs.nixpkgs.lib.filterAttrs (_: f: builtins.elem "nosuid" f.options) sys.config.fileSystems); '
                 'pre = builtins.listToAttrs (map (n: { name = n; value = sys.config.systemd.services."container@${n}".serviceConfig.ExecStartPre; }) [ "r" "s" "ok" ]); '
                 'act = sys.config.systemd.services.dev-environments-prepare.script; ssh = sys.config.programs.ssh.extraConfig; } // ('
                 'let f = n: let c = sys.config.containers.${n}; in { inherit (c) privateUsers extraFlags; '
                 'binds = map (b: { src = b.hostPath; dst = b.mountPoint; ro = b.isReadOnly; }) (builtins.attrValues c.bindMounts); '
                 'sudoPassword = c.config.security.sudo.wheelNeedsPassword; sub = c.config.users.users.alice.subUidRanges; }; in { r = f "r"; s = f "s"; ok = f "ok"; })')
NONE_DECLARED = "{ services.devEnvironments.instances = lib.mkForce { }; }"
# the guest's resolver: by default the stock copy of the host's resolv.conf, waited for; with nameservers, its own static
RESOLVER = ('{ ns = sys.config.containers.ok.config.networking.nameservers; '
            'host = sys.config.containers.ok.config.networking.useHostResolvConf; '
            'local = sys.config.containers.ok.config.networking.localCommands; '
            'pre = map toString sys.config.systemd.services."container@ok".serviceConfig.ExecStartPre; }')
RESOLVER_SET = '{ services.devEnvironments.nameservers = [ "192.0.2.53" ]; }'
# msi's guests as committed: the fleet's DNS host from fleet.nix, never the host's resolv.conf (an IPv6 RA server)
FLEET_RESOLVER = r"""
let
  c = (builtins.getFlake (toString %(root)s)).nixosConfigurations.msi-ms7758.config;
  dns = (builtins.head (builtins.filter (p: p.port == 53 && p.lan && p.host != null) c.sam.fleet.public)).host;
in { want = c.sam.fleet.hosts.${dns}.address; got = builtins.mapAttrs (_: g: { ns = g.config.networking.nameservers; host = g.config.networking.useHostResolvConf; }) c.containers; }
"""
FLEET_RESOLVER_SEEDED = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  inherit (flake.inputs.nixpkgs) lib;
  lenovo = flake.nixosConfigurations.lenovo;
  seeded = m: (lenovo.extendModules { modules = [ m ]; }).config;
  idle = seeded { services.devEnvironments.instances = lib.mapAttrs (_: _: { paused = true; }) lenovo.config.services.devEnvironments.instances; };
in %(what)s
"""
FLEET_IDLE = ('{ running = idle.services.devEnvironments.running; '
              'open = lib.filterAttrs (_: s: s != { }) (lib.mapAttrs (_: s: lib.filterAttrs (n: v: lib.hasPrefix "allowed" n && v != [ ]) s) idle.networking.firewall.interfaces); }')
FLEET_NFT = ('builtins.filter (m: lib.hasPrefix "sam.workers:" m && lib.hasInfix "networking.firewall.backend" m) '
             '(map (a: a.message) (builtins.filter (a: !a.assertion) (seeded { networking.nftables.enable = true; }).assertions))')
NO_ROOT = ('{ allowed = sys.config.nix.settings.allowed-users; '
           'mounts = builtins.mapAttrs (_: f: f.options) (flake.inputs.nixpkgs.lib.filterAttrs (_: f: builtins.elem "nosuid" f.options) sys.config.fileSystems); '
           'nosuid = builtins.attrNames (flake.inputs.nixpkgs.lib.filterAttrs (_: f: builtins.elem "nosuid" f.options) sys.config.fileSystems); }')
# what a job in the guest can read of its limits, next to the host-side values they must equal
LIMITS = ('{ text = sys.config.containers.ok.config.environment.etc."dev-environment".text; '
          'swap = sys.config.systemd.slices.environments.sliceConfig.MemorySwapMax; inherit (sys.config.nix.settings) max-jobs cores; }')


PROMPT = 'Use $HOME and "$(date)" and `id`, \'single\', a\\b, $$ and a trailing $'


ASUS_POOL = "hosts/asus-b460m/exec-pool.nix"
ASUS_STAGED = "    enable = false;\n    roles = [ ];\n"
ASUS_TURNED_ON = '    enable = true;\n    roles = [ "runner" ];\n'
ON_ROOT = []


def asus_committed_on():
    return ASUS_TURNED_ON in (pathlib.Path(ROOT) / ASUS_POOL).read_text()


def asus_on_root():
    if not ON_ROOT and asus_committed_on():
        ON_ROOT.append(ROOT)
    if not ON_ROOT:
        for stale in pathlib.Path(tempfile.gettempdir()).glob("asus-pool-on-*"):
            if stale.owner() == pathlib.Path.home().owner():
                shutil.rmtree(stale, True)
        tree = pathlib.Path(tempfile.mkdtemp(prefix="asus-pool-on-"))
        atexit.register(shutil.rmtree, tree, True)
        files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
        for f in filter(None, files):
            if os.path.isfile(os.path.join(ROOT, f)):
                (tree / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(os.path.join(ROOT, f), tree / f)
        pool = (tree / ASUS_POOL).read_text()
        check(ASUS_STAGED in pool, f"{ASUS_POOL} either stages asus's pool off (enable = false, roles = [ ]) or turns it on as the owner step does")
        (tree / ASUS_POOL).write_text(pool.replace(ASUS_STAGED, ASUS_TURNED_ON))
        ON_ROOT.append("path:" + str(tree))
    return ON_ROOT[0]


def fleet(case, template=FLEET, host="msi-ms7758"):
    root = asus_on_root() if host == ASUS_ON else ROOT
    return template % {"root": json.dumps(root), "case": case, "prompt": json.dumps(PROMPT), "host": "asus-b460m" if host == ASUS_ON else host}


# (method, path, allowed) against the repository o/r.s; allowed requests reach the dead upstream and fail with 502, the rest are 403
GITHUB_CASES = [
    ("GET", "/repos/o/r.s/pulls", True), ("HEAD", "/repos/o/r.s/issues", True), ("GET", "/repos/o/r.s/compare/main...feat/x", True),
    ("POST", "/repos/o/r.s/pulls", True), ("PATCH", "/repos/o/r.s/pulls/12", True),
    ("POST", "/repos/o/r.s/issues/12/comments", True), ("PATCH", "/repos/o/r.s/issues/comments/99", True),
    ("POST", "/repos/o/r.s/issues/12/assignees", True), ("POST", "/repos/o/r.s/pulls/12/requested_reviewers", True),
    ("GET", "/o/r.s/info/refs?service=git-receive-pack", True), ("POST", "/o/r.s.git/git-receive-pack", True),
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
    # a repository off the list: a public fetch passes (unsigned), a push, its advertisement or its REST does not
    ("GET", "/x/pub/info/refs?service=git-upload-pack", True), ("POST", "/x/pub.git/git-upload-pack", True),
    ("GET", "/x/pub/info/refs?service=git-receive-pack", False), ("POST", "/x/pub.git/git-receive-pack", False),
    ("GET", "/x/pub/info/refs", False), ("POST", "/x/pub/info/refs?service=git-upload-pack", False),
    ("GET", "/x/pub/info/refs?service=git-upload-pack&service=git-receive-pack", False),
    ("GET", "/repos/x/pub", False), ("POST", "/repos/x/pub/pulls", False), ("POST", "/repos/x/pub/issues/1/comments", False),
    ("GET", "/x/pub/../r.s/info/refs?service=git-upload-pack", False),
]
ISSUE_WRITES = [("POST", "/repos/o/r.s/issues"), ("PATCH", "/repos/o/r.s/issues/12"), ("POST", "/repos/o/r.s/issues/12/labels"),
                ("POST", "/REPOS/O/R.S/ISSUES/12/LABELS/"), ("POST", "/repos/o/r.s/issues/12")]
GITHUB_CASES += [(m, p, False) for m, p in ISSUE_WRITES]
# (path, signed) of the git requests above that reach GitHub: a listed repository's carry the token, any other's none
GITHUB_SIGNED = {"/o/r.s/info/refs": True, "/o/r.s.git/git-receive-pack": True, "/x/pub/info/refs": False, "/x/pub.git/git-upload-pack": False}


def sites_of(caddyfile):
    return {b.split("\n", 2)[1].strip(): b for b in caddyfile.split("http:// {")[1:]}


def site_wrong(site, upstream, cases, to="http://127.0.0.1:1"):
    """Runs the generated site of one instance in Caddy with its upstreams pointed at to (a closed port): no network is
    needed. The requests of cases that are not 403 exactly when they should be allowed, or None without caddy."""
    caddy = shutil.which("caddy")
    if caddy is None:
        return None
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


# msi's and lenovo's slots, and asus's once its pool is on, reach GitHub through acer's sidecar (sam.fleet.listeners.github-egress):
# their proxies forward and hold no token, acer's serves the listener with its own slots' list and refusals, to those hosts' addresses alone
FORWARD = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  caddy = c: builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  msi = flake.nixosConfigurations.msi-ms7758.config;
  on = builtins.getFlake %(on)s;
  asus = on.nixosConfigurations.asus-b460m.config;
  acer = flake.nixosConfigurations.acer-swift.config;
  froms = c: builtins.mapAttrs (n: _: c.sam.fleet.listeners.${n}.from) { github-egress = 0; exec-pool-db = 0; gateway-api = 0; };
in {
  asusFrom = { off = froms acer; on = froms on.nixosConfigurations.acer-swift.config; };
  asus = { caddy = caddy asus; creds = asus.systemd.services.dev-env-egress.serviceConfig.LoadCredential; paths = builtins.attrNames asus.systemd.paths;
           filtered = asus.systemd.services ? exec-pool-push-filter;
           piKey = let k = asus.sops.secrets.${asus.sam.workers.piGatewayKey}; in { inherit (k) owner mode; name = asus.sam.workers.piGatewayKey; file = baseNameOf (toString k.sopsFile); };
           piKeyDeclared = asus.sops.secrets ? llm_gateway_pi_key;
           gatewayUrl = asus.sam.fleet.listeners.gateway-api.url;
           refuse = let fw = c: c.networking.firewall.extraCommands; ls = c: builtins.filter (l: flake.inputs.nixpkgs.lib.hasInfix "-A OUTPUT -d" l) (flake.inputs.nixpkgs.lib.splitString "\n" (fw c));
                        want = map (n: "-A OUTPUT -d ${asus.sam.fleet.hosts.${asus.sam.fleet.listeners.${n}.host}.address} -p tcp --dport ${toString asus.sam.fleet.listeners.${n}.port} -m owner ! --uid-owner 0 -j REJECT") [ "gateway-api" "exec-pool-db" "github-egress" ];
                    in { inherit want; gaming = map (l: flake.inputs.nixpkgs.lib.removePrefix "iptables -w " l) (ls asus.specialisation.gaming.configuration); off = ls asus; };
           gamingSecrets = builtins.attrNames asus.specialisation.gaming.configuration.sops.secrets;
           offSecrets = builtins.attrNames flake.nixosConfigurations.asus-b460m.config.sops.secrets;
           slots = map (n: builtins.fromJSON asus.systemd.services."exec-pool-runner-${n}".environment.EXEC_POOL_SLOT) [ "pool1" "pool2" ]; };
  listener = { inherit (msi.sam.fleet.listeners.github-egress) host port from url; };
  msi = { caddy = caddy msi; creds = msi.systemd.services.dev-env-egress.serviceConfig.LoadCredential; paths = builtins.attrNames msi.systemd.paths;
          filtered = msi.systemd.services ? exec-pool-push-filter; slots = msi.homelab.execPool.slots; };
  committedOn = flake.nixosConfigurations.asus-b460m.config.homelab.execPool.enable;
  fleetSlots = msi.homelab.execPool.slots + flake.nixosConfigurations.lenovo.config.homelab.execPool.slots
    + (if flake.nixosConfigurations.asus-b460m.config.homelab.execPool.enable then asus.homelab.execPool.slots else 0);
  acer = { caddy = caddy acer; repos = acer.homelab.execPool.repos;
           fromAddresses = toString (builtins.concatMap (h: [ acer.sam.fleet.hosts.${h}.address ] ++ acer.sam.fleet.hosts.${h}.extraAddresses) acer.sam.fleet.listeners.github-egress.from);
           filter = let sc = acer.systemd.services.exec-pool-push-filter.serviceConfig; in {
             inherit (sc) User PrivateNetwork RestrictAddressFamilies;
             slots = builtins.fromJSON (builtins.readFile (builtins.elemAt (flake.inputs.nixpkgs.lib.splitString " " sc.ExecStart) 3));
             textfile = flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " sc.ExecStart);
             inherit (sc) ReadWritePaths;
             exporter = acer.services.prometheus.exporters.node.extraFlags;
           };
           egressUser = acer.systemd.services.dev-env-egress.serviceConfig.User; };
}
"""


def check_github_forward():
    out = run_eval(FORWARD % {"root": json.dumps(ROOT), "on": json.dumps(asus_on_root())})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    l, msi, acer = got.get("listener", {}), got.get("msi", {}), got.get("acer", {})
    sites = sites_of(msi.get("caddy", ""))
    slots = [sites.get(f"bind unix//run/dev-env-egress/pool{n}/github.sock", "") for n in (1, 2)]
    froms, on = got.get("asusFrom", {}), got.get("committedOn")
    check(froms and on is asus_committed_on() and all(("asus-b460m" in f) is on for f in froms.get("off", {}).values()) and len(froms.get("on", {})) == 3
          and all(f[-1:] == ["asus-b460m"] for f in froms.get("on", {}).values()),
          f"acer admits asus to its GitHub sidecar, queue and gateway exactly while asus's pool is on, as committed ({on}) and as the owner step turns it on ({froms})")
    check(l.get("host") == "acer-swift" and l.get("from") == ["lenovo-21CB001PMX", "msi-ms7758"] + ["asus-b460m"] * bool(on)
          and all(f"reverse_proxy {l.get('url')} {{" in s and "Authorization" not in s for s in slots)
          and not any("gh-hosts" in c for c in msi.get("creds", [])) and "dev-env-egress-gh" not in msi.get("paths", []),
          f"msi's slots forward GitHub to acer's {l.get('url')}, and msi's proxy loads no GitHub token ({slots}, {msi.get('creds')})")
    asus = got.get("asus", {})
    pool1 = sites_of(asus.get("caddy", "")).get("bind unix//run/dev-env-egress/pool1/github.sock", "")
    check(f"reverse_proxy {l.get('url')} {{" in pool1 and "Authorization" not in pool1 and asus.get("filtered") is True
          and not any("gh-hosts" in c for c in asus.get("creds", [])) and "dev-env-egress-gh" not in asus.get("paths", []),
          f"asus's pool slot forwards GitHub to acer's {l.get('url')} through its push filter, and asus's proxy loads no GitHub token ({pool1!r}, {asus.get('creds')})")
    pi = sites_of(asus.get("caddy", "")).get("bind unix//run/dev-env-egress/pool1/llm-gateway.sock", "")
    pool_secrets = {"llm_gateway_pi_lane_key", "llm_gateway_pi_key", "exec_pool_runner_password"}
    check(asus.get("piKey") in ({"owner": None, "mode": "0400", "name": "llm_gateway_pi_lane_key", "file": "llm-gateway-pi-lane.yaml"}, {"owner": "root", "mode": "0400", "name": "llm_gateway_pi_lane_key", "file": "llm-gateway-pi-lane.yaml"})
          and asus.get("piKeyDeclared") is False and "llm_gateway_pi_lane_key:/run/secrets/llm_gateway_pi_lane_key" in asus.get("creds", [])
          and not any(c.startswith("llm_gateway_pi_key:") for c in asus.get("creds", [])) and f"reverse_proxy {asus.get('gatewayUrl')}" in pi
          and not pool_secrets & set(asus.get("gamingSecrets", pool_secrets)) and (on or not pool_secrets & set(asus.get("offSecrets", pool_secrets))),
          f"asus's Pi slot signs acer's gateway with the pi-lane key (sam.workers.piGatewayKey), root 0400 from its own sops file, never the Pi key or its file; neither its gaming boot nor its runner staged off declares the pool's secrets ({asus.get('piKey')}, {pi[:200]!r}, {asus.get('gamingSecrets')}, {asus.get('offSecrets')})")
    refuse = asus.get("refuse", {})
    check(len(refuse.get("want", [])) == 3 and sorted(refuse.get("gaming", [])) == sorted(refuse["want"]) and refuse.get("off") == [],
          f"asus's gaming boot refuses non-root outbound traffic to acer on gateway-api, exec-pool-db and github-egress, read from sam.fleet; its default boot holds no such rule ({refuse})")
    s1, s2 = (asus.get("slots") or [{}, {}])
    asus_sites = sites_of(asus.get("caddy", ""))
    check(s1.get("agents") == ["pi"] and "reserved" not in s1 and s2.get("agents") == ["claude"] and s2.get("reserved") == "paddock"
          and {"paddock", "host-asus-b460m"} <= set(s1.get("capabilities", [])) & set(s2.get("capabilities", []))
          and "bind unix//run/dev-env-egress/pool1/anthropic.sock" not in asus_sites and "bind unix//run/dev-env-egress/pool2/llm-gateway.sock" not in asus_sites
          and "bind unix//run/dev-env-egress/pool2/anthropic.sock" in asus_sites,
          f"asus runs a Pi task and a Paddock task side by side: pool1 offers pi alone (no model-less task) and claims any pi task, pool2 offers claude alone and claims only --requires paddock; each has only its agent's route ({s1}, {s2}, {sorted(k for k in asus_sites if '/pool' in k)})")
    site = next((b for b in acer.get("caddy", "").split("\nhttp://:")[1:] if b.startswith(f"{l.get('port')} {{")), "")
    repos = "(?i:" + "|".join(r.replace(".", "\\.") for r in acer.get("repos", [])) + ")"
    graphql = "@graphql {\n  path /graphql\n  method POST\n}\nhandle @graphql {\n  reverse_proxy unix//run/exec-pool-push-filter/filter.sock {\n    header_up X-Pool-Slot .fleet\n"
    check(acer.get("fromAddresses") and f"@outside not remote_ip {acer.get('fromAddresses')}\n" in site and f"path_regexp ^/{repos}(\\.git)?/" in site
          and re.sub(r"\n\s*", "\n", site).count("/graphql") == 1 and re.sub(r"\n\s*", "\n", graphql).strip() in re.sub(r"\n\s*", "\n", site),
          f"acer serves :{l.get('port')} to its `from` hosts' addresses alone, for its own slots' repositories, GraphQL only through the filter ({site[:300]!r})")
    # the site as a socket's would be: its first two lines a site header and a bind, as site_wrong drops them; the
    # filter's socket a temp path nothing serves, so a GraphQL POST is a 502, never GitHub's
    body = "http:// {\n  bind x\n" + site.split("\n", 1)[1] if site else ""
    body = body.replace("unix//run/exec-pool-push-filter/filter.sock", "unix//nonexistent/filter.sock")
    shut = site_wrong(body, r"https://(api\.)?github\.com", [("GET", "/sammasak/nixos-config/info/refs?service=git-receive-pack", False)])
    opened = site_wrong(body.replace(f"remote_ip {acer.get('fromAddresses')}", "remote_ip 127.0.0.1").replace(repos, "(?i:o/r\\.s)"),
                        r"https://(api\.)?github\.com",
                        [c for c in GITHUB_CASES if c[1] != "/graphql" and c[:2] not in ISSUE_WRITES]
                        + [("POST", "/graphql", 502), ("GET", "/graphql", False)] + [(m, p, 502) for m, p in ISSUE_WRITES])
    check(shut == [] and opened == [], f"acer's listener refuses any other address, and from msi's lets through what a slot's own site does, an issue's writes to the filter as .fleet ({'no caddy on PATH' if shut is None else shut + (opened or [])})")
    check_push_filter(acer, msi, l.get("url"), got.get("fleetSlots"))


# acer's and msi's slots push only their task's refs (homelab.execPool.ownRefsOnly): each slot site sends every
# receive-pack, and every pull request creation on a listed repository, to exec-pool-push-filter with its own name, and
# only the push site behind the filter signs one (acer) or forwards it to acer's sidecar (msi)
RECEIVE = ["/sammasak/nixos-config.git/git-receive-pack", "/SAMMASAK/nixos-config/GIT-RECEIVE-PACK", "/sammasak/skills/git-receive-pack/"]
PULLS = ["/repos/sammasak/nixos-config/pulls", "/REPOS/sammasak/nixos-config/PULLS/", "/repos/SAMMASAK/skills/pulls"]
ISSUES = [("POST", "/repos/sammasak/nixos-config/issues"), ("PATCH", "/repos/sammasak/nixos-config/issues/3"),
          ("POST", "/repos/sammasak/nixos-config/issues/3/labels"), ("POST", "/REPOS/SAMMASAK/nixos-config/ISSUES/3/LABELS/")]


def check_push_filter(acer, msi, forward, fleet_slots):
    f = acer.get("filter", {})
    slots = f.get("slots", {})
    fleet = slots.pop(".fleet", None)
    check(slots and all(v == {"manifest": f"/run/exec-pool-runner/{n}/manifest.json", "repos": acer.get("repos")} for n, v in slots.items())
          and fleet == {"manifest": None, "repos": acer.get("repos"), "slots": fleet_slots} and (fleet_slots or 0) > msi.get("slots", 0) > 0
          and f.get("User") == acer.get("egressUser") and f.get("PrivateNetwork") is True and f.get("RestrictAddressFamilies") == ["AF_UNIX"]
          and msi.get("filtered") is True,
          f"acer's filter reads each slot's runner manifest and repositories, and the fleet's with none, its read budget "
          f"its `from` hosts' {fleet_slots} slots', as the proxy's user with no network; msi runs one too ({f})")
    d = "/run/exec-pool-push-filter-metrics"
    check(f.get("textfile") == f"{d}/push-filter.prom" and f.get("ReadWritePaths") == [f"-{d}"]
          and f"--collector.textfile.directory={d}" in f.get("exporter", []),
          f"acer's filter counts its pushes in a textfile of its own directory, which node-exporter reads ({ {k: f.get(k) for k in ('textfile', 'ReadWritePaths')} })")
    for host, caddy, upstream in [("acer", acer.get("caddy", ""), r"https://(api\.)?github\.com"),
                                  ("msi", msi.get("caddy", ""), re.escape(forward or "-"))]:
        sites = sites_of(caddy)
        for n in slots:
            site = sites.get(f"bind unix//run/dev-env-egress/{n}/github.sock", "")
            if host == "acer":
                check(f"header_up X-Pool-Slot {n}\n" in site and site.find("handle @receive {") < site.find("handle @git {")
                      and -1 < site.find("handle @pulls {") < site.find("handle @write {"),
                      f"{n}'s site sends receive-pack and pull request creation to the filter as {n}, ahead of its git and write routes")
            elif not site:
                continue
            filtered_slot(f"{host}'s {n}", site, upstream)
        signed = host == "acer"
        push_site(host, sites.get("bind unix//run/dev-env-egress/.push.sock", ""), upstream, signed)


def filtered_slot(what, site, upstream_re):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    # on the host the live filter listens at the site's socket and counts what it refuses (ExecPoolPushesRefused):
    # point the site at a socket in a temp dir that nothing serves, so a receive-pack is a 502, never GitHub's
    with tempfile.TemporaryDirectory() as t:
        local = re.sub(r"unix/\S+", f"unix/{t}/filter.sock", site)
        check(set(re.findall(r"unix/(\S+)", local.split("\n", 2)[2])) == {f"{t}/filter.sock"},
              f"{what} site under test proxies to no socket outside its temp dir")
        try:
            wrong = site_wrong(local, upstream_re, [("POST", p, 502) for p in RECEIVE + PULLS + ["/graphql"]]
                               + [(m, p, 502) for m, p in ISSUES]
                               + [("POST", "/repos/sammasak/nixos-config/labels", False),
                                  ("PATCH", "/repos/sammasak/nixos-config/labels/bug", False),
                                  ("GET", "/repos/sammasak/nixos-config/labels", True),
                                  ("GET", "/sammasak/nixos-config/info/refs?service=git-receive-pack", True),
                                  ("POST", "/repos/sammasak/nixos-config/issues/1/comments", True),
                                  ("PATCH", "/repos/sammasak/nixos-config/pulls/12", True),
                                  ("POST", "/repos/x/pub/pulls", False), ("POST", "/REPOS/x/pub/PULLS/", False)],
                               f"http://127.0.0.1:{upstream.server_port}")
        finally:
            upstream.shutdown()
    check(wrong == [] and not any("receive-pack" in p.split("?")[0] or p.lower().rstrip("/").endswith(("/pulls", "/issues/3/labels", "/issues", "/issues/3"))
                                  or p.startswith("/graphql") for p, _ in GitHubRecorder.seen),
          f"{what} site lets no receive-pack, pull request creation, issue write or GraphQL past the filter, refuses another repository's and the repository's labels, and still passes the ref listing and other API calls ({'no caddy on PATH' if wrong is None else wrong})")


def push_site(host, push, upstream_re, signed):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        wrong = site_wrong(push, upstream_re, [
            ("POST", "/sammasak/nixos-config.git/git-receive-pack", True), ("POST", "/sammasak/skills/git-receive-pack", True),
            ("POST", "/x/pub/git-receive-pack", False), ("GET", "/sammasak/skills/git-receive-pack", False),
            ("POST", "/sammasak/skills/git-upload-pack", False), ("POST", "/repos/sammasak/skills/pulls", True),
            ("POST", "/repos/x/pub/pulls", False), ("GET", "/repos/sammasak/skills/pulls", False),
            ("POST", "/repos/sammasak/skills/issues/1/comments", False), ("POST", "/repos/sammasak/skills/pulls/1/comments", False),
            ("POST", "/sammasak/skills/../x/git-receive-pack", False), ("POST", "/sammasak%2fskills/git-receive-pack", False),
            ("POST", "/graphql", True), ("GET", "/graphql", False), ("POST", "/graphql/x", False),
            ("POST", "/repos/sammasak/skills/issues", True), ("PATCH", "/repos/sammasak/skills/issues/3", True),
            ("POST", "/repos/sammasak/skills/issues/3/labels", True), ("POST", "/repos/x/pub/issues", False),
            ("POST", "/REPOS/SAMMASAK/skills/ISSUES/3/LABELS/", True),
            ("POST", "/repos/sammasak/skills/labels", False), ("PATCH", "/repos/sammasak/skills/labels/bug", False),
            ("PUT", "/repos/sammasak/skills/issues/3/labels", False),
        ], f"http://127.0.0.1:{upstream.server_port}") if push else ["no push site"]
    finally:
        upstream.shutdown()
    check(wrong == [] and GitHubRecorder.seen and all(bool(a) == signed for _, a in GitHubRecorder.seen),
          f"{host}'s push site {'signs' if signed else 'forwards, unsigned,'} a listed repository's receive-pack and pull request creation, issue write and GraphQL, alone ({'no caddy on PATH' if wrong is None else wrong})")


def check_github_proxy(site):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        wrong = site_wrong(site, r"https://(api\.)?github\.com", GITHUB_CASES, f"http://127.0.0.1:{upstream.server_port}")
    finally:
        upstream.shutdown()
    check(wrong == [], f"the GitHub site lets agents comment, assign and do pull request work and git, fetch any other repository, and refuses issue writes with no filter to read their labels, the repository's labels, merges, refs, contents, workflows, releases, reviews, dot segments and anything but a fetch off the list ({'no caddy on PATH' if wrong is None else wrong})")
    seen = {p.split("?")[0]: a for p, a in GitHubRecorder.seen if p.split("?")[0] in GITHUB_SIGNED}
    check(wrong is None or (seen.keys() == GITHUB_SIGNED.keys() and all(bool(seen[p]) == signed for p, signed in GITHUB_SIGNED.items())),
          f"a listed repository's git requests reach GitHub with the token, another's with no Authorization ({seen})")


class GitHubRecorder(http.server.BaseHTTPRequestHandler):
    """GitHub as the site's upstream: each path that reached it and the Authorization it carried."""
    seen = []

    def answer(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        GitHubRecorder.seen.append((self.path, self.headers.get("Authorization")))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = do_HEAD = answer

    def log_message(self, *_):
        pass


# acer's and msi's slots query black-pi's monitoring read only (homelab.execPool.monitoring); msi with it off is the off case
MONITORING = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  caddy = c: builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  env = c: c.containers.pool1.config.environment.variables;
  acer = flake.nixosConfigurations.acer-swift.config;
  msi = flake.nixosConfigurations.msi-ms7758.config;
  off = (flake.nixosConfigurations.msi-ms7758.extendModules {
    modules = [ { homelab.execPool.monitoring = flake.inputs.nixpkgs.lib.mkForce false; } ];
  }).config;
in {
  acer = { caddy = caddy acer; env = env acer; };
  msi = { env = env msi; };
  off = { caddy = caddy off; env = env off; };
  urls = builtins.mapAttrs (n: _: acer.sam.fleet.listeners.${n}.url) { prometheus = 0; alertmanager = 0; loki = 0; };
}
"""
READ = ("GET", "POST")
MONITORING_CASES = {
    "prometheus": [
        *[(m, p, True) for m in READ for p in ("/api/v1/query?query=up", "/api/v1/query_range?query=up&start=0&end=1&step=1",
                                                "/api/v1/series?match[]=up", "/api/v1/labels", "/api/v1/label/job/values")],
        ("GET", "/api/v1/rules", True), ("GET", "/api/v1/alerts", True),
        ("GET", "/api/v1/query?query=sum(rate(x%7Ba%3D%22b%2Fc%22%7D%5B5m%5D))", True),
        ("POST", "/api/v1/admin/tsdb/delete_series?match[]=up", False), ("POST", "/api/v1/admin/tsdb/snapshot", False),
        ("PUT", "/api/v1/admin/tsdb/clean_tombstones", False), ("POST", "/api/v1/write", False), ("POST", "/api/v1/otlp/v1/metrics", False),
        ("POST", "/-/reload", False), ("PUT", "/-/quit", False), ("POST", "/api/v1/rules", False), ("POST", "/api/v1/alerts", False),
        ("GET", "/api/v1/status/config", False), ("GET", "/api/v1/targets", False), ("DELETE", "/api/v1/query", False), ("PUT", "/api/v1/query", False),
        ("GET", "/api/v1/admin/../query", False), ("GET", "/api/v1//query", False), ("GET", "/api/v1/%71uery", False),
        ("POST", "/api/v1/query/../admin/tsdb/snapshot", False), ("POST", "/api/v1/query%2F..%2Fadmin%2Ftsdb%2Fsnapshot", False),
        ("GET", "/api/v1/label/../../admin/values", False), ("GET", "/api/v1/query/", False), ("GET", "/", False),
        ("POST", "/api/v1/query", 413, {}, (1 << 20) + 1),
    ],
    "alertmanager": [
        ("GET", "/api/v2/alerts", True), ("GET", "/api/v2/alerts?filter=alertname%3D%22X%22&active=true", True),
        ("POST", "/api/v2/alerts", False), ("GET", "/api/v2/silences", False), ("POST", "/api/v2/silences", False),
        ("DELETE", "/api/v2/silence/abc", False), ("POST", "/-/reload", False), ("GET", "/api/v2/status", False),
        ("POST", "/api/v1/alerts", False), ("GET", "/api/v2/alerts/groups", False), ("GET", "/api/v2//alerts", False),
    ],
    "loki": [
        *[(m, p, True) for m in READ for p in ('/loki/api/v1/query_range?query=%7Bjob%3D%22x%22%7D', "/loki/api/v1/series?match[]=%7Bjob%3D%22x%22%7D",
                                                '/loki/api/v1/query?query=%7Bjob%3D%22x%22%7D')],
        ("GET", "/loki/api/v1/labels", True), ("GET", "/loki/api/v1/label/job/values", True),
        ("POST", "/loki/api/v1/push", False), ("POST", "/api/prom/push", False), ("POST", "/otlp/v1/logs", False),
        ("POST", "/loki/api/v1/delete?query=x", False), ("DELETE", "/loki/api/v1/delete", False), ("GET", "/loki/api/v1/tail", False),
        ("POST", "/flush", False), ("GET", "/config", False), ("POST", "/loki/api/v1/rules/ns", False), ("POST", "/loki/api/v1/labels", False),
        ("GET", "/loki/api/v1/push/../labels", False), ("POST", "/loki/api/v1/query", 413, {}, (1 << 20) + 1),
    ],
}
TOKEN_ROUTES = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  caddy = c: builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  acer = flake.nixosConfigurations.acer-swift.config;
  msi = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { homelab.execPool.agents = [ "claude" "codex" ]; } ]; }).config;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) msi.assertions);
  acer = caddy acer;
  msi = caddy msi;
  gateway = acer.sam.fleet.listeners.gateway-api.url;
  forward = msi.sam.fleet.listeners.codex-egress.url;
  tokens = acer.sam.workers.codexEgress.tokens;
}
"""
SSH_SIBLING = '{ imports = [ ({ config, ... }: { services.devEnvironments.credentials.sib = config.services.devEnvironments.paths.home + "/.sshx/k"; }) ]; services.devEnvironments.instances.t = { }; }'
ODD_PATHS = ["/V1/messages", "/x/v1/messages", "/v1//messages", "/v1/%6dessages", "/v1/messages/../models", "/v1/messages%2f..%2fmodels", "/v1/messages\\..\\models", "/v1/./messages"]
MONITORING_ENV = {"PROMETHEUS_URL": "http://127.0.0.1:4105", "ALERTMANAGER_URL": "http://127.0.0.1:4106", "LOKI_ADDR": "http://127.0.0.1:4107"}


def check_monitoring():
    out = run_eval(MONITORING % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    acer, msi, off, urls = got.get("acer", {}), got.get("msi", {}), got.get("off", {}), got.get("urls", {})
    sites = sites_of(acer.get("caddy", ""))
    check(all({k: h.get("env", {}).get(k) for k in MONITORING_ENV} == MONITORING_ENV for h in (acer, msi))
          and not any(k in off.get("env", {}) for k in MONITORING_ENV) and not any(f"/{n}.sock" in off.get("caddy", "") for n in MONITORING_CASES),
          f"acer's and msi's slots get PROMETHEUS_URL, ALERTMANAGER_URL and LOKI_ADDR on their loopback; msi with the switch off, no route ({out.stderr.strip()[-300:]})")
    for name, cases in MONITORING_CASES.items():
        site = sites.get(f"bind unix//run/dev-env-egress/pool1/{name}.sock", "")
        GitHubRecorder.seen = []
        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        try:
            # each request carries a login of the guest's own, which must not reach the upstream
            signed = [(m, p, a, *(more or [{"Authorization": "Bearer guest", "Cookie": "c=1"}, 2])) for m, p, a, *more in cases]
            wrong = site_wrong(site, re.escape(urls.get(name, "-")), signed, f"http://127.0.0.1:{upstream.server_port}") if site and name in urls else ["no site or listener"]
        finally:
            upstream.shutdown()
        check(wrong == [], f"the {name} site passes its query endpoints and refuses admin, write, silence, lifecycle and odd paths ({'no caddy on PATH' if wrong is None else wrong})")
        seen = GitHubRecorder.seen
        # the oversized body's request is on an allowed path and reaches it cut short
        allowed = {p for _, p, a, *_ in cases if a is True or a == 413}
        check(wrong is None or ({p for p, _ in seen} == allowed and not any(auth for _, auth in seen)),
              f"what reaches {name} is the allowed paths alone, with the guest's Authorization dropped ({seen})")


def check_token_routes():
    out = run_eval(TOKEN_ROUTES % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [], f"msi with a codex slot fails no assertion ({got.get('failing', out.stderr.strip()[-300:])})")
    gateway, forward = re.escape(got.get("gateway", "-")), re.escape(got.get("forward", "-"))
    tokens = got.get("tokens", "-")
    with tempfile.TemporaryDirectory() as none:
        for host, route, upstream, expected in [
            ("acer", "anthropic", r"https://api\.anthropic\.com", [("POST", "/v1/messages?beta=true", 200), ("GET", "/v1/models", 200), ("GET", "/v1/models?after=a%2Fb//c", 200)]),
            ("acer", "llm-gateway", gateway, [("POST", "/v1/chat/completions", 200), ("GET", "/v1/models", 200)]),
            ("acer", "openai", r"https://(chatgpt\.com|api\.openai\.com)", [("POST", "/v1/responses", 503)]),
            ("msi", "anthropic", r"https://api\.anthropic\.com", [("POST", "/v1/messages", 200)]),
            ("msi", "openai", forward, [("POST", "/v1/responses", 200)]),
        ]:
            sites = sites_of(got.get(host, ""))
            site = sites.get(f"bind unix//run/dev-env-egress/pool1/{route}.sock", "")
            if (host, route) == ("acer", "openai"):
                check(tokens in site, f"acer's openai site reads its login from {tokens}, swapped for an empty directory so the gate host's own login does not decide the answer")
                site = site.replace(tokens, f"{none}/tokens")
            GitHubRecorder.seen = []
            stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
            threading.Thread(target=stub.serve_forever, daemon=True).start()
            try:
                cases = expected + [(expected[0][0], p, False) for p in ODD_PATHS]
                wrong = site_wrong(site, upstream, cases, f"http://127.0.0.1:{stub.server_port}") if site else ["no site"]
            finally:
                stub.shutdown()
            reached = {p for p, _ in GitHubRecorder.seen}
            check(wrong == [] and reached <= {p for _, p, a in expected if a == 200},
                  f"{host}'s {route} route answers {expected} and refuses a path outside a lower-case /v1/ and an escape, dot segment, doubled slash or backslash in it ({'no caddy on PATH' if wrong is None else wrong}, reached {sorted(reached)})")


OTLP_CASES = [("POST", "/v1/metrics", True), ("POST", "/v1/logs", True), ("GET", "/v1/metrics", False), ("POST", "/v1/traces", False),
              ("POST", "/v1/metrics/x", False), ("POST", "/", False), ("PUT", "/v1/logs", False), ("HEAD", "/v1/metrics", False),
              ("OPTIONS", "/v1/logs", False), ("POST", "/V1/METRICS", False), ("POST", "/v1//logs", False), ("POST", "/v1/metrics/../logs", False),
              ("POST", "/v1/metrics?x=1", True), ("POST", "/v1/metrics/", False),
              ("POST", "/v1/logs", True, {"X-Otel-Worker": "other"}, 2), ("POST", "/v1/logs", 413, {}, (1 << 20) + 1)]


class Recorder(http.server.BaseHTTPRequestHandler):
    """The relay as the OTLP site sees it: what reached it, with the worker it was stamped with and the body's size."""
    seen = []

    def do_POST(self):
        size = len(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        Recorder.seen.append((self.path, self.headers.get_all("X-Otel-Worker"), size))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass


def check_telemetry(got, out):
    check(got.get("failing") == [], f"msi as a nativeOtel host with telemetry instances fails no assertion ({got.get('failing', out.stderr.strip()[-600:])})")
    tel, plain = got.get("tel", {}), got.get("plain", {})
    check(got.get("secret") in ({"owner": None, "mode": "0400"}, {"owner": "root", "mode": "0400"}), f"msi's native_otlp_auth is root-owned 0400, read only by sops-nix rendering the relay's auth.conf ({got.get('secret')})")
    h_env = got.get("host", {}).get("env", {})
    h_left = sorted(k for k in h_env if k.startswith(("OTEL_", "HARNESS_")) or k in ("CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"))
    check(bool(h_env) and not h_left and h_env.get("DISABLE_TELEMETRY") == "1" and got.get("host", {}).get("mode") is None,
          f"msi's own host sessions keep their Claude settings: no telemetry, no scrub override, no default mode ({h_left}, {got.get('host', {}).get('mode')})")
    env = tel.get("env", {})
    attrs = "host.name=msi-ms7758,worker.name=tel"
    check(env.get("CLAUDE_CODE_ENABLE_TELEMETRY") == "1" and env.get("OTEL_METRICS_EXPORTER") == env.get("OTEL_LOGS_EXPORTER") == "otlp"
          and env.get("OTEL_EXPORTER_OTLP_PROTOCOL") == "http/protobuf" and env.get("OTEL_EXPORTER_OTLP_ENDPOINT") == env.get("HARNESS_OTLP_ENDPOINT") == "http://127.0.0.1:4319"
          and env.get("OTEL_RESOURCE_ATTRIBUTES") == env.get("HARNESS_RESOURCE_ATTRIBUTES") == attrs and env.get("OTEL_METRICS_INCLUDE_REPOSITORY") == "true"
          and all(env.get(k) == "0" for k in ("OTEL_LOG_USER_PROMPTS", "OTEL_LOG_TOOL_CONTENT", "OTEL_LOG_TOOL_DETAILS", "OTEL_LOG_RAW_API_BODIES")),
          f"a telemetry guest's Claude exports metrics and logs to its loopback 4319 as {attrs}, the HARNESS_ copies set, no content ({ {k: v for k, v in env.items() if 'OTEL' in k or 'HARNESS' in k} })")
    check(tel.get("sockets", {}).get("otlp-egress") == ["127.0.0.1:4319"] and "/run/dev-env-egress/tel" in tel.get("binds", []),
          f"a telemetry guest's 127.0.0.1:4319 is a socket to its own egress directory ({tel.get('sockets')})")
    leak = [x for x in tel.get("binds", []) + list(tel.get("variables", {}).values()) + list(env.values()) if "native_otlp" in x or "/run/secrets" in x]
    leak += [x for x in got.get("credentials", []) if "native_otlp" in x]
    check(not leak and not tel.get("relay") and tel.get("secrets") == [] and "native_otlp" not in got.get("caddy", ""),
          f"no token path reaches a guest, its env or the proxy: no bind, variable or credential names it, no relay or secret in the guest ({leak})")
    hooks = [h for h in tel.get("hooks", []) if h.endswith("/hooks/emit-work-ref.sh")]
    check(len(hooks) == (2 if got.get("pinned") else 0), f"a telemetry guest runs emit-work-ref.sh on Stop and SessionStart exactly when the skills pin carries it ({len(hooks)}, pinned {got.get('pinned')})")
    skill_hooks = [h for h in tel.get("hooks", []) if h.endswith("/hooks/emit-skill-use.sh")]
    check(len(skill_hooks) == (2 if got.get("skill_pinned") else 0), f"a telemetry guest runs emit-skill-use.sh on PreToolUse(Skill) and UserPromptSubmit exactly when the skills pin carries it ({len(skill_hooks)}, pinned {got.get('skill_pinned')})")
    cdx = got.get("cdx", {})
    for name, g in (("tel", tel), ("cdx", cdx)):
        wrapped = [w for w in g.get("codex_wrappers", []) if f'OTEL_RESOURCE_ATTRIBUTES=\'host.name=msi-ms7758,worker.name={name}\'' in w and "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative" in w
                   and "/run/secrets" not in w and "OTEL_EXPORTER_OTLP_HEADERS" not in w]
        check(g.get("codex_otel") is True and len(wrapped) == 1 and g.get("sockets", {}).get("otlp-egress") == ["127.0.0.1:4319"],
              f"guest {name} (telemetry left at its default on a nativeOtel host): Codex exports metrics only (exporter and trace_exporter none, no log_user_prompt) to its loopback 4319 as host.name=msi-ms7758,worker.name={name} ({g.get('codex_otel')}, {len(wrapped)} wrapper)")
    check(cdx.get("env", {}).get("CLAUDE_CODE_ENABLE_TELEMETRY") == "1" and not cdx.get("relay") and cdx.get("secrets") == [],
          "a codex instance gets the same telemetry by default, and neither relay nor secret")
    p_env = plain.get("env", {})
    left = sorted(k for k in p_env if k.startswith(("OTEL_", "HARNESS_")) or k == "CLAUDE_CODE_ENABLE_TELEMETRY")
    check(not left and "otlp-egress" not in plain.get("sockets", {}) and not any(h.endswith(("emit-work-ref.sh", "emit-skill-use.sh")) for h in plain.get("hooks", []))
          and plain.get("codex_otel") is False and plain.get("codex_wrappers") == [],
          f"a guest with telemetry = false, on that nativeOtel host, gets none of it, for Claude or Codex ({left}, {plain.get('codex_otel')}, {plain.get('codex_wrappers')})")
    posture = lambda g: (g.get("env", {}).get("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"), g.get("mode"))
    check(bool(env) and posture(tel) == posture(plain) == (None, None), f"telemetry leaves a guest's CLAUDE_CODE_SUBPROCESS_ENV_SCRUB and defaultMode as they are without it ({posture(tel)} vs {posture(plain)})")
    sites = sites_of(got.get("caddy", ""))
    site = sites.get("bind unix//run/dev-env-egress/tel/otlp.sock", "")
    check(bool(site) and "bind unix//run/dev-env-egress/plain/otlp.sock" not in sites and "reverse_proxy http://127.0.0.1:4319" in site
          and "request_header X-Otel-Worker tel\n" in site and "max_size 1MiB" in site,
          f"only the telemetry instance has an OTLP site; it forwards to the host's relay stamped X-Otel-Worker tel, bodies to 1MiB ({sorted(sites)})")
    relay = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    try:
        wrong = site_wrong(site, r"http://127\.0\.0\.1:4319", OTLP_CASES, f"http://127.0.0.1:{relay.server_port}")
    finally:
        relay.shutdown()
    check(wrong == [], f"the OTLP site passes POST /v1/metrics and /v1/logs and refuses everything else ({'no caddy on PATH' if wrong is None else wrong})")
    seen = Recorder.seen
    check(len(seen) >= 3 and all(p.split("?")[0] in ("/v1/metrics", "/v1/logs") and w == ["tel"] and n <= 1 << 20 for p, w, n in seen),
          f"the relay sees only the exact paths, X-Otel-Worker tel even when the guest sent its own, and no body over 1MiB ({seen})")


def check_eval_cache(facts):
    """The directory the guests' Nix keeps its evaluation cache in is the one bound per instance."""
    real = subprocess.run(["nix-store", "--realise", facts.get("nixDrv", "")], capture_output=True, text=True)
    nix = next((o for o in real.stdout.split() if os.access(f"{o}/bin/nix", os.X_OK)), None) if real.returncode == 0 else None
    bound = [pathlib.PurePath(n).name for n in facts.get("evalCache", [])]
    with tempfile.TemporaryDirectory() as d:
        flake = pathlib.Path(d, "flake")
        flake.mkdir()
        flake.joinpath("flake.nix").write_text("{ outputs = _: { x = 1; }; }")
        env = {**os.environ, "HOME": d, "XDG_CACHE_HOME": f"{d}/cache"}
        run = subprocess.run([f"{nix}/bin/nix", "eval", "--extra-experimental-features", "nix-command flakes", f"path:{flake}#x"],
                             capture_output=True, text=True, env=env) if nix else None
        made = sorted(p.name for p in pathlib.Path(d, "cache", "nix").glob("eval-cache-v*")) if run and run.returncode == 0 else []
    check(made != [] and made == bound, f"the guests' Nix writes its evaluation cache to {made} and that directory is the one bound per instance ({bound})")


def check_gcroots(facts):
    """Runs the root refresh against a scratch state directory and roots."""
    store = pathlib.Path(os.path.realpath(shutil.which("bash") or "")).parents[1]
    if store.parent != pathlib.Path("/nix/store"):
        check(False, "a store path to root exists for the gcroots test")
        return
    with tempfile.TemporaryDirectory() as d:
        state, roots = pathlib.Path(d, "state"), pathlib.Path(d, "roots")
        sroots = pathlib.Path(d, "sroots")
        script = (facts["gcroots"].replace(facts["stateDir"], str(state)).replace("/nix/var/nix/gcroots/per-container", str(roots))
                  .replace("/nix/var/nix/gcroots/dev-env-sessions", str(sroots)))
        gc = state / "n" / "home" / "proj" / ".devenv" / "gc"
        gc.mkdir(parents=True)
        (gc / "shell").symlink_to(store)
        stub = pathlib.Path(d, "stub")
        stub.mkdir()
        stub.joinpath("find").write_text("#!/bin/sh\nexit 1\n")
        stub.joinpath("find").chmod(0o755)
        (roots / "n").mkdir(parents=True)
        (roots / "n" / "home-stale").symlink_to(store)

        def refresh(path=os.environ["PATH"]):
            return subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, env={**os.environ, "PATH": path})

        run = refresh()
        names = sorted(p.name for p in (roots / "n").iterdir())
        check(run.returncode == 0 and len(names) == 1 and names[0].startswith("home-") and names[0] != "home-stale"
              and (roots / "n" / names[0]).resolve() == store.resolve(),
              f"the root refresh adds a root for each devenv link and drops the stale one ({run.returncode}, {names}, {run.stderr.strip()[-200:]})")
        (roots / "n" / "home-stale").symlink_to(store)
        run = refresh(f"{stub}:{os.environ['PATH']}")
        check(run.returncode != 0 and (roots / "n" / "home-stale").is_symlink(),
              f"a scan that fails fails the refresh, and with it the garbage collection, and drops no root ({run.returncode})")
        check("find \"$home\" -ignore_readdir_race" in facts["gcroots"], "the scan ignores a directory a running guest deletes under it")

        # a parked session and a docked one each get their own roots; a key gone for over an hour loses its roots, one
        # gone for less keeps them (a dock or park may have moved the tree past this run)
        for tree in ("t1/tree/work", "dock/pool1/cur/work"):
            g = state / ".sessions" / tree / "proj" / ".devenv" / "gc"
            g.mkdir(parents=True)
            (g / "shell").symlink_to(store)
        for key, age in (("parked/gone-old", 7200), ("dock/gone-new", 0)):
            (sroots / key).mkdir(parents=True)
            (sroots / key / "home-x").symlink_to(store)
            os.utime(sroots / key, (time.time() - age, time.time() - age))
        run = refresh()
        got = {str(k.relative_to(sroots)): sorted(p.name for p in k.iterdir()) for k in sroots.glob("*/*")} if sroots.is_dir() else {}
        check(run.returncode == 0 and sorted(got) == ["dock/gone-new", "dock/pool1", "parked/t1"]
              and all(len(got[k]) == 1 and (sroots / k / got[k][0]).resolve() == store.resolve() for k in ("parked/t1", "dock/pool1")),
              f"a parked and a docked session tree each root their devenv link, and only a key gone for an hour is dropped ({run.returncode}, {got}, {run.stderr.strip()[-200:]})")


ALERT_ON = '{ services.devEnvironments.alert = "/alert"; }'
BUSY_CASE = '{ services.devEnvironments.agents = { aider.command = [ "/opt/aider/bin/aider" "--yes" ]; odd.command = [ "/x/it\'s|*" ]; }; }'
BUSY = 'sys.config.systemd.services."dev-env-reset@".script'
BUSY_SHAPES = [
    (["claude", "--dangerously-skip-permissions"], True), (["/nix/store/x-claude-code/bin/claude"], True),
    (["bash", "/nix/store/x-claude-code/bin/.claude-wrapped"], True), (["node", "/nix/store/x-claude-code-2/lib/cli.js"], True),
    (["codex"], True), (["/opt/aider/bin/aider", "--yes"], True), (["python3", "/usr/bin/aider"], True),
    (["/x/it's|*"], True), (["it's"], False), (["its|x"], False), (["bash", "-l"], False), (["aider-helper"], False), (["vim", "claude.md"], False), (["a", "b", "c", "claude"], False),
]


RESET_TIMEOUT = 'let u = sys.config.systemd.services."dev-env-reset@"; in { inherit (u) script; TimeoutStartSec = u.serviceConfig.TimeoutStartSec or null; }'


def check_reset_timeout():
    """dev-env-reset@ is bounded by systemd; once it has stopped the container, the TERM of a timeout starts it again."""
    out = nix_eval("{ }", RESET_TIMEOUT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    lines = [l.strip() for l in got.get("script", "").splitlines()]
    trap = next((l for l in lines if l.startswith("trap ") and l.endswith(" TERM")), None)
    stop = lines.index('systemctl stop "container@$n.service"') if 'systemctl stop "container@$n.service"' in lines else None
    steps = next((i for i, l in enumerate(lines) if "dev-env-reset-steps" in l), None)
    placed = trap is not None and stop is not None and steps is not None and stop < lines.index(trap) < steps
    ends = {}
    if trap:
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "systemctl").write_text(f'#!/bin/sh\necho "$@" > {d}/called\n')
            pathlib.Path(d, "systemctl").chmod(0o755)
            for how, nap in (("killed", "30"), ("done", "0")):
                pathlib.Path(d, "called").unlink(missing_ok=True)
                proc = subprocess.Popen(["bash", "-c", f"n=pool1\n{trap}\nsleep {nap}\n"], start_new_session=True,
                                        env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"})
                if how == "killed":
                    time.sleep(1)
                    os.killpg(proc.pid, signal.SIGTERM)
                rc = proc.wait(timeout=30)
                called = pathlib.Path(d, "called")
                ends[how] = (rc, called.read_text().strip() if called.exists() else None)
    check(got.get("TimeoutStartSec") == "10min" and placed
          and ends == {"killed": (1, "start --no-block container@pool1.service"), "done": (0, None)},
          f"a reset that hangs on a holder fails after 10min and, past its stop, starts the container again; a reset that ends leaves it alone "
          f"({got.get('TimeoutStartSec') or out.stderr.strip()[-300:]}, {trap}, placed {placed}, {ends})")


PROBE_ORDER = r"""
let c = (builtins.getFlake (toString %(root)s)).nixosConfigurations.%(host)s.config; in {
  after = c.systemd.services.exec-pool-slot-probe.after;
  slots = c.homelab.execPool.slots;
  egress = c.systemd.services ? dev-env-egress;
}
"""


def check_probe_order():
    """The slot probe never runs between an activation's stop and start of the egress proxy or a slot's container."""
    for host in ("acer-swift", "lenovo"):
        out = run_eval(PROBE_ORDER % {"root": json.dumps(ROOT), "host": host})
        got = json.loads(out.stdout) if out.returncode == 0 else {}
        want = ["dev-env-egress.service"] + [f"container@pool{n}.service" for n in range(1, got.get("slots", 0) + 1)]
        check(got.get("egress") is True and got.get("slots", 0) > 0 and all(u in got.get("after", []) for u in want),
              f"{host}: exec-pool-slot-probe is ordered after {want} ({got or out.stderr.strip()[-300:]})")


def check_busy_agents():
    """Runs dev-env-reset@'s busy test, as the unit carries it, on argv shapes: every declared agent counts, not a fixed list."""
    out = nix_eval(BUSY_CASE, BUSY)
    script = json.loads(out.stdout) if out.returncode == 0 else ""
    m = re.search(r"^\s*(case \$a in .*?esac)$", script, re.M)
    if not m:
        check(False, f"the busy test is found in dev-env-reset@'s script ({out.stderr.strip()[-300:]})")
        return
    test = 'for a in "${@:0:3}"; do ' + m[1].replace('echo "$pid"', "echo busy") + "; done"
    for argv, want in BUSY_SHAPES:
        got = subprocess.run(["bash", "-c", test, *argv], capture_output=True, text=True).stdout.strip() == "busy"
        check(got == want, f"a reset {'refuses' if want else 'proceeds'} while {argv} runs in the guest ({m[1]})")


ACT = ('let u = sys.config.systemd.services; in { inherit (sys.config.services.devEnvironments) stateDir; text = u.dev-environments-prepare.script; '
       'activation = sys.config.system.activationScripts ? devEnvironments; inherit (u.dev-environments-prepare) wantedBy; '
       'mounts = u.dev-environments-prepare.unitConfig.RequiresMountsFor; type = u.dev-environments-prepare.serviceConfig; '
       'okAfter = u."container@ok".after or [ ]; resetAfter = u."dev-env-reset@".after or [ ]; resetUnit = sys.config.systemd.units."dev-env-reset@.service".text; resetWantedBy = u."dev-env-reset@".wantedBy; okWants = u."container@ok".wants or [ ]; tmpfiles = sys.config.systemd.tmpfiles.rules; }')
RETIRED = '{ services.devEnvironments.retired = [ "gone" "live" "link" ]; }'
PAUSED_ONE = '{ services.devEnvironments.instances.idle.paused = true; }'
PAUSED = '{ services.devEnvironments.instances = { a = { }; b = { }; c.paused = true; d.paused = true; }; }'
PAUSED_FACTS = r"""{
  low = sys.config.systemd.slices.environments.sliceConfig.MemoryLow;
  containers = builtins.attrNames sys.config.containers;
  units = builtins.filter (n: builtins.match ".*[-@][cd](\\.service)?" n != null) (builtins.attrNames sys.config.systemd.services);
  declared = builtins.listToAttrs (map (n: { name = n; value = sys.config.systemd.services ? "${sys.config.services.devEnvironments.unitPrefix}-${n}"; }) [ "ok" "a" "b" "c" "d" ]);
}"""


def userns(*argv, **kw):
    return subprocess.run(["unshare", "-r", "--map-auto", *argv], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"/run/wrappers/bin:{os.environ['PATH']}"}, **kw)


def activation_run(text, state, active=(), held=None):
    """Runs dev-environments-prepare's script (its own ERR trap marks a failed step and the run goes on) as root in
    a user namespace with the subuid range mapped, so the instance's user is a second uid that root-only directories
    shut out, under umask 077 (what `devenv tasks run` inherits on msi): a mode left to the umask fails on every host.
    Returns the exit status and a listing of what is under the state directory: path, mode, uid:gid. With held, the
    state directory's .prepare.lock is held for two seconds after the start and held() is called before it is let go."""
    stubs = pathlib.Path(state, "stubs")
    stubs.mkdir(exist_ok=True)
    stubs.joinpath("active").write_text("".join(f"container@{n}.service\n" for n in active))
    systemctl = stubs / "systemctl"
    systemctl.write_text(f'#!/bin/sh\ngrep -qx "$3" {stubs}/active\n')
    systemctl.chmod(0o755)
    text = re.sub(r"/nix/store/\S+/bin/systemctl", str(systemctl), text)
    text = text.replace("/nix/var/nix/profiles/per-container", f"{state}/profiles").replace("/nix/var/nix/gcroots/per-container", f"{state}/gcroots")
    text = re.sub(r"-o \S+ -g \S+", "-o 1000 -g 100", re.sub(r"chown -h \S+:\S+", "chown -h 1000:100", text))
    harness = f"umask 077\n(\n{text}\n)\nrc=$?; cd {state}/files && find . -mindepth 1 -printf '%P %m %U:%G\\n' | sort; exit $rc"
    if held is None:
        run = userns("bash", "-c", harness)
    else:
        with open(pathlib.Path(state, "files", ".prepare.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            proc = subprocess.Popen(["unshare", "-r", "--map-auto", "bash", "-c", harness], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env={**os.environ, "PATH": f"/run/wrappers/bin:{os.environ['PATH']}"})
            time.sleep(2)
            held()
        out, err = proc.communicate(timeout=120)
        run = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    return run.returncode, dict((line.split()[0], tuple(line.split()[1:])) for line in run.stdout.splitlines() if line), run.stderr


def check_activation():
    """dev-environments-prepare, executed: a fresh host, a second run, a planted symlink, retired instances."""
    texts = {}
    for key, case in (("fresh", "{ }"), ("retired", RETIRED), ("paused", PAUSED_ONE)):
        out = nix_eval(case, ACT)
        texts[key] = json.loads(out.stdout) if out.returncode == 0 else None
        if texts[key] is None:
            check(False, f"dev-environments-prepare evaluates ({out.stderr.strip()[-300:]})")
            return
    out = subprocess.run(["nix", "build", "--impure", "--no-link", "--print-out-paths", "--expr",
                          stub_expr("{ }", 'sys.pkgs.writeText "reset" sys.config.systemd.services."dev-env-reset@".script')], capture_output=True, text=True)
    steps = re.search(r"/nix/store/\S+-dev-env-reset-steps", pathlib.Path(out.stdout.strip()).read_text()) if out.returncode == 0 else None
    if steps is None:
        check(False, f"dev-env-reset@ runs dev-env-reset-steps ({out.stderr.strip()[-300:]})")
        return
    texts["reset"] = {"stateDir": texts["fresh"]["stateDir"], "text": "set -- ok caches\n" + pathlib.Path(steps[0]).read_text()}
    f = texts["fresh"]
    check(f["activation"] is False and f["wantedBy"] == ["multi-user.target"] and f["type"].get("Type") == "oneshot"
          and f["type"].get("RemainAfterExit") is True and f["type"].get("ProtectSystem") == "strict" and f["type"].get("ReadWritePaths") == f["mounts"]
          and f["mounts"] == [f["stateDir"], "/nix/var/nix/profiles/per-container", "/nix/var/nix/gcroots/per-container"]
          and "dev-environments-prepare.service" in f["okAfter"] and "dev-environments-prepare.service" in f["okWants"]
          and "dev-env-trash-sweep" not in f["text"] and f["type"].get("TimeoutStartSec") == "5min",
          f"retire and prepare run in dev-environments-prepare, not the activation: a oneshot at boot, after the state mounts, each container ordered after it; the trash sweep is left to its timer; a holder that hangs fails it after 5min, into its alert ({ {k: v for k, v in f.items() if k != 'text'} })")
    check("dev-environments-prepare.service" in f["resetAfter"],
          f"dev-env-reset@ is ordered after dev-environments-prepare: a reset started while a switch runs prepare waits for it ({f['resetAfter']})")
    unit = f["resetUnit"].splitlines()
    check("X-RestartIfChanged=false" in unit and not [l for l in unit if l.startswith(("Restart=", "RestartSec="))] and f["resetWantedBy"] == [],
          f"a switch never starts dev-env-reset@ itself: not restarted when changed, so a reset the runner started finishes once instead of being stopped mid-run and run again, no Restart= and nothing wants it ({f['resetWantedBy']}, {[l for l in unit if 'Restart' in l]})")
    made = {r.split()[1] for r in f["tmpfiles"] if r.split()[0] == "d"}
    check(set(f["mounts"]) <= made and f"d {f['stateDir']} 0711 root root -" in f["tmpfiles"],
          f"tmpfiles makes every ReadWritePaths entry of prepare: one missing fails its namespace (226/NAMESPACE) where no mount made it, as in a VM test ({sorted(set(f['mounts']) - made)})")
    # what the script creates belongs to uids only the namespace can remove
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.chmod(tmp, 0o755)
        state = pathlib.Path(tmp, "state")
        try:

            def fresh_state():
                userns("rm", "-rf", str(state))
                (state / "files").mkdir(parents=True)
                return str(state / "files")

            def run(key, **kw):
                text = texts[key]["text"].replace(texts[key]["stateDir"], str(state / "files"))
                return activation_run(text, state, **kw)

            fresh_state()
            rc, tree, err = run("fresh")
            want = {"": None, ".nix-cache": ("700", "1000:100"), "ssh_host_ed25519_key": ("600", None), "known_hosts": ("644", None),
                    "ok": ("700", "0:0"), "ok/home": ("700", "1000:100"), "ok/home/.cache": ("755", "1000:100"), "ok/eval-cache": ("700", "1000:100"),
                    "ok/.id-base": ("644", "0:0")}
            bad = [p for p, w in want.items() if p and (p not in tree or any(x is not None and x != y for x, y in zip(w, tree[p])))]
            check(rc == 0 and not bad, f"a fresh host's prepare exits 0 and leaves each directory with its mode and owner (rc {rc}, wrong {bad}, {err.strip()[-300:]})")
            kh = state / "files" / "known_hosts"
            before = (kh.stat().st_ino, kh.read_text())
            rc2, tree2, err2 = run("fresh")
            check(rc2 == 0 and tree2 == tree, f"a second prepare changes nothing and exits 0 (rc {rc2}, {err2.strip()[-300:]})")
            after = (kh.stat().st_ino, kh.read_text())
            stale = state / "files" / ".known_hosts.Stale1"
            stale.write_text("killed run")
            rc4, tree4, err4 = run("fresh")
            check(rc4 == 0 and not stale.exists() and tree4 == tree,
                  f"a prepare that holds the lock removes a temporary known_hosts a killed run left (rc {rc4}, {stale.exists()}, {err4.strip()[-200:]})")
            check(after[0] != before[0] and after[1] == before[1] and after[1].startswith("environments.box ssh-ed25519 "),
                  f"prepare replaces known_hosts by a rename, never truncating the file another slot's ssh reads ({before} to {after})")
            flocks = re.findall(r"(\S*/bin/flock) ([^\n]*?)\"\$prepareLock\"", texts["fresh"]["text"])
            lock = str(state / "files/.prepare.lock")
            holder = subprocess.Popen([flocks[0][0], lock, "sleep", "3"]) if flocks else None
            deadline = time.monotonic() + 30
            while holder and time.monotonic() < deadline and subprocess.run([flocks[0][0], "-n", lock, "true"]).returncode == 0:
                time.sleep(0.1)
            began = time.monotonic()
            rc2, tree2, err2 = run("fresh") if holder else (None, {}, "")
            waited = time.monotonic() - began
            if holder:
                holder.wait()
            check(holder is not None and all(args == "" for _, args in flocks) and holder.returncode == 0 and waited >= 1.5 and rc2 == 0 and tree2 == tree,
                  f"a prepare waits for one holding its lock, with no timeout to go on without it ({flocks}, waited {waited:.1f} s, rc {rc2}, {err2.strip()[-200:]})")
            # dirs that exist are left as they are: owner, mode and the block their home was made in
            userns("sh", "-c", f"chmod 0750 {state}/files/ok/eval-cache && chown 1001:100 {state}/files/ok/eval-cache && echo 7 > {state}/files/ok/.id-base")
            rc3, tree3, err3 = run("fresh")
            check(rc3 == 0 and tree3.get("ok/eval-cache") == ("750", "1001:100") and (state / "files/ok/.id-base").read_text().strip() == "7",
                  f"prepare leaves an existing eval cache and the home's id-base marker alone (rc {rc3}, {tree3.get('ok/eval-cache')}, {err3.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            (files / ".nix-cache").write_text("in the way")
            rc, tree, err = run("fresh")
            check(rc != 0 and tree.get("ok/home") == ("700", "1000:100") and "known_hosts" in tree,
                  f"a failed step fails the run and the steps after it still run (rc {rc}, {sorted(tree)}, {err.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            victim = pathlib.Path(tmp, "victim")
            victim.mkdir(mode=0o700)
            (files / "ok" / "home").mkdir(parents=True)
            (files / "ok" / "home" / ".cache").symlink_to(victim)
            before = victim.stat()
            rc, tree, err = run("fresh")
            after = victim.stat()
            check(rc == 0 and (before.st_mode, before.st_uid, before.st_gid) == (after.st_mode, after.st_uid, after.st_gid),
                  f"a ~/.cache symlink planted in the home leaves its target's mode and owner alone ({oct(before.st_mode)} to {oct(after.st_mode)}, rc {rc}, {err.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            for n in ("gone", "live", "kept"):
                (files / n / "home").mkdir(parents=True)
                (files / n / "home" / "work").write_text("unpushed")
                (state / "profiles" / n).mkdir(parents=True)
            (files / "link").symlink_to(victim)
            rc, tree, err = run("retired", active=["live"])
            trash = [p for p in tree if p.startswith(".trash/gone-") and p.count("/") == 1]
            check(rc == 0 and "gone" not in tree and len(trash) == 1 and (files / trash[0] / "home/work").read_text() == "unpushed"
                  and "live" in tree and "kept" in tree and (files / "link").is_symlink() and victim.is_dir()
                  and not (state / "profiles" / "gone").exists() and (state / "profiles" / "live").exists(),
                  f"a retired home moves to the trash and its profiles go, unless its container is active; a symlink is left (rc {rc}, {sorted(tree)}, {err.strip()[-200:]})")
            rc2, tree2, err2 = run("retired", active=["live"])
            check(rc2 == 0 and tree2 == tree, f"retiring again changes nothing and exits 0 (rc {rc2}, {err2.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            (files / "gone" / "home").mkdir(parents=True)
            seen = {}
            rc, tree, err = run("retired", held=lambda: seen.update(gone=(files / "gone").is_dir()))
            check(rc == 0 and seen == {"gone": True} and "gone" not in tree and "ok/home" in tree,
                  f"prepare retires a home only once it holds .prepare.lock, so it waits out a reset of a slot (rc {rc}, {seen}, {sorted(tree)}, {err.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            (files / ".trash").mkdir()
            (files / "ok" / "home").mkdir(parents=True)
            (files / "ok" / "home" / "work").write_text("unpushed")
            seen = {}
            rc, tree, err = run("reset", held=lambda: seen.update(home=(files / "ok" / "home" / "work").is_file()))
            trash = [p for p in tree if p.startswith(".trash/ok-") and p.endswith("/home/work")]
            check(rc == 0 and seen == {"home": True} and len(trash) == 1 and "ok/home" in tree and "ok/home/work" not in tree,
                  f"a reset moves the slot's home only once it holds .prepare.lock, so a prepare cannot remake the home between its move and its check (rc {rc}, {seen}, {sorted(tree)}, {err.strip()[-200:]})")

            files = pathlib.Path(fresh_state())
            (files / "idle" / "home").mkdir(parents=True)
            (files / "idle" / "home" / "work").write_text("kept")
            (state / "profiles" / "idle").mkdir(parents=True)
            rc, tree, err = run("paused")
            check(rc == 0 and (files / "idle" / "home" / "work").exists() and (state / "profiles" / "idle").exists() and "idle/eval-cache" in tree,
                  f"a paused instance is not retired: its home and profiles stay and the prepare still makes its directories (rc {rc}, {err.strip()[-200:]})")
        finally:
            userns("rm", "-rf", str(state))


ALERTS = (r'{ onFailure = sys.config.systemd.services."container@ok".onFailure; watch = sys.config.systemd.services ? dev-env-watch;'
          r' unit = sys.config.systemd.units."dev-env-alert@.service".text or null;'
          " script = sys.config.systemd.services.dev-env-watch.script or null; }")


def check_alerts(facts):
    """The units that fail into the alert program, and the watch script run against a fake counter, df and alert program."""
    check(facts.get("onFailure") == {"container": ["dev-env-alert@%n.service"], "egress": ["dev-env-alert@%n.service"]},
          f"a runtime host's container and egress units alert when they fail ({facts.get('onFailure')})")
    off = nix_eval("{ }", ALERTS)
    got = json.loads(off.stdout) if off.returncode == 0 else {}
    check(got.get("onFailure") == [] and got.get("watch") is False, f"with no alert program an instance has no OnFailure and no watch unit ({got})")
    on = nix_eval(ALERT_ON, ALERTS)
    got = json.loads(on.stdout) if on.returncode == 0 else {}
    check(got.get("onFailure") == ["dev-env-alert@%n.service"] and got.get("watch") is True, f"with one, the container unit alerts and the watch unit exists ({got})")
    # %I would unescape the unit name and read dev/env/egress.service
    check(re.search(r"^ExecStart=\S+ %i$", got.get("unit") or "", re.M) is not None, f"the alert unit is handed its instance with %i ({(got.get('unit') or '')[-200:]})")
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        for name, body in (("alert", 'echo "$1" >> "$0.log"; [ ! -e "$0.fail" ]'), ("df", '[ ! -e "$0.broken" ] || exit 1; printf "Avail\nG\n" | sed "s/G/$(cat "$0.free")G/"')):
            (d / name).write_text(f"#!/bin/sh\n{body}\n")
            (d / name).chmod(0o755)
        events = d / "memory.events"
        script = (got.get("script") or "").replace("/alert", str(d / "alert")).replace("/sys/fs/cgroup/environments.slice/memory.events", str(events))
        script = script.replace("/var/lib/dev-environments", str(d / "state"))
        (d / "state").mkdir()
        (d / "sd").mkdir()

        def watch(oom, free, fail=False, broken=False):
            events.write_text(f"low 0\nhigh 0\nmax 0\noom 0\noom_kill {oom}\n")
            (d / "df.free").write_text(str(free))
            for flag, on_ in (("alert.fail", fail), ("df.broken", broken)):
                (d / flag).unlink(missing_ok=True)
                if on_:
                    (d / flag).touch()
            log = d / "alert.log"
            log.unlink(missing_ok=True)
            run = subprocess.run(["bash", "-e", "-c", script], env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "STATE_DIRECTORY": str(d / "sd")}, capture_output=True, text=True)
            return run.returncode, log.read_text().splitlines() if log.exists() else []

        first, second, third = watch(3, 500), watch(3, 500), watch(5, 500)
        check(first == (0, []) and second == (0, []) and third[0] == 0 and len(third[1]) == 1 and "2 process(es)" in third[1][0],
              f"the watch script alerts once when oom_kill rises and not for a counter it has seen ({first}, {second}, {third})")
        lost = watch(9, 500, fail=True)
        retried = watch(9, 500)
        check(lost[0] != 0 and len(lost[1]) == 1 and retried[0] == 0 and len(retried[1]) == 1 and "4 process(es)" in retried[1][0],
              f"a failed send keeps the counter, so the next run sends it again ({lost}, {retried})")
        reset = watch(2, 500)
        check(reset[0] == 0 and len(reset[1]) == 1 and "2 process(es)" in reset[1][0], f"a counter that went down is read from zero ({reset})")
        low = watch(2, 4)
        again = watch(2, 4)
        check(low[0] == 0 and len(low[1]) == 2 and all("G free" in m for m in low[1]) and again == (0, []),
              f"a low disk alerts once an hour for the state directory and /nix ({low}, {again})")
        for marker in (d / "sd").glob("disk-*"):
            marker.unlink()
        failed = watch(2, 4, fail=True)
        check(failed[0] != 0 and len(failed[1]) == 2 and not list((d / "sd").glob("disk-*")),
              f"a failed disk alert does not skip the other directory and is retried ({failed})")
        for marker in (d / "sd").glob("disk-*"):
            marker.unlink()
        broken = watch(2, 4, broken=True)
        check(broken == (0, []), f"a df that fails raises no alert ({broken})")


def check_paused():
    """A paused instance has no container and no unit (a changed container unit that its declaration's removal stops
    fails the switch), and reserves nothing."""
    own = nix_eval(PAUSED, OWN)
    got = json.loads(own.stdout) if own.returncode == 0 else ["eval failed: " + own.stderr.strip()[-200:]]
    check(got == [], f"two paused instances leave the pool-fit assertion satisfied (5 declared, 3 active, 2G each, in 8G) ({got})")
    out = nix_eval(PAUSED, PAUSED_FACTS)
    facts = json.loads(out.stdout) if out.returncode == 0 else {}
    check(facts.get("low") == 3 * 2**31 and facts.get("containers") == ["a", "b", "ok"] and facts.get("units") == []
          and facts.get("declared") == {"ok": True, "a": True, "b": True, "c": False, "d": False},
          f"paused instances have no container, no unit of any kind, and leave the slice's MemoryLow ({facts or out.stderr.strip()[-300:]})")


def check_blocked():
    """blockedNetworks is one nft table of its own unit: loaded in one transaction on start and on reload, destroyed on
    stop, required by every container, guarding every ve-* veth, and absent from the host firewall's scripts."""
    out = nix_eval(BLOCKED_CASE % '[ "192.168.1.0/24" ]', BLOCKED_WHAT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    unit = got.get("unit") or {}
    script = unit.get("script", "")
    unit_name = "dev-environments-firewall.service"
    check(unit.get("reload") == script and unit.get("reloadIfChanged") is True and unit.get("wantedBy") == ["multi-user.target"]
          and unit.get("ExecStop", "").endswith("/bin/nft destroy table inet dev-environments")
          and got.get("container", {}).get("requires") == [unit_name] and unit_name in got.get("container", {}).get("after", []),
          f"the guard reloads with the same ruleset, destroys its table on stop (absent or not), and every container requires it ({got or out.stderr.strip()[-300:]})")
    check("dev-env" not in got.get("fw", "dev-env") and "ve-+" not in script,
          f"the host firewall's start and stop scripts leave the guests' guard alone, and no rule matches every veth ({got.get('fw', '')[:200]})")
    ruleset = script.partition("<<'EOF'\n")[2].partition("\nEOF")[0]
    rules = [l.strip() for l in ruleset.splitlines() if l.strip()]
    check(rules[:3] == ["add table inet dev-environments", "delete table inet dev-environments", "table inet dev-environments {"]
          and "ip daddr 192.168.1.0/24 drop" in rules and rules[-3:] == ["ct state new drop", "}", "}"]
          and [rules[i + 1] for i, l in enumerate(rules) if l.startswith("type filter hook")] == ['iifname != "ve-*" accept'] * 2
          and rules[rules.index("chain forward {") + 3] == "meta nfproto ipv6 drop"
          and rules.index("ip daddr 192.168.1.0/24 drop") == rules.index("chain input {") - 2,
          f"one transaction replaces the table; both chains guard every ve-* veth first, the forward chain drops IPv6 next and the blocked networks last ({rules})")
    more = nix_eval(BLOCKED_MORE, BLOCKED_WHAT)
    more = json.loads(more.stdout) if more.returncode == 0 else {}
    check((more.get("unit") or {}).get("script") == script and script,
          "a new instance is guarded before its container starts: the ruleset names no instance, so adding one changes nothing to reload")
    nft, unshare = shutil.which("nft"), shutil.which("unshare")
    if nft and unshare and ruleset:
        with tempfile.NamedTemporaryFile("w", suffix=".nft") as f:
            f.write(ruleset)
            f.flush()
            res = subprocess.run([unshare, "-rn", nft, "-c", "-f", f.name], capture_output=True, text=True)
        check(res.returncode == 0, f"nft --check accepts the ruleset ({res.stderr.strip()[-300:]})")
    else:
        check(False, f"nft --check accepts the ruleset (nft {nft}, unshare {unshare}, ruleset {len(ruleset)} chars)")
    out = nix_eval(BLOCKED_CASE % "[ ]", BLOCKED_WHAT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("unit", 0) is None and got.get("container", {}).get("requires") == [] and unit_name not in got.get("container", {}).get("after", [unit_name]),
          f"without blockedNetworks there is no guard unit, so its stop deletes the table ({got or out.stderr.strip()[-300:]})")


def check_restart_notice(facts):
    block = facts.get("hook", "").split("[[ $mode == continue ]]; then", 1)[-1].split("\n          else", 1)[0]
    sent, marked = block.find("send "), block.rfind("restart-notice-$label")
    check("systemctl show --property=InvocationID --value container@t.service" in block and '!= "$inv"' in block and 0 < sent < marked,
          f"the restart notice is sent once per start of the container and recorded after the send ({block[:400]})")


CTL = (r'let w = builtins.head (builtins.filter (p: builtins.match ".*-ok" (p.name or "") != null) sys.config.environment.systemPackages); in { drv = w.drvPath; name = w.name; }')
STUB_SSH = ('{ nixpkgs.overlays = [ (_: prev: { openssh = prev.writeShellScriptBin "ssh" \'\'case "$*" in *"systemctl show"*) printf "%s\\n" "$HM_STATE";; esac\'\'; }) ]; }')


def check_hygiene(facts):
    """Each cache and key once, a floor under the free space, a prompt kept as data, a session that needs the home setup."""
    for what, lan in (("subs", "http://192.168."), ("keys", "-store-1:")):
        lists = facts.get(what, {})
        check(lists and all(len(v) == len(set(v)) and sum("cache.nixos.org" in x for x in v) == 1 for v in lists.values())
              and lists.get("host") and lists.get("guest") == lists.get("host") and any(lan in x for x in lists["host"]),
              f"the host's and a guest's {what} list each entry once, cache.nixos.org once, are equal and include the LAN store cache ({lan}) ({lists})")
    dead = {who: sorted(line for line in text.splitlines() if line.startswith(("connect-timeout ", "fallback ")))
            for who, text in facts.get("nixConf", {}).items()}
    check("fallback = true" in dead.get("guest", []) and dead.get("guest") == dead.get("host"),
          f"a guest's nix.conf gives up on a dead store cache as its host's does ({dead})")
    free = facts.get("free", {})
    check(free.get("min", 0) >= 10 * 2**30 and free.get("max", 0) > free.get("min", 0), f"a runtime host collects garbage under a free-space floor ({free})")
    hook = facts.get("hook", "")
    prompt_file = re.search(r'send "\$\(< (/nix/store/\S+-t-prompt)\)"', hook)
    check(prompt_file is not None and pathlib.Path(prompt_file.group(1)).read_text() == PROMPT and "wait || true" not in hook,
          f"the prompt reaches the session script as a file, byte for byte, and a failed wait ends the start ({prompt_file and prompt_file.group(1)})")
    out = nix_eval(STUB_SSH, CTL)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    real = subprocess.run(["nix-store", "--realise", got.get("drv", "")], capture_output=True, text=True)
    exe = pathlib.Path(real.stdout.split()[0]) / "bin" / got.get("name", "") if real.returncode == 0 and got else None
    if exe is None:
        check(False, f"the instance's control script builds with a stub ssh ({out.stderr.strip()[-300:]})")
        return
    for state, code, still in (("LoadState=loaded\nActiveState=active", 0, False), ("LoadState=loaded\nActiveState=failed", 2, False),
                               ("LoadState=not-found\nActiveState=inactive", 0, False), ("LoadState=loaded\nActiveState=activating", 1, True),
                               ("LoadState=loaded\nActiveState=inactive", 1, False)):
        run = subprocess.run([str(exe), "wait"], capture_output=True, text=True, env={**os.environ, "HM_STATE": state, "WORKER_WAIT_TICK": "0"})
        check(run.returncode == code and (code != 2 or "home-manager-" in run.stderr) and (("still activating" in run.stderr) == still),
              f"wait with the home setup {state.splitlines()[-1]} exits {code}{', saying it is still activating' if still else ''} ({run.returncode}, {run.stderr.strip()[-100:]})")
    adj = facts.get("oomAdj", {})
    check(adj.get("daemon") == 500 and adj.get("sshd") is None,
          f"at the pool limit a guest's builds (the nix-daemon's children) are killed before its agent sessions ({adj})")
    gc = facts.get("gcTimer", {})
    check(gc.get("OnBootSec") and gc.get("OnUnitActiveSec") == "15min" and facts.get("gcUnit") == {"before": ["nix-gc.service"], "requiredBy": ["nix-gc.service"]},
          f"the gc-roots unit runs at boot and every 15 min and still runs before nix-gc ({gc}, {facts.get('gcUnit')})")


BOUNDED = ('let u = sys.config.systemd.services."container@ok"; in { burst = u.startLimitBurst; interval = u.startLimitIntervalSec;'
           ' start = u.serviceConfig.TimeoutStartSec or null; stop = u.serviceConfig.TimeoutStopSec or null; }')


def seconds(value):
    """A systemd time span of the forms the units use: 30, "90", "1min", "90s"."""
    m = re.fullmatch(r"(\d+)\s*(s|min)?", str(value))
    return int(m.group(1)) * (60 if m.group(2) == "min" else 1) if m else None


def check_bounded():
    """A container that never gets ready ends its start jobs: the window outlasts the attempts it allows, each a failed start
    (the unit's own start timeout) and the stop that follows it (its stop timeout, systemd's 90 s when unset)."""
    out = nix_eval("{ }", BOUNDED)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    start, stop = seconds(got.get("start")), seconds(got["stop"]) if got.get("stop") is not None else 90
    check(start is not None and stop is not None and got["burst"] == 3 and got["interval"] > got["burst"] * (start + stop),
          f"container@ stops restarting after {got.get('burst')} starts of {start} s (stop {stop} s) each within {got.get('interval')} s ({got or out.stderr.strip()[-300:]})")


# modules/workers/execution-pool.nix on msi without its own slot (without_msi_pool): off (unset, or enable = false
# with a count) it moves no worker unit, no container and no toplevel, and a named worker beside it (msi declares none
# since m1 and m2 were retired: `t` here, with the shutdown notice that prompts it) keeps its Herdr unit; on, its
# 0/1/2 slots are shells beside it that leave its units alone.
POOL_COMPAT = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  lib = flake.inputs.nixpkgs.lib;
  c = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ (%(case)s) ]; }).config;
  dev = c.services.devEnvironments;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  toplevel = %(toplevel)s;
  units = lib.mapAttrs (_: u: u.unit.drvPath) (lib.filterAttrs (n: _: builtins.match "(container@|worker|dev-env).*" n != null) c.systemd.units);
  containers = lib.mapAttrs (_: x: x.path.drvPath or x.path) c.containers;
  instances = builtins.attrNames c.services.devEnvironments.instances;
  declared = builtins.attrNames dev.instances;
  agents = builtins.attrNames (lib.filterAttrs (_: i: i.agent != "none") dev.instances);
  herdr = builtins.filter (lib.hasPrefix "worker-herdr-") (builtins.attrNames c.systemd.services);
  slots = lib.mapAttrs (n: i: {
    inherit (i) agent prompt model credentials telemetry headlessAgents;
    baseUrl = c.containers.${n}.config.environment.variables.ANTHROPIC_BASE_URL or null;
    reserved = i.memory.reserved;
    sockets = builtins.attrNames c.containers.${n}.config.systemd.sockets;
    binds = builtins.attrNames c.containers.${n}.bindMounts;
  }) (lib.filterAttrs (n: _: lib.hasPrefix "pool" n) dev.instances);
  shutdown = c.systemd.services.worker-shutdown-notice.script;
  inventory = builtins.any (p: (p.name or "") == "worker-pool-inventory") c.environment.systemPackages;
}
"""
POOL_ON = "{ homelab.execPool = { enable = true; slots = %d; }; }"
NAMED = '{ services.devEnvironments.instances.t = { }; sam.workers.shutdownNotice = "Mon-Fri 20:40"; }'


def without_msi_pool(case):
    """`case` on msi without its own pool slots and runners (hosts/msi-ms7758/exec-pool.nix): the host these cases
    were written against, so each states its whole pool."""
    return ('{ disabledModules = [ "${(builtins.getFlake (toString %s)).outPath}/hosts/msi-ms7758/exec-pool.nix" ]; '
            'imports = [ (%s) ]; }' % (json.dumps(ROOT), case))



# (name, module, expected message substring) on msi with the pool on; each must fail an assertion
POOL_CASES = [(name, without_msi_pool(case), want) for name, case, want in [
    ("slots above the pool", "{ homelab.execPool = { enable = true; slots = 6; }; }", "their memory.reserved adds up to 12288M, more than pool.memory 10240M"),
    ("a slot's name declared by hand", "{ homelab.execPool = { enable = true; slots = 1; }; services.devEnvironments.instances.pool1 = { }; }", "pool1 is a pool slot's name"),
    ("a slot's name declared in the core", "{ homelab.execPool = { enable = true; slots = 1; }; services.devEnvironments.instances.pool1 = { }; }", "pool1 is a pool slot's name"),
    ("a slot's name retired", '{ homelab.execPool = { enable = true; slots = 1; }; services.devEnvironments.retired = [ "pool1" ]; }', "pool1 is a pool slot's name"),
    ("light agents without light slots", '{ homelab.execPool = { enable = true; slots = 1; agents = [ "claude" ]; light.agents = [ "claude" ]; }; }', "light.agents: needs light.slots > 0"),
    ("pi on a host without the Pi key", '{ homelab.execPool = { enable = true; slots = 1; agents = [ "pi" ]; }; }', "signed with the sops secret llm_gateway_pi_key"),
    ("pi on a host without the key it names", '{ homelab.execPool = { enable = true; slots = 1; agents = [ "pi" ]; }; sam.workers.piGatewayKey = "llm_gateway_pi_lane_key"; }',
     "signed with the sops secret llm_gateway_pi_lane_key (sam.workers.piGatewayKey)"),
    ("another gateway key from the Pi key's file", '{ sam.workers.piGatewayKey = "llm_gateway_pi_lane_key"; }', "must be its own sops file, not"),
]]
# acer (a pi host, the gateway's own) with every agent: one proxy route each, placeholders in the guest, no credential bound
POOL_ALL = r"""
let
  c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.extendModules { modules = [ {
    sam.workers.codexAuthFile = "/home/lukas/.codex/auth.json";
    homelab.execPool.agents = [ "claude" "codex" "pi" ];
  } ]; }).config;
  g = c.containers.pool1.config;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  sockets = builtins.filter (s: builtins.match ".*-egress" s != null) (builtins.attrNames g.systemd.sockets);
  binds = builtins.attrNames c.containers.pool1.bindMounts;
  codexKey = g.environment.variables.CODEX_API_KEY;
  codexUrl = builtins.head (builtins.match ".*(base_url = [^\n]*).*" g.environment.etc."codex/config.toml".text);
  pi = builtins.any (p: (p.pname or "") == "pi-coding-agent") g.home-manager.users.lukas.home.packages;
  creds = c.systemd.services.dev-env-egress.serviceConfig.LoadCredential;
}
"""
POOL_LANE = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.acer-swift.extendModules { modules = [ {
    homelab.execPool.agents = [ "pi" ];
    sam.workers.piGatewayKey = "llm_gateway_pi_lane_key";
    sam.workers.piGatewayKeyFile = %(root)s + "/secrets/claude/llm-cloud.yaml";
    sops.secrets.llm_gateway_pi_lane_key = { sopsFile = %(root)s + "/secrets/claude/llm-cloud.yaml"; };
  } ]; }).config;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  creds = c.systemd.services.dev-env-egress.serviceConfig.LoadCredential;
  site = c.services.devEnvironments.egress.llm-gateway.site { };
  asus = flake.nixosConfigurations.asus-b460m.config.sam.workers.piGatewayKey;
  default = flake.nixosConfigurations.acer-swift.config.sam.workers.piGatewayKey;
}
"""
POOL_TYPED = [(name, without_msi_pool(case), want) for name, case, want in [
    ("negative slots", "{ homelab.execPool = { enable = true; slots = -1; }; }", "is not of type `unsigned integer"),
    ("a slot reserve that is no size", '{ homelab.execPool = { enable = true; slots = 1; slot.memory = "2 GB"; }; }', "is not of type `string matching the pattern"),
]]
POOL_THROW = r"""
let c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.msi-ms7758.extendModules { modules = [ ({ lib, ... }: %(case)s) ]; }).config;
in c.system.build.toplevel.drvPath
"""


def pool_eval(case, toplevel=False):
    case = without_msi_pool("{ imports = [ (%s) (%s) ]; }" % (NAMED, case))
    out = run_eval(POOL_COMPAT % {"root": json.dumps(ROOT), "case": case, "toplevel": "c.system.build.toplevel.drvPath" if toplevel else "null"})
    return json.loads(out.stdout) if out.returncode == 0 else {"error": out.stderr.strip()[-600:]}


def check_pool_compat():
    # a whole msi each, one at a time: five in one process ran a 16G host out of memory
    absent = pool_eval("{ }", True)
    off = pool_eval("{ homelab.execPool = { enable = false; slots = 2; }; }", True)
    check(absent.get("units") and absent.get("toplevel") and absent == off,
          f"homelab.execPool off (unset, or enable = false with slots = 2) moves no worker unit, container or toplevel on msi ({absent.get('error') or [k for k in absent if absent[k] != off.get(k)]})")
    named = ["t"]
    check(absent.get("instances") == absent.get("declared") == absent.get("agents") == named
          and absent.get("herdr") == [f"worker-herdr-{n}" for n in named] and not absent.get("inventory"),
          f"msi's services.devEnvironments.instances are {named}, each one worker-herdr-<name> unit, and no pool inventory ({ {k: absent.get(k) for k in ('instances', 'declared', 'agents', 'herdr', 'inventory')} })")
    for n in range(3):
        on = pool_eval(POOL_ON % n)
        names = [f"pool{i}" for i in range(1, n + 1)]
        slot = {"agent": "none", "prompt": None, "model": None, "credentials": [], "telemetry": False, "reserved": 2 << 30}
        got = {s: {k: v for k, v in d.items() if k in slot} for s, d in on.get("slots", {}).items()}
        check(on.get("failing") == [] and on.get("declared") == sorted(named + names) and on.get("agents") == named and got == {s: slot for s in names},
              f"slots = {n}: {names or 'no slot'} beside {named}, each agent none, no prompt, no credential, no telemetry, 2G reserved, no assertion failing ({on.get('error') or {k: on.get(k) for k in ('failing', 'declared')} | {'slots': got} })")
        # a slot holds the GitHub route alone and no bind of a host secret, credential or user runtime directory; the
        # sshd host key every environment shares and public keys are the binds allowed under host-credentials
        leaks = {s: [x for x in d["sockets"] if x.endswith("-egress") and x != "github-egress"] + [b for b in d["binds"] if b.startswith(("/run/secrets", "/run/user", "/run/credentials", "/var/lib/host-credentials/")) and not b.endswith(("/ssh_host_ed25519_key", ".pub"))]
                 for s, d in on.get("slots", {}).items()}
        check(len(leaks) == n and not any(leaks.values()) and on.get("shutdown") == absent.get("shutdown"),
              f"slots = {n}: no slot has an egress socket but GitHub's or a host secret bind, and the shutdown notice still prompts only {named} ({leaks})")
        units = on.get("units", {})
        mine = {u for u in units if any(u.startswith(p + s) for s in names for p in ("container@", "dev-env-reset@", "worker-", "worker-herdr-"))}
        # the host's shared units list every instance, so a slot moves them; each named worker's own units stay
        shared = {"dev-env-egress.service", "dev-env-records.service", "dev-env-reset@.service", "dev-env-usage.service", "dev-environments-firewall.service", "dev-environments-gcroots.service", "dev-environments-prepare.service"}
        moved = {u for u in units.keys() - mine if units[u] != absent.get("units", {}).get(u)}
        check(moved <= shared and units.keys() - mine == absent.get("units", {}).keys() and len(mine) == 3 * n
              and not any(u.startswith("worker-herdr-pool") for u in mine)
              and {k: v for k, v in on.get("containers", {}).items() if k not in names} == absent.get("containers") and on.get("inventory") == (n > 0),
              f"slots = {n}: a container@, dev-env-reset@ drop-in and worker- unit per slot and no standing worker-herdr- one (the runner opens a turn's pane), the named workers' units and containers unchanged, worker-pool-inventory {'installed' if n else 'absent'} ({sorted(mine)}, moved {sorted(moved)})")
    # agents = [ "claude" ]: the slot gets a named Claude worker's route, the anthropic proxy, and nothing more
    on = pool_eval('{ homelab.execPool = { enable = true; slots = 1; agents = [ "claude" ]; }; }')
    s = on.get("slots", {}).get("pool1", {})
    extra = [x for x in s.get("sockets", []) if x.endswith("-egress")] + [b for b in s.get("binds", []) if b.startswith(("/run/secrets", "/run/user", "/run/credentials", "/run/egress", "/var/lib/host-credentials/")) and not b.endswith(("/ssh_host_ed25519_key", ".pub"))]
    check(on.get("failing") == [] and s.get("agent") == "none" and s.get("credentials") == [] and s.get("headlessAgents") == ["claude"]
          and s.get("baseUrl") == "http://127.0.0.1:4100" and extra == ["anthropic-egress", "github-egress", "otlp-egress", "/run/egress"]
          and on.get("agents") == named and on.get("shutdown") == absent.get("shutdown"),
          f"homelab.execPool.agents = [ \"claude\" ]: pool1 stays agent none with no credential, gets only the anthropic, github and OTLP egress and its ANTHROPIC_BASE_URL, and starts no session ({on.get('error') or on.get('failing') or {**s, 'extra': extra} })")
    out = run_eval(POOL_ALL % {"root": json.dumps(ROOT)})
    a = json.loads(out.stdout) if out.returncode == 0 else {"error": out.stderr.strip()[-600:]}
    # acer's pool1 pushes through the GitHub proxy (check_runner) and holds nothing of the host's
    leaked = [b for b in a.get("binds", []) if b.startswith(("/run/secrets", "/run/user", "/run/credentials", "/var/lib/host-credentials/"))
              and not b.endswith(("/ssh_host_ed25519_key", ".pub"))]
    check(a.get("failing") == [] and a.get("sockets") == ["alertmanager-egress", "anthropic-egress", "github-egress", "llm-gateway-egress", "loki-egress", "openai-egress", "otlp-egress", "prometheus-egress"] and not leaked
          and a.get("codexKey") == "held-by-the-host" and a.get("codexUrl") == 'base_url = "http://127.0.0.1:4103/v1"' and a.get("pi") is True
          and "llm_gateway_pi_key:/run/secrets/llm_gateway_pi_key" in a.get("creds", []) and not any("codex" in c for c in a.get("creds", [])),
          f"homelab.execPool.agents = [ \"claude\" \"codex\" \"pi\" ] on acer: pool1 gets the anthropic, github, openai, llm-gateway and OTLP proxies and the monitoring ones (homelab.execPool.monitoring), Codex and Pi pointed at them with placeholders, the keys only in the proxy's credentials and Codex's login in none ({a.get('error') or {**a, 'leaked': leaked} })")
    out = run_eval(POOL_LANE % {"root": json.dumps(ROOT)})
    a = json.loads(out.stdout) if out.returncode == 0 else {"error": out.stderr.strip()[-600:]}
    check(a.get("failing") == [] and a.get("asus") == "llm_gateway_pi_lane_key" and a.get("default") == "llm_gateway_pi_key"
          and "llm_gateway_pi_lane_key:/run/secrets/llm_gateway_pi_lane_key" in a.get("creds", []) and not any(c.startswith("llm_gateway_pi_key:") for c in a.get("creds", []))
          and "/llm_gateway_pi_lane_key}" in a.get("site", "") and "/llm_gateway_pi_key}" not in a.get("site", ""),
          f"sam.workers.piGatewayKey: asus names the pi-lane key and every other host the Pi key; set, the pi proxy loads and signs with that secret alone ({a.get('error') or a})")
    # POOL_CASES were prefetched; a whole msi per type error, one at a time
    outs = [run_eval(fleet(c[1])) for c in POOL_CASES]
    typed = [subprocess.run(["nix", "eval", "--impure", "--json", "--expr", POOL_THROW % {"root": json.dumps(ROOT), "case": c[1]}], capture_output=True, text=True)
             for c in POOL_TYPED]
    for (name, _, want), out in zip(POOL_CASES, outs):
        failing = json.loads(out.stdout) if out.returncode == 0 else []
        check(any(want in m for m in failing), f"homelab.execPool, {name}: fails \"{want}\" ({failing or out.stderr.strip()[-300:]})")
    for (name, _, want), out in zip(POOL_TYPED, typed):
        check(out.returncode != 0 and want in out.stderr, f"homelab.execPool, {name}: a type error naming \"{want}\" ({out.stderr.strip()[-300:]})")


# the session dock (modules/workers/core.nix sessionDock): each pool slot binds its own .sessions/dock/<name> read-write
# at /session, made root's by dev-environments-prepare; a named worker (`t` on msi, neither host declaring one) binds none
DOCK = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  named = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { services.devEnvironments.instances.t = { }; } ]; }).config;
  of = c: n: {
    dock = c.services.devEnvironments.instances.${n}.sessionDock;
    bind = let b = c.containers.${n}.bindMounts."/session" or null; in
      if b == null then null else { inherit (b) hostPath isReadOnly; };
  };
  host = h: n: let c = flake.nixosConfigurations.${h}.config; in {
    slots = builtins.listToAttrs (builtins.genList (i: { name = "pool${toString (i + 1)}"; value = of c "pool${toString (i + 1)}"; }) n);
    stateDir = c.services.devEnvironments.stateDir;
    activation = c.systemd.services.dev-environments-prepare.script;
  };
in { acer = host "acer-swift" 3; msi = host "msi-ms7758" 4; named = of named "t"; }
"""


DOCK_OPTIONS = ('{ services.devEnvironments = { instances.ok = { sessionDock = true; agent = "none"; prompt = lib.mkForce null; }; '
                'dock = { socket = "/run/s.sock"; agent = "zed"; }; }; }')
DOCK_WHAT = r"""
let
  c = sys.config;
  script = c: (builtins.head (builtins.filter (p: (p.name or "") == "dev-env-ok") c.environment.systemPackages)).text;
  codex = (sys.extendModules { modules = [ { services.devEnvironments.instances.ok.headlessAgents = [ "codex" ]; } ]; }).config;
  parked = (sys.extendModules { modules = [ { services.devEnvironments.parkedSessions = true; } ]; }).config;
in {
  turn = script c;
  native = script codex;
  gcroots = c.systemd.services.dev-environments-gcroots.script;
  parked = parked.systemd.services.dev-environments-gcroots.script;
}
"""


def check_dock_options():
    out = nix_eval(DOCK_OPTIONS, DOCK_WHAT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(out.returncode == 0, f"the standalone core evaluates a dock, with default and explicit headless agents ({out.stderr.strip()[-300:]})")
    if out.returncode == 0:
        with tempfile.TemporaryDirectory() as d:
            for field in ("turn", "native"):
                script = pathlib.Path(d, field)
                script.write_text(got[field])
                for args, agent in (([], "zed"), (["zed"], "zed"), (["claude"], "claude"), (["codex"], "codex"),
                                    (["other"], None), (["codex; exit 0"], None), (["$(printf codex)"], None), ([""], None)):
                    run = subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-c",
                                          'exec() { printf \'%s\\0\' "$@"; }; script=$1; shift; source "$script" "$@"',
                                          "dock-test", str(script), "turn", *args], capture_output=True, text=True)
                    argv = run.stdout.split("\0")[:-1]
                    allowed = agent is not None and (agent != "codex" or field == "native")
                    if allowed:
                        ok = (run.returncode == 0 and argv[:4] == ["-a", agent, "ssh", "-tt"]
                              and argv[4:8] == ["-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30"]
                              and re.fullmatch(r"alice@10[.]233[.][0-9]+[.]2", argv[-2]) is not None
                              and re.fullmatch(r"/nix/store/[^/]+/bin/dtach -a /run/s.sock -E -z -r winch", argv[-1]) is not None)
                    else:
                        reason = "Codex is not configured" if agent == "codex" else "usage:"
                        ok = run.returncode == 2 and not argv and reason in run.stderr
                    check(ok, f"dock {field} turn {args!r}: {'attaches as ' + agent if allowed else 'rejects without exec'} ({run.returncode}, {argv}, {run.stderr.strip()})")
    off = got.get("gcroots", "")
    check('for home in "$s"/dock/*/cur/work; do' in off and "dev-env-sessions/dock/*" in off and "/tree/work" not in off and "k=parked/" not in off
          and 'for home in "$s"/*/tree/work "$s"/dock/*/cur/work; do' in got.get("parked", "")
          and "dev-env-sessions/{parked,dock}/*" in got.get("parked", ""),
          "gcroots roots parked session trees only with parkedSessions, docked ones always")


def check_session_dock():
    out = run_eval(DOCK % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {"error": out.stderr.strip()[-600:]}
    for h, n in (("acer", 3), ("msi", 4)):
        d = got.get(h, {})
        dock = f"{d.get('stateDir')}/.sessions/dock"
        slots = [f"pool{i}" for i in range(1, n + 1)]
        check(d.get("slots") == {s: {"dock": True, "bind": {"hostPath": f"{dock}/{s}", "isReadOnly": False}} for s in slots}
              and 'install -d -m 0711 "$d/.sessions"' in d.get("activation", "")
              and all(f'install -d -m 0755 "$d/.sessions/dock" "$d/.sessions/dock/{s}"' in d.get("activation", "") for s in slots),
              f"{h}: {', '.join(slots)} each bind their own {dock}/<slot> read-write at /session, made 0711/0755 root's by dev-environments-prepare ({got.get('error') or {k: v for k, v in d.items() if k != 'activation'} })")
    check(got.get("named") == {"dock": False, "bind": None}, f"a named worker binds no /session ({got.get('named') or got.get('error')})")


# What a slot can read of its host: every bind of each committed slot (acer's and msi's, both under
# homelab.execPool.slot.privateUsers) and of acer's with it off, beside the stock store, nix db, daemon socket and per-container profile and roots
# binds of nixpkgs' container module. A new bind fails here until it is listed. Its container unit loads no credential,
# and its user has no group of the host user's and no sudo.
SLOT_REACH = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  lib = flake.inputs.nixpkgs.lib;
  c = (flake.nixosConfigurations.%(host)s.extendModules { modules = [ %(case)s ]; }).config;
  dev = c.services.devEnvironments;
  slots = builtins.filter (lib.hasPrefix "pool") (builtins.attrNames dev.instances);
  g = c.containers.pool1.config;
in {
  failing = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  binds = lib.genAttrs slots (n: lib.mapAttrs (_: b: [ b.hostPath b.isReadOnly b.mountPoint ]) c.containers.${n}.bindMounts);
  privateUsers = lib.genAttrs slots (n: c.containers.${n}.privateUsers);
  flags = lib.genAttrs slots (n: { inherit (c.containers.${n}) extraFlags allowedDevices; });
  declaration = c.systemd.services.worker-pool1.unitConfig.X-Declaration;
  units = lib.genAttrs slots (n: builtins.filter (k: lib.hasInfix "Credential" k) (builtins.attrNames c.systemd.services."container@${n}".serviceConfig));
  start = c.systemd.services."container@pool1".serviceConfig.ExecStartPre;
  groups = g.users.users.${dev.user}.extraGroups;
  sudo = g.security.sudo.enable;
  wrappers = builtins.attrNames g.security.wrappers;
  allowed = c.nix.settings.allowed-users;
}
"""


def slot_binds(n, own):
    """The binds a slot `n` is expected to have, its own fetcher cache in either case: `own` (privateUsers) gives it its
    own sshd key and id-maps its read-only binds but that key."""
    s, h, c = "/var/lib/workers", "/home/lukas", "/var/lib/host-credentials"
    ro = lambda p: f"{p}:idmap" if own else p
    return {
        h: [f"{s}/{n}/home", False, h],
        f"{h}/.cache/nix": [f"{s}/{n}/nix-cache", False, f"{h}/.cache/nix"],
        f"{h}/.cache/nix/eval-cache-v6": [f"{s}/{n}/eval-cache", False, f"{h}/.cache/nix/eval-cache-v6"],
        "/run/work-locks": ["/run/work-locks", True, ro("/run/work-locks")],
        f"{c}/ssh_host_ed25519_key": [f"{s}/{n}/ssh_host_ed25519_key" if own else f"{s}/ssh_host_ed25519_key", True, f"{c}/ssh_host_ed25519_key"],
        f"{c}/id_ed25519.pub": [f"{h}/.ssh/id_ed25519.pub", True, ro(f"{c}/id_ed25519.pub")],
        "/run/egress": [f"/run/dev-env-egress/{n}", True, ro("/run/egress")],
        "/session": [f"{s}/.sessions/dock/{n}", False, "/session"],
    }


def check_slot_reach():
    # a whole host each, one at a time
    declarations = []
    for host, case, count, own in (("acer-swift", "{ homelab.execPool.slot.privateUsers = lib.mkForce false; }", 4, False),
                                   ("acer-swift", "{ }", 4, True),
                                   ("msi-ms7758", "{ }", 4, True)):
        out = run_eval(SLOT_REACH % {"root": json.dumps(ROOT), "host": host, "case": case})
        got = json.loads(out.stdout) if out.returncode == 0 else {"error": out.stderr.strip()[-600:]}
        slots = [f"pool{i}" for i in range(1, count + 1)]
        label = f"{host}{' without privateUsers' if case != '{ }' else ''}"
        key = "slot's own" if own else "environments'"
        want = {n: slot_binds(n, own) for n in slots}
        check(got.get("failing") == [] and got.get("binds") == want,
              f"{label}: {', '.join(slots)} each bind only their home, caches, dock, egress sockets, the lock lanes, the "
              f"{key} sshd key and the user's public key: no secret, private key or token "
              f"({got.get('error') or got.get('failing') or {n: {k: v for k, v in b.items() if want.get(n, {}).get(k) != v} for n, b in got.get('binds', {}).items()} })")
        flags = {"extraFlags": ["--private-users-ownership=auto"] if own else [], "allowedDevices": []}
        check(got.get("flags") == {n: flags for n in slots},
              f"{label}: no slot gets a bind or device through extraFlags or allowedDevices ({got.get('flags')})")
        declarations.append(got.get("declaration"))
        blocks = got.get("privateUsers", {})
        check(all(v == ("no" if not own else 1879048192 + 65536 * (1 + int(hashlib.sha256(n.encode()).hexdigest()[:4], 16) % 254)) for n, v in blocks.items())
              and len(blocks) == count and got.get("units") == {n: [] for n in slots},
              f"{label}: {'each slot its own 65536 uids' if own else 'no user namespace'}, and no slot's container unit loads a credential ({blocks}, {got.get('units')})")
        check(got.get("groups") == [] and got.get("sudo") is False and "sudo" not in got.get("wrappers", ["sudo"])
              and "dev-env-fresh-on-toggle" in " ".join(got.get("start", [])),
              f"{label}: the slot user has no group but its own and no sudo, and a home of the other id block is reset at the start ({ {k: got.get(k) for k in ('groups', 'sudo', 'wrappers', 'start')} })")
        if own:
            check(all(f"vu-{n}-1000" in got.get("allowed", []) and str(blocks.get(n, 0) + 1000) in got.get("allowed", []) for n in slots)
                  and "lukas" in got.get("allowed", []),
                  f"{label}: the host daemon allows each slot's mapped user, by name and by bare uid, beside lukas ({got.get('allowed')})")
    # a declaration that moves restarts worker-pool1 and through PartOf its container: a reload would keep the old ids
    check(None not in declarations and declarations[0] != declarations[1],
          "acer: privateUsers moves each slot's declaration unit, so the switch restarts its container, not only reloads it")


# modules/homelab/exec-pool-runner.nix: on acer one runner per slot as the queue's role, its root helper, and a
# polkit rule that lets that role start exactly the helpers and the resets of its slots, and clear those resets' failed
# state; msi's four slots alike, its runner on acer's queue (exec-pool-db-acer-swift checks how it connects).
# The slot claims for its pool agents, the helper hands a step the agent's route, and the reset never waits on an
# attempt's workspace.
RUNNER = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  units = c: builtins.filter (n: builtins.match "exec-pool-(runner|exec).*" n != null) (builtins.attrNames c.systemd.services);
  acer = flake.nixosConfigurations.acer-swift.config;
  msi = flake.nixosConfigurations.msi-ms7758.config;
  r = acer.systemd.services.exec-pool-runner-pool1;
  # a slot's push key: its credentials, host-credential binds beside the sshd host key and public keys every
  # environment binds, its ~/.ssh links, its GitHub proxy's repositories and rewrite, and the helper's git identity
  push = c: n: {
    inherit (c.services.devEnvironments.instances.${n}) credentials;
    repos = c.services.devEnvironments.instances.${n}.egress.github.repos;
    rewrite = c.containers.${n}.config.environment.etc.gitconfig.text or null;
    binds = builtins.filter (b: builtins.match "/var/lib/host-credentials/.*" b != null && builtins.match ".*(/ssh_host_ed25519_key|[.]pub)" b == null) (builtins.attrNames c.containers.${n}.bindMounts);
    links = builtins.filter (r: builtins.match ".*(id_ed25519|gh-hosts).*" r != null) c.containers.${n}.config.systemd.tmpfiles.rules;
    git = c.systemd.services."exec-pool-exec@".environment;
  };
  slots = n: builtins.genList (i: "pool${toString (i + 1)}") n;
  # each slot's capabilities from its host's facts: msi powers off nights and weekends, so it is not always-on
  caps = c: map (n: (builtins.fromJSON c.systemd.services."exec-pool-runner-${n}".environment.EXEC_POOL_SLOT).capabilities) (slots 4);
  # what each start-limit setting a slot's per-turn units and a named worker's container evaluate to
  limits = c: n: let s = c.systemd.services; in {
    slots = map (n: s."container@${n}".unitConfig.StartLimitIntervalSec or null) (slots n);
    resets = map (n: { inherit (c.systemd.units."dev-env-reset@${n}.service") overrideStrategy text; }) (slots n);
    exec = s."exec-pool-exec@".unitConfig.StartLimitIntervalSec or null;
    reset = s."dev-env-reset@".unitConfig.StartLimitIntervalSec or null;
  };
  # neither host declares a named worker: msi with one, `t`
  named = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { services.devEnvironments.instances.t = { }; } ]; }).config.systemd.services."container@t".unitConfig;
in {
  acer = units acer;
  msi = units flake.nixosConfigurations.msi-ms7758.config;
  user = r.serviceConfig.User;
  wanted = r.wantedBy;
  slot = builtins.fromJSON r.environment.EXEC_POOL_SLOT;
  grace = [ r.environment.EXEC_POOL_IDLE_GRACE_SECS r.environment.EXEC_POOL_IDLE_GRACE_BUSY_SECS ];
  execTimeout = acer.systemd.services."exec-pool-exec@".serviceConfig.TimeoutStartSec;
  exec = acer.systemd.services."exec-pool-exec@".serviceConfig.ExecStart;
  env = acer.systemd.services."exec-pool-exec@".environment;
  agentEnv = builtins.fromJSON acer.systemd.services."exec-pool-exec@".environment.EXEC_POOL_AGENT_ENV;
  piActivation = acer.containers.pool1.config.home-manager.users.lukas.home.activation.piGateway.data;
  ghConfig = let hm = acer.containers.pool1.config.home-manager.users.lukas; in { dir = hm.xdg.configHome; text = hm.xdg.configFile."gh/config.yml".text; };
  scratch = acer.services.devEnvironments.instances.pool1.scratch;
  scratches = map (c: map (n: { inherit (c.services.devEnvironments.instances.${n}) scratch scratchChecked; }) (slots 4)) [ acer msi ];
  reset = acer.systemd.services."dev-env-reset@".script;
  resetUnits = map (c: c.systemd.units."dev-env-reset@.service".text) [ acer msi ];
  polkit = acer.security.polkit.extraConfig;
  slot2 = builtins.fromJSON acer.systemd.services.exec-pool-runner-pool2.environment.EXEC_POOL_SLOT;
  msiSlots = map (n: (builtins.fromJSON msi.systemd.services."exec-pool-runner-${n}".environment.EXEC_POOL_SLOT).agents) (slots 4);
  capabilities = { acer = caps acer; msi = caps msi; noMonitoring = caps (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { homelab.execPool.monitoring = flake.inputs.nixpkgs.lib.mkForce false; } ]; }).config; };
  codexSessions = {
    acer = caps (flake.nixosConfigurations.acer-swift.extendModules { modules = [ { homelab.execPool.codexSessions = true; } ]; }).config;
    msiRefused = map (a: a.message) (builtins.filter (a: !a.assertion && builtins.match ".*codexSessions.*" a.message != null) (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { homelab.execPool.codexSessions = true; } ]; }).config.assertions);
  };
  # a runner hostname that cannot be a capability name fails its host's evaluation
  badHost = map (a: a.message) (builtins.filter (a: !a.assertion && builtins.match ".*host-<hostName>.*" a.message != null) (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { networking.hostName = flake.inputs.nixpkgs.lib.mkForce "Msi_MS7758"; } ]; }).config.assertions);
  limits = { acer = limits acer 4; msi = limits msi 4; };
  namedLimit = { inherit (named) StartLimitIntervalSec StartLimitBurst; };
  # acer's light pool4 beside pool3, and the slice that holds both
  light = map (n: { inherit (acer.systemd.services."container@${n}".serviceConfig) CPUWeight MemoryMin; quota = acer.systemd.services."container@${n}".serviceConfig.CPUQuota or null; }) [ "pool3" "pool4" ];
  pool = acer.systemd.slices.environments.sliceConfig.MemoryMax;
  push = builtins.listToAttrs (map (n: { name = "acer-${n}"; value = push acer n; }) (slots 4) ++ map (n: { name = "msi-${n}"; value = push msi n; }) (slots 4));
}
"""


def check_runner():
    out = run_eval(RUNNER % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    acer_slots, msi_slots = [f"pool{i}" for i in range(1, 5)], [f"pool{i}" for i in range(1, 5)]
    rule = json.dumps([u for n in acer_slots for u in (f"exec-pool-exec@{n}.service", f"dev-env-reset@{n}.service")], separators=(",", ":"))
    check(got.get("acer") == ["exec-pool-exec@", "exec-pool-runner-password", *[f"exec-pool-runner-{n}" for n in acer_slots]]
          and got.get("msi") == ["exec-pool-exec@", *[f"exec-pool-runner-{n}" for n in msi_slots]] and got.get("user") == "exec_pool"
          and got.get("wanted") == ["multi-user.target"] and got.get("slot", {}).get("id") == "pool1" and got.get("slot", {}).get("agents") == ["none", "claude", "pi", "codex"]
          and got.get("slot2", {}).get("id") == "pool2" and got.get("slot2", {}).get("agents") == ["none", "claude", "pi", "codex"]
          and got.get("msiSlots") == [["none", "claude"]] * 4
          and got.get("exec", "").endswith("/bin/exec-pool-runner exec %i") and rule in got.get("polkit", "") and 'subject.user == "exec_pool"' in got.get("polkit", ""),
          f"acer runs exec-pool-runner-pool1 to -pool4 as exec_pool with its root helper exec-pool-exec@, and polkit lets exec_pool start only {rule}; acer also sets the role's password, acer's slots offering codex too (dropped at start while no login exists), msi runs the same for its four slots, each claiming for none and claude ({ {k: got.get(k) for k in ('acer', 'msi', 'user', 'slot', 'slot2', 'msiSlots', 'exec')} or out.stderr.strip()[-300:]})")
    caps = got.get("capabilities", {})
    check([sorted(c) for c in caps.get("acer", [])] == [["always-on", "github", "host-acer-swift", "monitoring"]] * 4
          and [sorted(c) for c in caps.get("msi", [])] == [["github", "host-msi-ms7758", "monitoring"]] * 4
          and [sorted(c) for c in caps.get("noMonitoring", [])] == [["github", "host-msi-ms7758"]] * 4
          and len(got.get("badHost", [])) == 1,
          f"each slot offers the capabilities its host's facts give it, which a task's --requires names: github with repos, monitoring with homelab.execPool.monitoring (msi with it off: github alone), always-on on acer and not on msi, which has a power window, and host-<hostName> always, a runner hostname that is no capability name failing evaluation ({caps or out.stderr.strip()[-300:]})")
    codex = got.get("codexSessions", {})
    check([sorted(c) for c in codex.get("acer", [])] == [["always-on", "codex-sessions", "github", "host-acer-swift", "monitoring"]] * 4
          and "codex-sessions" not in {c for s in caps.get("acer", []) for c in s}
          and codex.get("msiRefused") == ["homelab.execPool.codexSessions: needs codex in homelab.execPool.agents."],
          f"homelab.execPool.codexSessions adds codex-sessions, which every Codex session requires, to each slot (off by default, so no slot of acer's takes one), and fails a host whose agents lack codex ({codex or out.stderr.strip()[-300:]})")
    polkit = got.get("polkit", "")
    resets = json.dumps([f"dev-env-reset@{n}.service" for n in acer_slots], separators=(",", ":"))
    check(f'var resets = {resets};' in polkit
          and '(action.lookup("verb") == "reset-failed" && resets.indexOf(action.lookup("unit")) >= 0)' in polkit,
          f"polkit lets exec_pool clear the failed state of its slots' resets only, so a refused reset quarantines the slot without leaving the host degraded ({polkit[-400:]!r})")
    env, agent = got.get("env", {}), got.get("agentEnv", {})
    check(agent.get("ANTHROPIC_BASE_URL") == "http://127.0.0.1:4100" and agent.get("CLAUDE_CODE_OAUTH_TOKEN") == "held-by-the-host"
          and "/etc/profiles/per-user/" in agent.get("PATH", "") and not {"EDITOR", "XDG_CONFIG_HOME"} & set(agent)
          and env.get("EXEC_POOL_SLOT_HOME") == "/var/lib/workers/%i/home" and env.get("EXEC_POOL_GUEST_HOME", "").startswith("/home/")
          and got.get("scratch") == ["attempts", ".cache"] and "--expand-environment=no --wait" in got.get("reset", ""),
          f"the helper hands a step only the slot's egress variables and a PATH to the agent, admits by the host side of the slot home, and the reset trashes ~/attempts and ~/.cache unchecked, its guest scan not expanded by systemd ({agent}, { {k: v for k, v in env.items() if 'HOME' in k} }, {got.get('scratch')})")
    pi_dir = agent.get("PI_CODING_AGENT_DIR")
    check(pi_dir == "/home/lukas/.pi/agent" and f'"{pi_dir}/models.json"' in got.get("piActivation", ""),
          f"a Pi step reads the guest user's Pi config, where the slot's activation writes models.json, not its attempt's empty HOME ({pi_dir}, {got.get('piActivation', '')[-200:]!r})")
    gh_dir, gh = agent.get("GH_CONFIG_DIR"), got.get("ghConfig", {})
    check(agent.get("GH_TOKEN") == "held-by-the-host" and gh_dir == f"{gh.get('dir')}/gh" and gh.get("text", "").startswith("http_unix_socket: /"),
          f"a gh step reads the guest user's gh config, whose socket the slot's proxy signs, not its attempt's empty HOME, where gh would send the placeholder GH_TOKEN to GitHub ({gh_dir}, {gh})")
    herdr = json.loads(env.get("EXEC_POOL_HERDR", "[]"))
    check(env.get("EXEC_POOL_ATTACH") == "/run/current-system/sw/bin/worker-%i turn" and env.get("EXEC_POOL_DTACH", "").endswith("/bin/dtach")
          and herdr[:1] and herdr[0].endswith("/bin/setpriv") and "--reuid=lukas" in herdr and herdr[-1].endswith("/bin/herdr")
          and got.get("grace") == ["120", "60"] and got.get("execTimeout") == "infinity",
          f"a session turn's pane is in the host user's Herdr (herdr run as that user), attached by the slot's `turn` entry point to the agent's dtach terminal; an idle agent pauses 120 s, 60 s while work waits; the helper has no start timeout, a session turn being as long as the owner works in it ({herdr}, {env.get('EXEC_POOL_ATTACH')}, {got.get('grace')}, {got.get('execTimeout')})")
    # the deploy restarts the runners, whose resets race a running agent: that refusal must not fail the unit and so
    # the post-deploy check, while every other refusal or failure still does
    script = got.get("reset", "")
    busy = [l for l in script.splitlines() if "an agent is running" in l]
    exits = re.findall(r"exit (\d+)", script.split("held=$(", 1)[0] + script.split("' bash ", 1)[-1])
    for host, unit in zip(("acer", "msi"), got.get("resetUnits") or ["", ""]):
        success = re.findall(r"^SuccessExitStatus=(.*)$", unit, re.M)
        rundir = re.findall(r"^RuntimeDirectory(?:Preserve)?=(.*)$", unit, re.M)
        check(success == ["75"] and len(busy) == 1 and busy[0].endswith("exit 75; }") and exits.count("75") == 1
              and exits.count("1") >= 5 and set(exits) == {"1", "75"},
              f"{host}: dev-env-reset@ exits 75 when an agent runs, and its unit counts only 75 as success (SuccessExitStatus=75), so that refusal ends it inactive, not failed; its other refusals and a failed reset exit 1 and still fail it ({success}, {busy}, {exits})")
        check(sorted(rundir) == ["dev-env-reset", "true"] and script.splitlines()[:2] == ["n=$1", "trap 'echo $? > /run/dev-env-reset/\"$n\".status' EXIT"],
              f"{host}: dev-env-reset@ writes every exit status to /run/dev-env-reset/<name>.status, which outlives the unloaded inactive unit, for the runner to read ({rundir}, {script.splitlines()[:2]})")
    # a slot's reset restarts its container once per task turn, seconds apart in a session: the reset clears the
    # container's start limit, which still ends a guest that never gets ready
    script = got.get("reset", "")
    cleared = script.find('systemctl reset-failed "container@$n.service"')
    for host, n in (("acer", 4), ("msi", 4)):
        lim = got.get("limits", {}).get(host, {})
        check(lim.get("slots") == ["600"] * n
              and 0 <= cleared < script.find('systemctl start "container@$n.service"')
              and lim.get("exec") == "0" and lim.get("reset") is None
              and lim.get("resets") == [{"overrideStrategy": "asDropin", "text": "[Unit]\nStartLimitIntervalSec=0\n"}] * n,
              f"{host}: each slot's container@ keeps the core's 600 s / 3 starts, which dev-env-reset@ clears before it starts the container; exec-pool-exec@ and each slot's dev-env-reset@ have no start limit, the shared reset template keeps its own ({lim or out.stderr.strip()[-300:]})")
    check(got.get("light") == [{"CPUWeight": 200, "MemoryMin": 2 << 30, "quota": None}, {"CPUWeight": 100, "MemoryMin": 1 << 30, "quota": "200%"}]
          and got.get("pool") == 9 << 30,
          f"acer's pool4 is light: weight 100 against 200, a 1G reserve and a 200% CPUQuota, in a pool raised to 9G ({got.get('light')}, {got.get('pool')})")
    check(got.get("namedLimit") == {"StartLimitIntervalSec": "600", "StartLimitBurst": "3"},
          f"a named worker's container keeps the core's start limit ({got.get('namedLimit') or out.stderr.strip()[-300:]})")
    want = [f"acer-{n}" for n in acer_slots] + [f"msi-{n}" for n in msi_slots]
    check(sorted(got.get("push", {})) == sorted(want), f"every slot of acer and msi is checked for its push key ({sorted(got.get('push', {}))})")
    for host, p in got.get("push", {}).items():
        links, git = p.get("links", []), p.get("git", {})
        # an attempt's HOME has no Home Manager files: the system's git config sends its ssh push URL to the proxy
        held = (p.get("credentials") == [] and p.get("binds") == [] and links == [] and "sammasak/nixos-config" in p.get("repos", [])
                and all(f'insteadOf = "{u}"' in (p.get("rewrite") or "") for u in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")))
        what = "holds no GitHub credential, pushes through the GitHub proxy for its listed repos, rewritten in the system's git config"
        check(held and git.get("EXEC_POOL_GIT_NAME") == "sammasak" and git.get("EXEC_POOL_GIT_EMAIL", "").endswith("@users.noreply.github.com"),
              f"{host} {what}, and its helper commits as the owner's git identity ({ {k: v for k, v in p.items() if k != 'git'} }, { {k: v for k, v in git.items() if 'GIT_' in k} })")

    check_reset_scan(got)


LENOVO = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  lib = flake.inputs.nixpkgs.lib;
  lenovo = flake.nixosConfigurations.lenovo;
  c = lenovo.config;
  s = c.systemd.services;
  failing = m: map (a: a.message) (builtins.filter (a: !a.assertion) (lenovo.extendModules { modules = [ m ]; }).config.assertions);
  worker = builtins.filter (n: (s.${n}.serviceConfig.Slice or "") == "environments.slice") (builtins.attrNames s);
in {
  slots = c.homelab.execPool.slots;
  containers = builtins.filter (n: lib.hasPrefix "pool" n) (builtins.attrNames c.containers);
  privateUsers = c.homelab.execPool.slot.privateUsers;
  queue = c.homelab.execPool.queueListener;
  slice = { inherit (c.systemd.slices.environments.sliceConfig) MemoryMax MemoryLow MemoryHigh MemorySwapMax CPUWeight ManagedOOMMemoryPressure ManagedOOMMemoryPressureLimit; };
  userOom = c.systemd.slices.user.sliceConfig.ManagedOOMMemoryPressureLimit;
  reserves = map (n: { inherit (s."container@${n}".serviceConfig) MemoryLow MemoryMin; }) [ "pool1" "pool2" ];
  outside = builtins.filter (n: builtins.match "(container@pool[0-9]+|dev-env.*|exec-pool-.*|worker-.*|shunt-metrics-guest-.*|nav-metrics-guest@)" n != null && (s.${n}.serviceConfig.Slice or "") != "environments.slice") (builtins.attrNames s);
  worker = map (n: { inherit n; adj = s.${n}.serviceConfig.OOMScoreAdjust or 0; }) worker;
  runner = map (n: { inherit (s."exec-pool-runner-${n}".environment) EXEC_POOL_OFF_TIMER EXEC_POOL_OPEN_TIMER EXEC_POOL_CLAIM_SECS EXEC_POOL_DRAIN_SECS; caps = (builtins.fromJSON s."exec-pool-runner-${n}".environment.EXEC_POOL_SLOT).capabilities; }) [ "pool1" "pool2" ];
  timers = lib.mapAttrs (_: t: { inherit (t.timerConfig) OnCalendar; inherit (t) wantedBy; }) { inherit (c.systemd.timers) exec-pool-claims-open exec-pool-claims-close; };
  protected = map (n: { inherit (s.${n}.serviceConfig) OOMScoreAdjust MemoryMin; }) [ "adguardhome" "sshd" ];
  blocked = c.services.devEnvironments.blockedNetworks;
  trusted = c.nix.settings.trusted-users;
  stray = failing { systemd.services.stray = { serviceConfig.Slice = "environments.slice"; script = "true"; }; };
  sameHours = failing { homelab.execPool.claimWindow.end = lib.mkForce "21:00"; };
  powered = map (a: a.message) (builtins.filter (a: !a.assertion) (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { homelab.execPool.claimWindow = { start = "21:00"; end = "08:30"; }; } ]; }).config.assertions);
}
"""


def check_lenovo_pool():
    out = run_eval(LENOVO % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    worker = {w["n"]: w["adj"] for w in got.get("worker", [])}
    check(got.get("slots") == 2 and got.get("containers") == ["pool1", "pool2"] and got.get("privateUsers") is True
          and got.get("queue") == "exec-pool-db" and "lukas" in got.get("trusted", []),
          f"lenovo lends two slots, each in its own uids so the trusted lukas is no slot's user, claiming from acer's queue ({ {k: got.get(k) for k in ('slots', 'containers', 'privateUsers', 'queue')} or out.stderr.strip()[-600:]})")
    check(got.get("slice") == {"MemoryMax": 10 << 30, "MemoryLow": 0, "MemoryHigh": 9 << 30, "MemorySwapMax": (10 << 30) // 4, "CPUWeight": 50,
                               "ManagedOOMMemoryPressure": "kill", "ManagedOOMMemoryPressureLimit": "40%"}
          and got.get("userOom") == "80%" and got.get("reserves") == [{"MemoryLow": 0, "MemoryMin": 0}] * 2
          and {"container@pool1", "container@pool2", "exec-pool-runner-pool1", "exec-pool-runner-pool2", "exec-pool-exec@", "dev-env-egress",
               "exec-pool-push-filter", "dev-environments-trash", "dev-environments-gcroots", "dev-env-sessions-metrics"} <= set(worker)
          and worker and all(a == 500 for a in worker.values()) and got.get("outside") == [],
          f"lenovo's whole worker tree, by services.devEnvironments.pool.expendable, runs in environments.slice at OOM score 500: 10G max, 9G high, 2.5G swap, half the default CPU weight, no reserve, and oomd kills there at 40 % pressure, before user.slice's 80 % ({got.get('slice')}, {got.get('userOom')}, {got.get('reserves')}, outside {got.get('outside')}, {worker})")
    want = {"EXEC_POOL_OFF_TIMER": "exec-pool-claims-close.timer", "EXEC_POOL_OPEN_TIMER": "exec-pool-claims-open.timer",
            "EXEC_POOL_CLAIM_SECS": "900", "EXEC_POOL_DRAIN_SECS": "600"}
    runners = got.get("runner", [])
    check(len(runners) == 2 and all({k: r.get(k) for k in want} == want and "host-lenovo-21cb001pmx" in r.get("caps", []) for r in runners)
          and got.get("timers") == {"exec-pool-claims-open": {"OnCalendar": "*-*-* 21:00:00", "wantedBy": ["timers.target"]},
                                    "exec-pool-claims-close": {"OnCalendar": "*-*-* 08:30:00", "wantedBy": ["timers.target"]}},
          f"lenovo's runners claim between 21:00 and 08:30 only, drained 600 s before the close, offering host-lenovo-21cb001pmx ({runners}, {got.get('timers')})")
    check(got.get("protected") == [{"OOMScoreAdjust": -900, "MemoryMin": "256M"}, {"OOMScoreAdjust": -900, "MemoryMin": "64M"}],
          f"lenovo's AdGuard and sshd keep a floor and are the kernel's last choice ({got.get('protected')})")
    check("100.64.0.0/10" in got.get("blocked", []) and "192.168.0.0/16" in got.get("blocked", []),
          f"lenovo's slots reach neither the LAN nor the tailnet lenovo routes ({got.get('blocked')})")
    check(any("stray runs in an expendable slice" in m for m in got.get("stray", []))
          and any("claimWindow: start and end are the same time" in m for m in got.get("sameHours", []))
          and any("claimWindow: this host has a power window" in m for m in got.get("powered", [])),
          f"a unit in the expendable slice at the default OOM score, a window that opens as it closes, and a window on a host with a power window fail evaluation ({got.get('stray')}, {got.get('sameHours')}, {got.get('powered')})")


def plant(path, state):
    """A clone at path: unpushed (a commit on no remote and a stash), dirty (an untracked file) or pushed (clean)."""
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]
    path.parent.mkdir(parents=True, exist_ok=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(path.parent), "GIT_CONFIG_NOSYSTEM": "1"}
    run = lambda *a: subprocess.run([*git, *a], check=True, capture_output=True, env=env)
    if state == "pushed":
        origin = path.parent / (path.name + ".origin")
        run("init", "-q", "--bare", origin)
        run("clone", "-q", origin, path)
        run("-C", path, "commit", "-q", "--allow-empty", "-m", "a")
        run("-C", path, "push", "-q", "origin", "HEAD")
        return
    path.mkdir(exist_ok=True)
    run("init", "-q", path)
    (path / "f").write_text("a\n")
    if state == "dirty":
        return
    run("-C", path, "add", "f")
    run("-C", path, "commit", "-q", "-m", "a")
    (path / "f").write_text("b\n")
    run("-C", path, "stash", "-q")


def unpushed(r):
    return [f"{r}: commits on no remote", f"{r}: a stash"]


SCAN_SHAPES = [
    ("empty home", lambda h, o: None, []),
    ("unpushed repo only in ~/.cache", lambda h, o: plant(h / ".cache/r", "unpushed"), []),
    ("unpushed repo in a work dir", lambda h, o: plant(h / "work/r", "unpushed"), unpushed("./work/r")),
    ("unpushed repos in both", lambda h, o: (plant(h / ".cache/r", "unpushed"), plant(h / "work/r", "unpushed")), unpushed("./work/r")),
    ("uv's checkout, ~/.cache/uv/sdists-v10", lambda h, o: plant(h / ".cache/uv/sdists-v10", "unpushed"), []),
    ("~/.cache itself a repo", lambda h, o: plant(h / ".cache", "unpushed"), []),
    ("a nested .cache in a work dir", lambda h, o: plant(h / "work/p/.cache/r", "unpushed"), unpushed("./work/p/.cache/r")),
    ("~/.cachex, a name ~/.cache prefixes", lambda h, o: plant(h / ".cachex/r", "unpushed"), unpushed("./.cachex/r")),
    ("dirty repo in ~/.cache", lambda h, o: plant(h / ".cache/d", "dirty"), []),
    ("dirty repo in a work dir", lambda h, o: plant(h / "work/d", "dirty"), ["./work/d: uncommitted changes or an unreadable repository"]),
    ("pushed clean clone in a work dir", lambda h, o: plant(h / "work/c", "pushed"), []),
    ("~/.cache a link to a dir holding a repo", lambda h, o: (plant(o / "r", "unpushed"), (h / ".cache").symlink_to(o)), []),
    ("a work link into ~/.cache's repo", lambda h, o: (plant(h / ".cache/r", "unpushed"), (h / "work").mkdir(), (h / "work/r").symlink_to(h / ".cache/r")), []),
    ("unreadable dir under ~/.cache", lambda h, o: ((h / ".cache/locked").mkdir(parents=True), (h / ".cache/locked").chmod(0)), []),
    ("unreadable dir in a work dir", lambda h, o: ((h / "work/locked").mkdir(parents=True), (h / "work/locked").chmod(0)), ["paths under the home cannot be read"]),
    ("unpushed repo in ~/attempts", lambda h, o: plant(h / "attempts/x/work", "unpushed"), []),
    ("unpushed repo under ~/.cache/uv", lambda h, o: plant(h / ".cache/uv/r", "unpushed"), []),
    ("unpushed repo under ~/.cache/wt", lambda h, o: plant(h / ".cache/wt/r", "unpushed"), unpushed("./.cache/wt/r")),
    ("dirty repo under ~/.cache/wt", lambda h, o: plant(h / ".cache/wt/d", "dirty"), ["./.cache/wt/d: uncommitted changes or an unreadable repository"]),
    ("~/.cache/wt itself a repo", lambda h, o: plant(h / ".cache/wt", "unpushed"), unpushed("./.cache/wt")),
    ("~/.cache/wtx, a name ~/.cache/wt prefixes", lambda h, o: plant(h / ".cache/wtx/r", "unpushed"), []),
    ("~/.cache/wt a link to a dir holding a repo", lambda h, o: (plant(o / "r", "unpushed"), (h / ".cache").mkdir(), (h / ".cache/wt").symlink_to(o)), []),
    ("~/.cache a link to a dir whose wt holds a repo", lambda h, o: (plant(o / "wt/r", "unpushed"), (h / ".cache").symlink_to(o)), unpushed("./.cache/wt/r")),
    ("unreadable dir under ~/.cache/wt", lambda h, o: ((h / ".cache/wt/locked").mkdir(parents=True), (h / ".cache/wt/locked").chmod(0)), ["paths under the home cannot be read"]),
]
LOCKED = (".cache/locked", ".cache/wt/locked", "work/locked")


def check_reset_scan(got):
    """Runs dev-env-reset@'s guest scan, as the unit carries it, on each planted home with a slot's scratch dirs."""
    scratches, script = got.get("scratches", []), got.get("reset", "")
    want = {"scratch": ["attempts", ".cache"], "scratchChecked": [".cache/wt"]}
    check(scratches == [[want] * 4] * 2,
          f"every slot of acer and msi skips ~/attempts and ~/.cache but ~/.cache/wt in its reset's unpushed-work scan ({scratches})")
    line = re.search(r"^\s*pool1\) scratch=\((.*?)\)(?: checked=\((.*?)\))? ;;$", script, re.M)
    lists = line and {"scratch": shlex.split(line[1]), "scratchChecked": shlex.split(line[2] or "")}
    check(lists == want, f"dev-env-reset@ hands pool1's scan its scratch and checked paths ({line and line[0]})")
    m = re.search(r"/bin/bash -c '(.*?)' bash \"\$\{scratch\[@\]\}\" -- \"\$\{checked\[@\]\}\"", script, re.S)
    tools = {t: shutil.which(t) for t in ("git", "find")}
    if not m or not lists or None in tools.values():
        check(False, f"the reset's guest scan is found in dev-env-reset@'s script, and git and find on PATH ({bool(m)}, {tools})")
        return
    body = re.sub(r"/nix/store/[^/' ]+/bin/(git|find)", lambda t: tools[t[1]], m[1])
    for shape, setup, want in SCAN_SHAPES:
        if "unreadable" in shape and os.geteuid() == 0:
            print(f"SKIP: {shape}: root reads a mode 000 directory")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            h, o = pathlib.Path(tmp, "home"), pathlib.Path(tmp, "out")
            h.mkdir(), o.mkdir()
            setup(h, o)
            out = subprocess.run(["bash", "-c", body, "bash", *lists["scratch"], "--", *lists["scratchChecked"]], cwd=h, capture_output=True, text=True,
                                 env={"PATH": os.environ["PATH"], "HOME": str(h), "GIT_CONFIG_NOSYSTEM": "1"})
            for d in (h / p for p in LOCKED):
                if d.exists():
                    d.chmod(0o700)
        got_lines = sorted(out.stdout.splitlines())
        check(out.returncode == 0 and got_lines == sorted(want),
              f"reset scan, {shape}: {'proceeds' if not want else 'refuses with ' + '; '.join(want)} ({got_lines}, rc {out.returncode}, {out.stderr.strip()[-200:]!r})")


# modules/workers/execution-pool.nix: a slot's devenv wrapper refuses the tasks that need more than a light slot's
# reserve at once, in one line and exit 77, whatever locks its caller holds; a full slot and other tasks pass through.
SLOT_DEVENV = r"""
let
  acer = (builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.config;
  wrapper = n: builtins.unsafeDiscardStringContext (builtins.head (builtins.filter (p: (p.name or "") == "devenv" && p ? text) acer.containers.${n}.config.environment.systemPackages)).text;
in { pool3 = wrapper "pool3"; pool4 = wrapper "pool4"; }
"""


def check_slot_devenv():
    out = run_eval(SLOT_DEVENV % {"root": json.dumps(ROOT)})
    texts = json.loads(out.stdout) if out.returncode == 0 else {}
    check(set(texts) == {"pool3", "pool4"}, f"acer's pool3 and pool4 each have a devenv wrapper ({sorted(texts) or out.stderr.strip()[-300:]})")
    if set(texts) != {"pool3", "pool4"}:
        return
    with tempfile.TemporaryDirectory() as t:
        stub = pathlib.Path(t) / "devenv"
        stub.write_text('#!/bin/sh\necho "ran: $*"\n')
        stub.chmod(0o755)

        def run(slot, *args):
            script = pathlib.Path(t) / slot
            script.write_text(re.sub(r"/nix/store/[a-z0-9]{32}-devenv-[^/\s]*/bin/devenv", str(stub), texts[slot]))
            r = subprocess.run(["bash", str(script), *args], capture_output=True, text=True,
                               env={**os.environ, "WORK_LOCKS_HELD": "1"})
            return r.returncode, r.stdout.strip(), r.stderr.strip()

        for args in (["tasks", "run", "nixos:seventh-host-test"], ["shell", "--", "devenv", "tasks", "run", "nixos:qa"],
                     ["tasks", "run", "nixos:fmt-check", "nixos:seventh-host-test"],
                     ["tasks", "--verbose", "run", "--mode", "all", "nixos:qa"]):
            rc, so, se = run("pool4", *args)
            task = args[-1]
            check(rc == 77 and so == "" and len(se.splitlines()) == 1 and f"{task} refused in pool4, a light slot reserving 1G" in se
                  and "needs " in se and "full slot (2G reserved)" in se and "scheduled gate" in se,
                  f"light pool4: `devenv {' '.join(args)}` is refused at once with exit 77 and one line naming the task, the slot's reserve, the need and where to run it instead ({rc}, {so!r}, {se!r})")
        for slot, args in (("pool4", ["tasks", "run", "nixos:fmt-check"]), ("pool4", ["shell", "--", "grep", "nixos:qa"]),
                           ("pool3", ["tasks", "run", "nixos:seventh-host-test"]), ("pool3", ["tasks", "run", "nixos:qa"])):
            rc, so, se = run(slot, *args)
            check(rc == 0 and so == f"ran: {' '.join(args)}" and "refused" not in se,
                  f"{slot}: `devenv {' '.join(args)}` is not refused and runs devenv as given ({rc}, {so!r}, {se!r})")


def check_nested(facts):
    managed = json.loads(facts["managed"]) if facts.get("managed") else {}
    conf = facts.get("containers", "")
    check(re.fullmatch(r"/nix/store/[^/]+-bwrap-subset-proc/bin/bwrap-subset-proc", managed.get("sandbox", {}).get("bwrapPath", "")) is not None
          and "enabled" not in managed.get("sandbox", {}),
          f"a guest's managed Claude settings point bwrapPath at the wrapper and leave the sandbox switch alone ({facts.get('managed')})")
    check('runtime = "crun"' in conf and re.search(r'^crun = \["/nix/store/[^/]+-crun-subset-pid/bin/crun-subset-pid"\]$', conf, re.M)
          and 'cgroup_manager = "cgroupfs"' in conf and 'events_logger = "file"' in conf,
          f"a guest's containers.conf keeps the runtime named crun, points it at the wrapper, cgroupfs and file events ({conf})")
    check('driver = "vfs"' in facts.get("storage", ""), "a guest's podman storage is vfs")
    check(facts.get("hostUntouched") is True, "the host itself gets neither the managed Claude settings nor podman")


# the guest's own PreToolUse Bash hooks, realised: the no-verify guard is run against commands
GUARD = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { services.devEnvironments.instances.t = { }; } ]; }).config;
  hooks = builtins.concatMap (e: e.hooks) c.containers.t.config.home-manager.users.lukas.programs.claude-code.settings.hooks.PreToolUse;
in flake.nixosConfigurations.msi-ms7758.pkgs.writeText "guest-pretooluse" (builtins.concatStringsSep "\n" (map (h: h.command) hooks))
"""


def check_no_verify():
    out = subprocess.run(["nix", "build", "--impure", "--no-link", "--print-out-paths", "--expr", GUARD % {"root": json.dumps(ROOT)}],
                         capture_output=True, text=True)
    cmds = pathlib.Path(out.stdout.strip()).read_text().splitlines() if out.returncode == 0 else []
    guard = next((c for c in cmds if c.endswith("/bin/no-verify-guard")), None)
    check(guard is not None and any(c.endswith("/hooks/validate-bash.sh") for c in cmds),
          f"a guest's PreToolUse Bash hooks run validate-bash and the no-verify guard ({cmds or out.stderr.strip()[-300:]})")
    if guard is None:
        return
    cases = {"git push --no-verify origin x": 2, "git -C repo push origin HEAD --no-verify": 2, "git -c core.hooksPath=/dev/null push": 2,
             "cd r && git push --no-verify": 2, "git push origin x": 0, 'git commit -m "skip with --no-verify"': 0,
             "git commit --no-verify -m x": 0}
    got = {c: subprocess.run([guard], input=json.dumps({"tool_input": {"command": c}}), capture_output=True, text=True).returncode for c in cases}
    check(got == cases, f"the guard denies (exit 2) a push that skips the pre-push gate, and nothing else ({got})")


# the start check run for real against marker files: the block an instance's dirs were made in must be its own
IDCHECK_BUILD = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  c = (flake.nixosConfigurations.msi-ms7758.extendModules { modules = [ { services.devEnvironments.instances.t.rootInGuest = true; } ]; }).config;
in flake.nixosConfigurations.msi-ms7758.pkgs.writeText "pre" (builtins.concatStringsSep "\n" c.systemd.services."container@t".serviceConfig.ExecStartPre)
"""


def host_network_expr():
    return ('let b = (builtins.getFlake %s).nixosConfigurations.acer-swift; f = i: (b.extendModules { modules = [ ({ lib, ... }: { services.devEnvironments.instances = lib.mkForce i; }) ]; }).config; '
            'g = c: map (n: c.environment.etc.${n}.source.outPath) [ "NetworkManager/NetworkManager.conf" "sysctl.d/60-nixos.conf" "modules-load.d/nixos.conf" ] ++ [ c.systemd.units."NetworkManager.service".unit.outPath ]; in [ (g (f { })) (g (f { x = { }; })) ]' % nix_string(ROOT))


def check_host_network():
    """The runtime-host's NetworkManager.conf (the restart trigger of NetworkManager.service, whose restart drops wifi), sysctl
    and modules-load, and that unit, are the same with no environment and with one."""
    out = run_eval(host_network_expr())
    zero, one = json.loads(out.stdout) if out.returncode == 0 else ([0], [1])
    check(zero == one, f"a runtime-host's NetworkManager.conf, sysctl, modules-load and NetworkManager.service do not depend on any environment existing ({out.stderr.strip()[-300:] or zero})")


def check_id_check():
    out = subprocess.run(["nix", "build", "--impure", "--no-link", "--print-out-paths", "--expr", IDCHECK_BUILD % {"root": json.dumps(ROOT)}],
                         capture_output=True, text=True)
    pre = pathlib.Path(out.stdout.strip()).read_text() if out.returncode == 0 else ""
    exe = next((w for w in pre.split() if w.endswith("-dev-env-id-check")), None)
    if exe is None:
        check(False, f"the id check is in the container's ExecStartPre ({pre or out.stderr.strip()[-300:]})")
        return
    base = "1885143040"
    with tempfile.TemporaryDirectory() as t:
        def run(marker, want):
            d = pathlib.Path(t, f"{marker}-{want}")
            (d / "home").mkdir(parents=True)
            if marker is not None:
                (d / ".id-base").write_text(marker + "\n")
            return subprocess.run([exe, str(d), want], capture_output=True, text=True)
        cases = {"match": run(base, base), "mismatch": run("0", base), "plain, no marker": run(None, "0"), "plain, empty marker": run("", "0"),
                 "rootInGuest, home without marker": run(None, base), "plain on a rootInGuest home": run(base, "0")}
    got = {k: r.returncode for k, r in cases.items()}
    msg = all("rootInGuest was toggled on an existing environment; retire it (or declare it under a new name)" in cases[k].stderr
              for k in ("mismatch", "rootInGuest, home without marker", "plain on a rootInGuest home"))
    check(got == {"match": 0, "mismatch": 1, "plain, no marker": 0, "plain, empty marker": 0, "rootInGuest, home without marker": 1, "plain on a rootInGuest home": 1} and msg,
          f"a container starts only on dirs made in its own id block, and otherwise says to retire or rename it ({got})")


def check_scripts():
    """Runs both wrappers against stubs that print their argv."""
    out = run_eval(SCRIPTS % {"root": json.dumps(ROOT)})
    if out.returncode != 0:
        check(False, f"the wrapper scripts evaluate ({out.stderr.strip()[-300:]})")
        return
    drvs = json.loads(out.stdout)
    exe = {}
    for name, drv in drvs.items():
        real = subprocess.run(["nix-store", "--realise", drv], capture_output=True, text=True)
        exe[name] = pathlib.Path(real.stdout.split()[0]) / "bin" / ("bwrap-subset-proc" if name == "bwrap" else "crun-subset-pid") if real.returncode == 0 else None
    check(all(exe.values()), "both wrapper scripts build (shellcheck included)")
    if not all(exe.values()):
        return

    def argv(script, *args):
        run = subprocess.run([str(script), *args], capture_output=True, text=True)
        lines = run.stdout.splitlines()
        argv.env = lines.pop()[len("env:"):] if lines else ""
        return run.returncode, lines, run.stderr

    rc, got, _ = argv(exe["bwrap"], "--unshare-user", "--cap-drop", "ALL", "--proc", "/proc", "--dev", "/dev", "--", "make", "-j2")
    inner = got.index("--") if "--" in got else -1
    check(rc == 0 and got[:3] == ["--unshare-user", "--cap-drop", "ALL"] and got[3:5] == ["--uid", "0"] and "--proc" not in got
          and got[-2:] == ["make", "-j2"] and got[inner + 2:inner + 4] == ["-p", "-c"] and "subset=pid" in got[inner + 4]
          and "--no-new-privs" in got[inner + 4] and got[inner + 5] == "bash",
          f"bwrap-subset-proc rewrites Claude's shape: mapped root, the host /proc bound, a bash -p mount step before the command ({got})")
    remount = pathlib.Path(argv.env).read_text() if argv.env else ""
    check("subset=pid" in remount and "/proc/self/stat" in remount,
          f"the rewritten command's bash is given a BASH_ENV that remounts subset=pid for its own pid namespace ({argv.env})")
    rc, got, _ = argv(exe["bwrap"], "--unshare-user", "--proc", "/proc", "--dev", "/dev")
    check(rc == 0 and got == ["--unshare-user", "--proc", "/proc", "--dev", "/dev"] and argv.env == "",
          f"no separator after --proc: passed through unchanged, no BASH_ENV ({got})")
    rc, got, _ = argv(exe["bwrap"], "--proc", "/proc", "--", "tool", "--", "z", "--proc", "/proc")
    check(rc == 0 and got[-5:] == ["tool", "--", "z", "--proc", "/proc"] and got.count("--") == 2,
          f"a -- inside the command's own arguments is left alone ({got})")
    rc, got, _ = argv(exe["bwrap"], "--version")
    check(rc == 0 and got == ["--version"], f"bwrap-subset-proc passes other invocations through ({got})")

    with tempfile.TemporaryDirectory() as bundle:
        cfg = pathlib.Path(bundle, "config.json")
        cfg.write_text(json.dumps({"mounts": [{"destination": "/dev", "type": "tmpfs", "options": ["nosuid"]},
                                              {"destination": "/proc", "type": "proc", "options": ["nosuid", "noexec"]}]}))
        rc, got, _ = argv(exe["crun"], "--root", "/run/x", "--bundle", bundle, "create", "id")
        argv(exe["crun"], "run", "-b", bundle, "id")
        opts = {m["destination"]: m["options"] for m in json.loads(cfg.read_text())["mounts"]}
        check(rc == 0 and got == ["--root", "/run/x", "--bundle", bundle, "create", "id"] and opts["/proc"].count("subset=pid") == 1
              and opts["/dev"] == ["nosuid"], f"crun-subset-pid adds subset=pid to the /proc mount once, however often it runs ({opts}, {got})")
        before = cfg.read_text()
        argv(exe["crun"], "delete", "--bundle", bundle, "id")
        check(cfg.read_text() == before, "crun-subset-pid leaves the bundle alone for other subcommands")
        rc, _, err = argv(exe["crun"], "create", "--bundle", bundle + "/missing", "id")
        check(rc == 1 and "cannot add subset=pid" in err, f"crun-subset-pid refuses a bundle it cannot rewrite ({rc}, {err.strip()})")


BLOCKED_CASE = '{ services.devEnvironments.blockedNetworks = %s; services.devEnvironments.instances.idle.paused = true; }'
BLOCKED_MORE = '{ services.devEnvironments.blockedNetworks = [ "192.168.1.0/24" ]; services.devEnvironments.instances = { idle.paused = true; extra = { }; }; }'
BLOCKED_WHAT = ('let u = sys.config.systemd.services; f = u.dev-environments-firewall or null; in { '
                'unit = if f == null then null else { inherit (f) script reload reloadIfChanged wantedBy; inherit (f.serviceConfig) ExecStop; }; '
                'container = { inherit (u."container@ok") requires after; }; '
                'fw = sys.config.networking.firewall.extraCommands + sys.config.networking.firewall.extraStopCommands; }')


# modules/homelab/postgresql.nix's clients on acer: lukas reaches exec_pool as exec_pool_submit through its peer map
# alone, the role owns no database, no other rule admits anyone, and the migration that grants to it waits for its role.
SUBMITTER = r"""
let
  acer = (builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.config;
  pg = acer.services.postgresql;
in {
  hba = builtins.filter (l: l != "") (builtins.split "\n" pg.authentication);
  ident = builtins.filter (l: l != "") (builtins.split "\n" pg.identMap);
  users = map (u: { inherit (u) name; own = u.ensureDBOwnership; }) pg.ensureUsers;
  failed = map (a: a.message) (builtins.filter (a: !a.assertion) acer.assertions);
  cli = builtins.any (p: p.pname or "" == "exec-pool") acer.environment.systemPackages;
  migrate = acer.systemd.services.exec-pool-migrate.after;
}
"""


def check_submitter():
    out = run_eval(SUBMITTER % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    hba = [l for l in got.get("hba", []) if isinstance(l, str)]
    ident = [l for l in got.get("ident", []) if isinstance(l, str)]
    # its TCP rules are msi's and lenovo's runners', held by exec-pool-db-check
    check([l for l in hba if not l.startswith("host ")] == ["local all postgres peer", "local exec_pool exec_pool peer", "local authentik authentik peer",
                  "local exec_pool exec_pool_shipper peer map=exec_pool_shipper",
                  "local exec_pool exec_pool_submit peer map=exec_pool_submit"]
          and [l.split()[2] for l in hba if l.startswith("host ")] == ["exec_pool_runner"] * (3 if asus_committed_on() else 2)
          and "postgresql-setup.service" in got.get("migrate", [])
          and ident == ["exec_pool_shipper exec-pool-shipper exec_pool_shipper", "exec_pool_submit lukas exec_pool_submit"]
          and {"name": "exec_pool_submit", "own": False} in got.get("users", []) and got.get("failed") == [] and got.get("cli") is True,
          f"acer admits lukas to exec_pool as exec_pool_submit by peer map only, the role owns nothing, and exec-pool is installed ({ {k: got.get(k) for k in ('ident', 'users', 'failed', 'cli', 'migrate')} if got else out.stderr.strip()[-300:]}, {hba})")



LEGACY_SESSIONS = r"""
let a = (builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift; u = a.config.systemd.units;
in a.pkgs.linkFarm "legacy" [
  { name = "gc"; path = u."exec-pool-legacy-sessions.service".unit; }
  { name = "list"; path = u."exec-pool-legacy-sessions-list.service".unit; }
]
"""

LEGACY_SESSIONS_MSI = r"""
let c = (builtins.getFlake (toString %(root)s)).nixosConfigurations.msi-ms7758.config.systemd.services;
  s = c.exec-pool-legacy-sessions-list; g = c.exec-pool-legacy-sessions;
in { inherit (s.serviceConfig) User LoadCredential PrivateNetwork ExecStart;
  gc = { inherit (g.serviceConfig) PrivateNetwork RestrictAddressFamilies; cred = g.serviceConfig ? LoadCredential; }; }
"""


SHIPPER = r"""
let
  c = (builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.config;
  u = c.systemd.services.exec-pool-shipper;
  pg = c.services.postgresql;
  lines = s: builtins.filter (l: builtins.isString l && builtins.match ".*exec.pool.shipper.*" l != null) (builtins.split "\n" s);
in {
  failed = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  inherit (u.serviceConfig) ExecStart LoadCredential User RestartPreventExitStatus;
  db = u.environment.EXEC_POOL_DB;
  login = map (r: r.ensureClauses.login or null) (builtins.filter (r: r.name == "exec_pool_shipper") pg.ensureUsers);
  hba = lines pg.authentication;
  ident = lines pg.identMap;
  config = builtins.fromJSON (builtins.readFile u.environment.EXEC_POOL_SHIPPER_CONFIG);
  off = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.extendModules { modules = [ ({ lib, ... }: { homelab.execPool.shipper.enable = lib.mkForce false; }) ]; }).config.services.postgresql.ensureUsers;
}
"""

SHIPPER_TYPED = r"""
((builtins.getFlake (toString %(root)s)).nixosConfigurations.acer-swift.extendModules { modules = [ { homelab.execPool.shipper = { enable = true; stages.merge = "maybe"; }; } ]; }).config.systemd.services.exec-pool-shipper.environment.EXEC_POOL_SHIPPER_CONFIG
"""


def check_shipper():
    out = run_eval(SHIPPER % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    cfg = got.get("config", {})
    check(got.get("failed") == [] and got.get("ExecStart", "").endswith("/bin/exec-pool-shipper") and got.get("User") == "exec-pool-shipper"
          and got.get("LoadCredential") == ["gh-hosts.yml:/home/lukas/.config/gh/hosts.yml"] and got.get("RestartPreventExitStatus") == [78]
          and got.get("db") == "host=/run/postgresql dbname=exec_pool user=exec_pool_shipper"
          and got.get("hba") == ["local exec_pool exec_pool_shipper peer map=exec_pool_shipper"]
          and got.get("ident") == ["exec_pool_shipper exec-pool-shipper exec_pool_shipper"] and True in got.get("login", []) and False not in got.get("login", []),
          f"acer's shipper, once enabled, runs exec-pool-shipper as its own user, logs in as exec_pool_shipper by peer map and reads the gh login as a credential "
          f"({ {k: got.get(k) for k in ('failed', 'ExecStart', 'LoadCredential', 'login', 'hba', 'ident')} if got else out.stderr.strip()[-300:]})")
    check(cfg.get("hosts") == ["acer-swift", "asus-b460m", "black-pi", "lenovo", "msi-ms7758", "naked-pi"]
          and all(re.fullmatch(r"[a-z][a-z0-9-]{0,62}", h) for h in cfg.get("hosts", ["X"]))
          and set(cfg.get("stages", {}).values()) == {"dry-run"} and len(cfg.get("stages", {})) == 7
          and cfg.get("repos") and cfg.get("sweepSecs") == 60 and cfg.get("maxRounds") == 3
          and cfg.get("refill") == {"label": "agent:pool-ready", "epics": [], "sessionsPerHost": {}, "basePriority": 10},
          f"its config names the flake's hosts as parity prints them, every stage dry-run and refill with no epic by default ({cfg})")
    off = [u for u in got.get("off", []) if u.get("name") == "exec_pool_shipper"]
    check(off != [] and all(u.get("ensureClauses", {}).get("login") is False for u in off),
          f"with the shipper off, exec_pool_shipper stays NOLOGIN ({off})")
    out = run_eval(SHIPPER_TYPED % {"root": json.dumps(ROOT)})
    check(out.returncode != 0 and 'shipper.stages.merge\' is not of type `one of "off", "dry-run", "on"\'' in out.stderr,
          f"a stage of \"maybe\" is a type error ({out.stderr.strip()[-300:]})")


def check_legacy_sessions():
    """Runs acer's remover of the old layout's session trees against a scratch state dir and a written list; msi's
    lister reads acer's queue over TCP."""
    out = subprocess.run(["nix", "build", "--no-link", "--print-out-paths", "--impure", "--expr", LEGACY_SESSIONS % {"root": json.dumps(ROOT)}],
                         capture_output=True, text=True)
    unit = pathlib.Path(out.stdout.strip(), "gc/exec-pool-legacy-sessions.service") if out.returncode == 0 else None
    lunit = pathlib.Path(out.stdout.strip(), "list/exec-pool-legacy-sessions-list.service") if out.returncode == 0 else None
    exe = re.search(r"^ExecStart=(\S+)", unit.read_text(), re.M) if unit else None
    pre = re.search(r"^ExecStart=(\S+)", lunit.read_text(), re.M) if lunit else None
    if not exe or not pre:
        check(False, f"acer's remover of the old session trees and its lister are on ({out.stderr.strip()[-300:]})")
        return
    g, lister = unit.read_text(), pathlib.Path(pre.group(1)).read_text()
    check("User=exec_pool" in lunit.read_text() and "User=" not in g and "PrivateNetwork=true" in g
          and "Requires=exec-pool-legacy-sessions-list.service" in g
          and "host=/run/postgresql dbname=exec_pool user=exec_pool" in lister and "FROM session_gc" in lister,
          "acer lists every session as exec_pool, by peer, in its own unit; root's remover, after it, has no network")
    out = run_eval(LEGACY_SESSIONS_MSI % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("User") == "exec_pool" and got.get("PrivateNetwork") is False
          and [c.split(":")[0] for c in got.get("LoadCredential", [])] == ["db-password"]
          and got.get("gc") == {"PrivateNetwork": True, "RestrictAddressFamilies": ["AF_UNIX"], "cred": False},
          f"msi's lister reads acer's queue as exec_pool_runner with its runner's password credential; root's remover has neither network nor credential ({got or out.stderr.strip()[-300:]})")
    text = pathlib.Path(exe.group(1)).read_text()
    with tempfile.TemporaryDirectory() as d:
        state, metrics, own, listed = (pathlib.Path(d, n) for n in ("state", "metrics", "own", "sessions"))
        hx = lambda i: i.encode().hex()
        for p in (state / ".trash", metrics, own, state / ".sessions/dock/pool1/cur/work"):
            p.mkdir(parents=True)
        # c: cancelled, h: handed back, u: unpushed, o: unknown to the queue
        for t in ("cli-c", "cli-h", "cli-u", "cli-o"):
            (state / ".sessions" / hx(t) / "tree/work").mkdir(parents=True)
        for t in ("cli-c", "cli-u"):
            (state / ".sessions-store" / hx(t) / "tree").mkdir(parents=True)
        script = text.replace("/run/exec-pool-legacy-sessions-list/sessions", str(listed)).replace("/var/lib/exec-pool-legacy-sessions", str(own))
        script = script.replace("/var/lib/workers", str(state)).replace("/run/exec-pool-legacy-sessions", str(metrics))
        pathlib.Path(d, "gc").write_text(script)
        line = lambda i, st, hb: json.dumps({"task_id": i, "dir": hx(i), "state": st, "handed_back": hb})
        rows = [line("cli-c", "cancelled", False), line("cli-h", "waiting", True), line("cli-u", "waiting", False)]

        def run(lines, listed_ok=True):
            listed.unlink(missing_ok=True)
            if listed_ok:
                listed.write_text("".join(e + "\n" for e in lines))
            return subprocess.run(["bash", str(pathlib.Path(d, "gc"))], capture_output=True, text=True)

        prom = lambda: (metrics / "legacy-sessions.prom").read_text() if (metrics / "legacy-sessions.prom").exists() else ""
        r = run(rows, listed_ok=False)
        check(r.returncode != 0 and (state / ".sessions" / hx("cli-c")).is_dir() and prom() == "",
              f"no list (the lister failed): the run fails and moves nothing ({r.returncode})")
        r = run(rows)
        trash = sorted(p.name.rsplit("-", 2)[0] for p in (state / ".trash").iterdir())
        check(r.returncode == 0 and trash == [f"legacy-store-{hx('cli-c')}", f"legacy-tree-{hx('cli-c')}", f"legacy-tree-{hx('cli-h')}"]
              and (state / ".sessions" / hx("cli-u") / "tree").is_dir() and (state / ".sessions-store" / hx("cli-u")).is_dir()
              and (state / ".sessions" / hx("cli-o") / "tree").is_dir() and (state / ".sessions/dock/pool1/cur/work").is_dir()
              and (state / ".sessions-store").is_dir(),
              f"a cancelled session's tree and store copy, and a handed-back one's tree, move to .trash; an unpushed one, an unknown one, the docks and the store with a live entry stay ({r.returncode}, {trash}, {r.stderr.strip()[-200:]})")
        check("homelab_exec_pool_legacy_sessions_removed_total 3" in prom() and 'homelab_exec_pool_legacy_sessions_kept{reason="unpushed"} 2' in prom()
              and 'homelab_exec_pool_legacy_sessions_kept{reason="unknown"} 1' in prom(),
              f"the moves are counted, and what stays is counted by why ({prom()!r})")
        (state / "outside").mkdir()
        (state / ".sessions" / hx("cli-l")).symlink_to(state / "outside")
        r = run([line("cli-u", "cancelled", False), line("cli-l", "cancelled", True), line("dock", "cancelled", True)])
        check(r.returncode == 0 and not (state / ".sessions-store").exists() and (state / "outside").is_dir()
              and (state / ".sessions/dock/pool1/cur/work").is_dir()
              and "homelab_exec_pool_legacy_sessions_removed_total 5" in prom() and 'homelab_exec_pool_legacy_sessions_kept{reason="refused"} 1' in prom(),
              f"once its last entry goes the store dir goes; a link and the dock stay; the total carries over runs ({r.returncode}, {r.stdout.strip()[-300:]}, {prom()!r})")


def main():
    require_tools()
    # every evaluation below that is not expected to throw, in chunks of PREFETCH_CHUNK per process instead of one process
    # each: the order of the checks, and so of their lines, is unchanged. The TYPED cases must throw, so each stays its own.
    prefetch([stub_expr(c, w) for c, w in [
        ("{ }", FAILING), ("{ }", GUEST), (ROOT_IN_GUEST_CASE, ROOT_IN_GUEST), ("{ }", NO_ROOT), (NONE_DECLARED, NO_ROOT), ("{ }", LIMITS),
        ("{ }", ACT), (RETIRED, ACT), (PAUSED_ONE, ACT), (BUSY_CASE, BUSY), ("{ }", ALERTS), (ALERT_ON, ALERTS), (PAUSED, OWN), (PAUSED, PAUSED_FACTS),
        ("{ }", BOUNDED), (STUB_SSH, CTL), ("{ }", DECLARATION),
        *[(BLOCKED_CASE % nets, BLOCKED_WHAT) for nets in ('[ "192.168.1.0/24" ]', "[ ]")],
        (BLOCKED_MORE, BLOCKED_WHAT), *[(case, OWN) for _, case, _ in ASSERTED]]])
    prefetch([fleet("{ }"), fleet(FLEET_INSTANCE, FLEET_FACTS), *[fleet(c[1], host=fleet_host(c)) for c in FLEET_CASES], fleet(SSH_SIBLING), *[fleet("{ %s }" % GAMING_ASSERTIONS, host=h) for h in ("asus-b460m", ASUS_ON)], *[fleet(c[1]) for c in USER_SECRETS],
              NO_OTEL % {"root": json.dumps(ROOT)}, GITHUB % {"root": json.dumps(ROOT)}, TELEMETRY % {"root": json.dumps(ROOT)},
              SCRIPTS % {"root": json.dumps(ROOT)}, MONITORING % {"root": json.dumps(ROOT)}, TOKEN_ROUTES % {"root": json.dumps(ROOT)}, host_network_expr(),
              SHIPPER % {"root": json.dumps(ROOT)}, *[fleet(case) for _, case, _ in POOL_CASES]])
    out = nix_eval("{ }")
    check(out.returncode == 0 and json.loads(out.stdout) == [], f"a valid host fails no assertion ({out.stdout.strip() or out.stderr.strip()[-600:]})")
    for name, host in [("as committed", "asus-b460m"), ("with its runner on", ASUS_ON)]:
        out = run_eval(fleet("{ %s }" % GAMING_ASSERTIONS, host=host))
        check(out.returncode == 0 and json.loads(out.stdout) == [],
              f"asus {name}, with its gaming boot's assertions, fails none: one pi slot, off with Paddock ({out.stdout.strip() or out.stderr.strip()[-600:]})")
    out = nix_eval("{ }", GUEST)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("channel") is False and len(got.get("nixPath", [])) == 1 and got["nixPath"][0].startswith("nixpkgs=/nix/store/")
          and got.get("registry") == "",
          f"a guest resolves <nixpkgs> to the store's nixpkgs, with no channels or global registry to fetch ({got or out.stderr.strip()[-300:]})")
    out = nix_eval(ROOT_IN_GUEST_CASE, ROOT_IN_GUEST)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    r, s_, ok = got.get("r", {}), got.get("s", {}), got.get("ok", {})
    sub = (r.get("sub") or [{}])[0]
    blocks = [x.get("privateUsers") for x in (r, s_)]
    check(all(isinstance(b, int) and 0x70000000 <= b < 1 << 31 and b % 65536 == 0 for b in blocks) and blocks[0] != blocks[1]
          and "--private-users-ownership=auto" in r.get("extraFlags", []) and r.get("sudoPassword") is False
          and sub.get("startUid", 0) > 1000 and sub.get("startUid", 0) + sub.get("count", 1 << 20) <= 65536,
          f"two rootInGuest instances get distinct 65536-id blocks from 0x70000000, their root tree mapped, and passwordless sudo with subordinate ids inside the block ({blocks}, {r.get('extraFlags')}, {sub})")
    binds = {b["dst"].split(":")[0]: b for b in r.get("binds", [])}
    rw = [b for b in binds.values() if not b["ro"]]
    key = binds.get("/var/lib/host-credentials/ssh_host_ed25519_key", {})
    check(rw and not any(":" in b["dst"] for b in rw) and all(b["dst"].endswith(":idmap") for b in binds.values() if b["ro"] and b is not key)
          and key.get("src", "").endswith("/r/ssh_host_ed25519_key") and ":" not in key.get("dst", ":")
          and binds.get("/home/alice/.cache/nix", {}).get("src", "").endswith("/r/nix-cache"),
          f"a rootInGuest instance's writable binds and its own host key are not id-mapped, its read-only ones are, and its nix cache is its own ({sorted((b['src'], b['dst']) for b in binds.values())})")
    act, ssh = got.get("act", ""), got.get("ssh", "")
    check(all(f'echo "{n}.environments.box ' in act and f"HostKeyAlias {n}.environments.box" in ssh for n in ("r", "s"))
          and "HostKeyAlias environments.box" in ssh,
          f"each rootInGuest instance has its own host key and HostKeyAlias in known_hosts and the ssh config; the others keep the shared one")
    want_mounts = {"/var/lib/dev-environments": ["bind", "nosuid", "nodev", "x-mount.mkdir"],
                   "/nix/var/nix/profiles/per-container": ["bind", "nosuid", "nodev", "x-mount.mkdir", "noexec"],
                   "/nix/var/nix/gcroots/per-container": ["bind", "nosuid", "nodev", "x-mount.mkdir", "noexec"]}
    check(got.get("mounts") == want_mounts,
          f"the state dir is bound nosuid,nodev and the per-container profiles and roots nosuid,nodev,noexec, nothing else ({got.get('mounts')})")
    base = r.get("privateUsers")
    owners = [(u, g, n, b) for b, n, u, g in re.findall(
        r'echo (\S+) > "\$d/(r|ok)/\.id-base\.new" && chmod 0644 "\$d/(?:r|ok)/\.id-base\.new" && mv -f "\$d/(?:r|ok)/\.id-base\.new" "\$d/(?:r|ok)/\.id-base"\n *install -d -m 0700 -o (\S+) -g (\S+) "\$d/(?:r|ok)/home"', act)]
    checks = {n: next((c for c in got.get("pre", {}).get(n, []) if "dev-env-id-check" in c), "").split()[1:] for n in ("r", "ok")}
    check(isinstance(base, int) and sorted(owners) == sorted([(str(base + 1000), str(base + 100), "r", str(base)), ("alice", "users", "ok", "0")])
          and checks == {"r": ["/var/lib/dev-environments/r", str(base)], "ok": ["/var/lib/dev-environments/ok", "0"]}
          and "chown -hR" not in act and "dev-env-shift-ids" not in act,
          f"a rootInGuest home is made with its mapped ids and its block in .id-base, which its container start checks; a plain one with the host's and 0 ({owners}, {checks})")
    check_id_check()
    allowed, trusted = got.get("allowed", []), got.get("trusted", [])
    mapped = [str(i.get("privateUsers", 0) + 1000) for i in (r, s_)]
    check(sorted(allowed) == sorted(["alice", "vu-r-1000", "vu-s-1000"] + mapped) and not any(u.startswith("vu-") or u in mapped for u in trusted),
          f"the host daemon allows exactly the rootInGuest guests' users, by name and by the bare mapped uid it compares while machined cannot resolve it, not their root, not the other instance, and trusts none ({allowed}, {trusted})")
    check(ok.get("privateUsers") == "no" and not ok.get("extraFlags") and ok.get("binds") and not any(":" in b["dst"] for b in ok["binds"]) and ok.get("sudoPassword") is True,
          f"an instance without rootInGuest is unchanged: host uids, plain binds, sudo with a password ({ok})")
    check_host_network()
    check_submitter()
    check_shipper()
    check_legacy_sessions()
    out = nix_eval("{ }", NO_ROOT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("allowed") == ["*"] and got.get("mounts") == want_mounts,
          f"with no rootInGuest instance allowed-users keeps its default, and the nosuid mounts stay as long as the host declares instances ({got or out.stderr.strip()[-300:]})")
    out = nix_eval(NONE_DECLARED, NO_ROOT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("nosuid") == [], f"a host that declares no instance and no retired name gets no mount ({got or out.stderr.strip()[-300:]})")
    for case, custom in (("{ }", False), (RESOLVER_SET, True)):
        out = nix_eval(case, RESOLVER)
        got = json.loads(out.stdout) if out.returncode == 0 else {}
        waits = any("worker-wait-resolv-conf" in x for x in got.get("pre", []))
        if custom:
            check(got.get("ns") == ["192.0.2.53"] and got.get("host") is False and "nameserver 192.0.2.53" in got.get("local", "") and not waits,
                  f"with nameservers the guest writes its own resolv.conf from them, not the host's copy ({got or out.stderr.strip()[-300:]})")
        else:
            check(got.get("ns") == [] and got.get("host") is True and waits,
                  f"without nameservers the guest keeps the host's resolv.conf copy and waits for it ({got or out.stderr.strip()[-300:]})")
    out = run_eval(FLEET_RESOLVER % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("got") and all(g == {"ns": [got["want"]], "host": False} for g in got["got"].values()),
          f"msi's guests resolve through the fleet's DNS host, not the host's resolv.conf ({got or out.stderr.strip()[-300:]})")
    out = run_eval(FLEET_RESOLVER_SEEDED % {"root": json.dumps(ROOT), "what": FLEET_IDLE})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("running") == [] and got.get("open") == {},
          f"the fleet's DNS host opens nothing to its guests' veths while it runs no guest ({got or out.stderr.strip()[-300:]})")
    out = run_eval(FLEET_RESOLVER_SEEDED % {"root": json.dumps(ROOT), "what": FLEET_NFT})
    got = json.loads(out.stdout) if out.returncode == 0 else None
    check(isinstance(got, list) and len(got) == 1 and "not nftables" in got[0],
          f"seeded: the DNS host on the nftables backend, which reads `ve-+` as one interface's name, fails an assertion ({got if got is not None else out.stderr.strip()[-300:]})")
    out = nix_eval("{ }", LIMITS)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    want = {"memory_reserved": str(2 << 30), "pool_memory": str(8 << 30), "pool_swap": str(got.get("swap")), "cpu_weight": "200",
            "nix_max_jobs": str(got.get("max-jobs")), "nix_cores": str(got.get("cores"))}
    have = dict(l.split("=", 1) for l in got.get("text", "").splitlines() if "=" in l)
    check(have == want, f"/etc/dev-environment gives the guest its reserve, the pool, its CPU weight and the build bounds ({have or out.stderr.strip()[-300:]})")
    check_activation()
    check_reset_timeout()
    check_probe_order()
    check_busy_agents()
    check_bounded()
    check_paused()
    check_blocked()
    out = nix_eval("{ }", DECLARATION)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got == {"storeFree": True, "live": True, "restarts": True},
          f"the declaration unit holds no store path, a resize or prompt edit leaves it, a model change moves it ({got or out.stderr.strip()[-300:]})")
    check_dock_options()
    for name, case, want in ASSERTED:
        out = nix_eval(case, OWN)
        got = json.loads(out.stdout) if out.returncode == 0 else [out.stderr.strip()[-600:]]
        check(any(want in m for m in got), f"{name}: rejected with \"{want}\" (got {got})")
    # each TYPED case is a process of about 230 MB: two at a time, as environments share the host's memory
    with ThreadPoolExecutor(2) as pool:
        typed = list(pool.map(lambda c: nix_eval(c[1], "sys.config.system.build.toplevel.drvPath"), TYPED))
    for (name, case, want), out in zip(TYPED, typed):
        check(out.returncode != 0 and want in out.stderr, f"{name}: a type error naming \"{want}\" ({out.stderr.strip()[-300:]})")

    out = run_eval(fleet("{ }"))
    check(out.returncode == 0 and json.loads(out.stdout) == [], f"msi-ms7758 as committed fails no assertion ({out.stdout.strip() or out.stderr.strip()[-600:]})")
    check_pool_compat()
    check_session_dock()
    check_slot_reach()
    check_runner()
    check_slot_devenv()
    out = run_eval(fleet(FLEET_INSTANCE, FLEET_FACTS))
    facts = json.loads(out.stdout) if out.returncode == 0 else {}
    check(facts.get("assertions") == [], f"msi-ms7758 with a claude instance fails no assertion ({facts.get('assertions', out.stderr.strip()[-600:])})")
    check_nested(facts)
    check_restart_notice(facts)
    check_hygiene(facts)
    check_alerts(facts)
    check_eval_cache(facts)
    check_gcroots(facts)
    check_scripts()
    guest, host = facts.get("rm", [{}, {}])
    check(guest.get("env") == "1" and not any(r.startswith("Bash") for r in guest.get("deny", ["Bash"]))
          and [int(x) for x in guest.get("claude", "0").split(".")] >= [2, 1, 311],
          f"a guest's claude (2.1.311 or later) starts with CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS=1 and no Bash deny rule that would turn it off ({guest})")
    check(host.get("env") is None and any(r.startswith("Bash(git push") for r in host.get("deny", [])),
          f"the host keeps its Bash deny rules and its own claude without the variable ({host})")
    check_no_verify()
    for name, case, want, host in [(*c[:3], fleet_host(c)) for c in FLEET_CASES] + [(*c, "msi-ms7758") for c in USER_SECRETS]:
        out = run_eval(fleet(case, host=host))
        check(want in out.stdout + out.stderr, f"fleet {name}: rejected with \"{want}\" ({(out.stdout + out.stderr).strip()[-300:]})")
    out = run_eval(fleet(SSH_SIBLING))
    check(out.returncode == 0 and json.loads(out.stdout) == [], f"a credential at ~/.sshx, beside ~/.ssh, fails no assertion ({out.stdout.strip() or out.stderr.strip()[-300:]})")
    out = run_eval(NO_OTEL % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [] and got.get("guest") is False and "otlp-egress" not in got.get("sockets", ["otlp-egress"]),
          f"without nativeOtel an instance that sets nothing sends no telemetry and the host fails no assertion ({got or out.stderr.strip()[-600:]})")
    out = run_eval(GITHUB % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [], f"acer-swift with egress.github instances in place of its slots fails no assertion ({got.get('failing', out.stderr.strip()[-600:])})")
    binds = got.get("binds", {})
    creds = {"/var/lib/host-credentials/id_ed25519", "/var/lib/host-credentials/gh-hosts.yml"}
    check(not creds & set(binds.get("gh", creds)) and "/run/egress" in binds.get("gh", []) and creds & set(binds.get("plain", [])) == {"/var/lib/host-credentials/gh-hosts.yml"},
          f"an egress.github instance binds its egress directory and no GitHub credential; one without keeps the gh login and never the private ssh key ({binds})")
    egress = got.get("egress", {})
    check(egress != {} and all(path == f"/run/dev-env-egress/{n}" for n, path in egress.items()),
          f"each instance's /run/egress is its own /run/dev-env-egress/<name> ({egress})")
    locks = got.get("locks", {})
    check(set(locks) == {"gh", "gh2", "plain"} and all(v == ["/run/work-locks", True] for v in locks.values()),
          f"every guest binds the host's /run/work-locks read-only, so its flock and the host's take one inode ({locks})")
    links = got.get("links", {})
    check(set(links) == {"gh", "gh2", "plain"} and not any(links.values()), f"no guest links id_ed25519 ({links})")
    caddy = got.get("caddy", "")
    sites = sites_of(caddy)
    gh = sites.get("bind unix//run/dev-env-egress/gh/github.sock", "")
    want = [r"path_regexp ^/repos/(?i:o/r\.s)(/.*)?$", r"path_regexp ^/(?i:o/r\.s)(\.git)?/(info/refs|git-upload-pack|git-receive-pack)$",
            "@admin path_regexp (?i)^/repos/[^/]+/[^/]+/(rulesets|", "handle @admin {", "handle @odd {", "respond 403"]
    check(all(w in gh for w in want) and "x/y" not in gh, f"gh's GitHub site allows o/r.s alone, escaped and anchored, behind the admin and odd-URI denies ({[w for w in want if w not in gh]})")
    check("bind unix//run/dev-env-egress/plain/github.sock" not in sites and not any("/graphql" in b for b in sites.values()) and "bind unix//run/dev-env-egress/gh2/github.sock" in sites,
          f"no GitHub site for an instance without repos, no GraphQL unless asked for ({sorted(sites)})")
    check_github_proxy(gh)
    check_github_forward()
    check_lenovo_pool()
    check_monitoring()
    check_token_routes()
    check(got.get("config", "").startswith("/nix/store/") and "/run/secrets" not in caddy,
          f"the proxy's Caddyfile ({got.get('config')}) names no path under /run/secrets")
    out = run_eval(TELEMETRY % {"root": json.dumps(ROOT)})
    check_telemetry(json.loads(out.stdout) if out.returncode == 0 else {}, out)

    real = {s: shutil.which(s) for s in ("fish", "bash")}
    for shell in ("fish", "bash"):
        argv = "[ " + " ".join(nix_string(a) for a in ["claude", *NASTY]) + " ]"
        case = VALID_ARGV % {"shell": shell, "argv": argv}
        out = subprocess.run(["nix", "build", "--impure", "--no-link", "--print-out-paths", "--expr",
                              EXPR % {"root": json.dumps(ROOT), "base": BASE, "case": case,
                                      "what": "sys.config.system.build.devEnvironments.n.start"}],
                             capture_output=True, text=True)
        if out.returncode != 0:
            check(False, f"{shell}: the agent script builds ({out.stderr.strip()[-600:]})")
            continue
        script = out.stdout.strip()
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d, shell)
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            define = "function claude; printf '%s\\0' $argv; end" if shell == "fish" else "claude() { printf '%s\\0' \"$@\"; }"
            flags = ["--no-config"] if shell == "fish" else ["--norc", "--noprofile"]
            run = subprocess.run([real[shell], *flags, "-c", f"{define}; source {script}"], capture_output=True, text=True,
                                 env={"PATH": f"{d}:{os.environ['PATH']}", "HOME": d})
        got = run.stdout.split("\0")[:-1]
        check(got == [*NASTY, "--model", "m"], f"{shell}: the agent's argv survives the login shell verbatim (got {got!r}, {run.stderr.strip()[:200]})")
    finish()


if __name__ == "__main__":
    main()
