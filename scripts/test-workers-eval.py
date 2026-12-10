"""The developer-environment core (modules/workers/core.nix) rejects a wrong configuration at evaluation: each case is
one small NixOS evaluation of only that module on a stub host. A valid host passes, and the agent's command line
survives quotes, backslashes and newlines through the guest's login shell (fish and bash).
Run it as `devenv tasks run nixos:workers-eval-test`: that puts nix, fish, bash, caddy, git, find, nft and unshare on PATH."""
import json
import os
import pathlib
import http.client
import http.server
import re
import socket
import shutil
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
    ("reserves above pool", "{ services.devEnvironments.instances = { a = { }; b = { }; c = { }; d = { }; }; }", "adds up to 10240M, more than pool.memory 8192M"),
    ("hash collision", "{ services.devEnvironments.instances = { eal = { }; ea1 = { }; }; }", "two names hash to one address"),
    ("host's own name", "{ networking.hostName = lib.mkForce \"ok\"; programs.ssh.knownHosts.box.hostNames = [ \"ok\" ]; }", "the name is this host's own"),
    ("networking.hosts clash", '{ networking.hosts."192.168.1.5" = [ "ok.box" ]; }', "networking.hosts already maps the name"),
    ("container declared twice", "{ containers.ok.extraFlags = [ ]; }", "containers.ok is also declared elsewhere"),
    ("subnet on an interface", '{ networking.interfaces.eth0.ipv4.addresses = [ { address = "10.233.7.1"; prefixLength = 24; } ]; }', "10.233.0.0/16 holds an address of this host (10.233.7.1)"),
    ("blocked networks on a flushing nftables", '{ networking.nftables = { enable = true; flushRuleset = true; }; services.devEnvironments.blockedNetworks = [ "192.168.1.0/24" ]; }', "blockedNetworks cannot be used with networking.nftables.flushRuleset"),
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
]

# the fleet adapter (modules/workers/default.nix) on msi with an instance of the test's own (the host may declare none): lazy, so still cheap
FLEET = r"""
let c = ((builtins.getFlake (toString %(root)s)).nixosConfigurations.%(host)s.extendModules { modules = [ ({ lib, ... }: %(case)s) ]; }).config;
in map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions)
"""
FLEET_INSTANCE = "{ services.devEnvironments.instances.t = { }; }"
FLEET_CASES = [
    ("claude without the token secret", "{ sam.hostSecrets.enable = lib.mkForce false; services.devEnvironments.instances.t = { }; }", "claude instance's calls are signed with the host's sops secret"),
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
    ("lock lanes bound writable", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".isReadOnly = lib.mkForce false; }', "/run/work-locks must be bound read-only"),
    ("lock lanes from another directory", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".hostPath = lib.mkForce "/tmp"; }', "/run/work-locks must be bound read-only"),
    ("lock lanes at another mount point", '{ services.devEnvironments.instances.t = { }; containers.t.bindMounts."/run/work-locks".mountPoint = lib.mkForce "/mnt"; }', "/run/work-locks must be bound read-only"),
    ("lock lane file not made", '{ services.devEnvironments.instances.t = { }; systemd.tmpfiles.settings.work-locks."/run/work-locks/light-work.lock" = lib.mkForce { }; }', "/run/work-locks must be bound read-only"),
    ("lock lanes not shared", '{ services.devEnvironments.instances.t = { }; services.devEnvironments.sharedLocks = lib.mkForce null; }', "/run/work-locks must be bound read-only"),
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
    sam.agents.enable = lib.mkForce false;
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
                 'act = sys.config.systemd.services.dev-environments-prepare.script; tmp = sys.config.systemd.tmpfiles.rules; ssh = sys.config.programs.ssh.extraConfig; } // ('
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


def fleet(case, template=FLEET, host="msi-ms7758"):
    return template % {"root": json.dumps(ROOT), "case": case, "prompt": json.dumps(PROMPT), "host": host}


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


PUSH = r"""
let
  flake = builtins.getFlake (toString %(root)s);
  acer = flake.nixosConfigurations.acer-swift.config;
  sc = acer.systemd.services.exec-pool-push-filter.serviceConfig;
  split = flake.inputs.nixpkgs.lib.splitString " " sc.ExecStart;
in {
  caddy = builtins.readFile (flake.inputs.nixpkgs.lib.last (flake.inputs.nixpkgs.lib.splitString " " acer.systemd.services.dev-env-egress.serviceConfig.ExecStart));
  repos = acer.sam.agents.repos;
  filter = {
    inherit (sc) User PrivateNetwork RestrictAddressFamilies ReadWritePaths;
    slots = builtins.fromJSON (builtins.readFile (builtins.elemAt split 3));
    textfile = flake.inputs.nixpkgs.lib.last split;
    exporter = acer.services.prometheus.exporters.node.extraFlags;
  };
  egressUser = acer.systemd.services.dev-env-egress.serviceConfig.User;
}
"""
RECEIVE = ["/sammasak/nixos-config.git/git-receive-pack", "/SAMMASAK/nixos-config/GIT-RECEIVE-PACK", "/sammasak/skills/git-receive-pack/"]
PULLS = ["/repos/sammasak/nixos-config/pulls", "/REPOS/sammasak/nixos-config/PULLS/", "/repos/SAMMASAK/skills/pulls"]
ISSUES = [("POST", "/repos/sammasak/nixos-config/issues"), ("PATCH", "/repos/sammasak/nixos-config/issues/3"),
          ("POST", "/repos/sammasak/nixos-config/issues/3/labels"), ("POST", "/REPOS/SAMMASAK/nixos-config/ISSUES/3/LABELS/")]


def check_push_filter():
    out = run_eval(PUSH % {"root": json.dumps(ROOT)})
    acer = json.loads(out.stdout) if out.returncode == 0 else {}
    f = acer.get("filter", {})
    slots = f.get("slots", {})
    check(slots and all(v == {"manifest": f"/run/agents/{n}/manifest.json", "repos": acer.get("repos")} for n, v in slots.items())
          and f.get("User") == acer.get("egressUser") and f.get("PrivateNetwork") is True and f.get("RestrictAddressFamilies") == ["AF_UNIX"],
          f"acer's filter reads each agent's task manifest and repositories, as the proxy's user with no network ({f or out.stderr.strip()[-300:]})")
    d = "/run/exec-pool-push-filter-metrics"
    check(f.get("textfile") == f"{d}/push-filter.prom" and f.get("ReadWritePaths") == [f"-{d}"]
          and f"--collector.textfile.directory={d}" in f.get("exporter", []),
          f"acer's filter counts its pushes in a textfile of its own directory, which node-exporter reads ({ {k: f.get(k) for k in ('textfile', 'ReadWritePaths')} })")
    sites = sites_of(acer.get("caddy", ""))
    for n in slots:
        site = sites.get(f"bind unix//run/dev-env-egress/{n}/github.sock", "")
        check(f"header_up X-Pool-Slot {n}\n" in site and site.find("handle @receive {") < site.find("handle @git {")
              and -1 < site.find("handle @pulls {") < site.find("handle @write {"),
              f"{n}'s site sends receive-pack and pull request creation to the filter as {n}, ahead of its git and write routes")
        filtered_slot(f"acer's {n}", site, r"https://(api\.)?github\.com")
    push_site("acer", sites.get("bind unix//run/dev-env-egress/.push.sock", ""), r"https://(api\.)?github\.com", True)


def filtered_slot(what, site, upstream_re):
    GitHubRecorder.seen = []
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHubRecorder)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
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
SSH_SIBLING = '{ imports = [ ({ config, ... }: { services.devEnvironments.credentials.sib = config.services.devEnvironments.paths.home + "/.sshx/k"; }) ]; services.devEnvironments.instances.t = { }; }'
ODD_PATHS = ["/V1/messages", "/x/v1/messages", "/v1//messages", "/v1/%6dessages", "/v1/messages/../models", "/v1/messages%2f..%2fmodels", "/v1/messages\\..\\models", "/v1/./messages"]


def check_token_routes():
    out = run_eval(TOKEN_ROUTES % {"root": json.dumps(ROOT)})
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("failing") == [], f"acer with a headless claude agent fails no assertion ({got.get('failing', out.stderr.strip()[-300:])})")
    if True:
        for host, route, upstream, expected in [
            ("acer", "anthropic", r"https://api\.anthropic\.com", [("POST", "/v1/messages?beta=true", 200), ("GET", "/v1/models", 200), ("GET", "/v1/models?after=a%2Fb//c", 200)]),
        ]:
            sites = sites_of(got.get(host, ""))
            site = sites.get(f"bind unix//run/dev-env-egress/agent1/{route}.sock", "")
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


ALERT_ON = '{ services.devEnvironments.alert = "/alert"; }'
PAUSED = '{ services.devEnvironments.instances = { a = { }; b = { }; c.paused = true; d.paused = true; }; }'
PAUSED_FACTS = r"""{
  low = sys.config.systemd.slices.environments.sliceConfig.MemoryLow;
  containers = builtins.attrNames sys.config.containers;
  units = builtins.filter (n: builtins.match ".*[-@][cd](\\.service)?" n != null) (builtins.attrNames sys.config.systemd.services);
  declared = builtins.listToAttrs (map (n: { name = n; value = sys.config.systemd.services ? "${sys.config.services.devEnvironments.unitPrefix}-${n}"; }) [ "ok" "a" "b" "c" "d" ]);
}"""


ALERTS = (r'{ onFailure = sys.config.systemd.services."container@ok".onFailure;'
          r' unit = sys.config.systemd.units."dev-env-alert@.service".text or null; }')


def check_alerts(facts):
    """The units that fail into the alert program, and the alert unit handed its instance."""
    check(facts.get("onFailure") == {"container": ["dev-env-alert@%n.service"], "egress": ["dev-env-alert@%n.service"]},
          f"a runtime host's container and egress units alert when they fail ({facts.get('onFailure')})")
    off = nix_eval("{ }", ALERTS)
    got = json.loads(off.stdout) if off.returncode == 0 else {}
    check(got.get("onFailure") == [], f"with no alert program an instance has no OnFailure ({got})")
    on = nix_eval(ALERT_ON, ALERTS)
    got = json.loads(on.stdout) if on.returncode == 0 else {}
    check(got.get("onFailure") == ["dev-env-alert@%n.service"], f"with one, the container unit alerts ({got})")
    # %I would unescape the unit name and read dev/env/egress.service
    check(re.search(r"^ExecStart=\S+ %i$", got.get("unit") or "", re.M) is not None, f"the alert unit is handed its instance with %i ({(got.get('unit') or '')[-200:]})")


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


def host_network_expr():
    return ('let b = (builtins.getFlake %s).nixosConfigurations.acer-swift; f = i: (b.extendModules { modules = [ ({ lib, ... }: { services.devEnvironments.instances = lib.mkForce i; }) ]; }).config; '
            'g = c: map (n: c.environment.etc.${n}.source.outPath) [ "NetworkManager/NetworkManager.conf" "sysctl.d/60-nixos.conf" "modules-load.d/nixos.conf" ] ++ [ c.systemd.units."NetworkManager.service".unit.outPath ]; in [ (g (f { })) (g (f { x = { }; })) ]' % nix_string(ROOT))


def check_host_network():
    """The runtime-host's NetworkManager.conf (the restart trigger of NetworkManager.service, whose restart drops wifi), sysctl
    and modules-load, and that unit, are the same with no environment and with one."""
    out = run_eval(host_network_expr())
    zero, one = json.loads(out.stdout) if out.returncode == 0 else ([0], [1])
    check(zero == one, f"a runtime-host's NetworkManager.conf, sysctl, modules-load and NetworkManager.service do not depend on any environment existing ({out.stderr.strip()[-300:] or zero})")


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


def main():
    require_tools()
    # every evaluation below that is not expected to throw, in chunks of PREFETCH_CHUNK per process instead of one process
    # each: the order of the checks, and so of their lines, is unchanged. The TYPED cases must throw, so each stays its own.
    prefetch([stub_expr(c, w) for c, w in [
        ("{ }", FAILING), ("{ }", GUEST), (ROOT_IN_GUEST_CASE, ROOT_IN_GUEST), ("{ }", NO_ROOT), (NONE_DECLARED, NO_ROOT), ("{ }", LIMITS),
        ("{ }", ALERTS), (ALERT_ON, ALERTS), (PAUSED, OWN), (PAUSED, PAUSED_FACTS),
        ("{ }", BOUNDED), (STUB_SSH, CTL), ("{ }", DECLARATION),
        *[(BLOCKED_CASE % nets, BLOCKED_WHAT) for nets in ('[ "192.168.1.0/24" ]', "[ ]")],
        (BLOCKED_MORE, BLOCKED_WHAT), *[(case, OWN) for _, case, _ in ASSERTED]]])
    prefetch([fleet("{ }"), fleet(FLEET_INSTANCE, FLEET_FACTS), *[fleet(c[1], host=fleet_host(c)) for c in FLEET_CASES], fleet(SSH_SIBLING), *[fleet(c[1]) for c in USER_SECRETS],
              GITHUB % {"root": json.dumps(ROOT)},
              SCRIPTS % {"root": json.dumps(ROOT)}, TOKEN_ROUTES % {"root": json.dumps(ROOT)}, host_network_expr()])
    out = nix_eval("{ }")
    check(out.returncode == 0 and json.loads(out.stdout) == [], f"a valid host fails no assertion ({out.stdout.strip() or out.stderr.strip()[-600:]})")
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
    tmp = got.get("tmp", [])
    state = [t for t in tmp if "/var/lib/dev-environments" in t]
    check(isinstance(base, int) and f"d /var/lib/dev-environments/r/home 0700 {base + 1000} {base + 100} -" in tmp
          and "d /var/lib/dev-environments/ok/home 0700 alice users -" in tmp
          and all(t.startswith("d ") and t.endswith(" -") for t in state),
          f"tmpfiles makes a rootInGuest home with its mapped ids and a plain one with the host's, by d lines with no age ({state})")
    allowed, trusted = got.get("allowed", []), got.get("trusted", [])
    mapped = [str(i.get("privateUsers", 0) + 1000) for i in (r, s_)]
    check(sorted(allowed) == sorted(["alice", "vu-r-1000", "vu-s-1000"] + mapped) and not any(u.startswith("vu-") or u in mapped for u in trusted),
          f"the host daemon allows exactly the rootInGuest guests' users, by name and by the bare mapped uid it compares while machined cannot resolve it, not their root, not the other instance, and trusts none ({allowed}, {trusted})")
    check(ok.get("privateUsers") == "no" and not ok.get("extraFlags") and ok.get("binds") and not any(":" in b["dst"] for b in ok["binds"]) and ok.get("sudoPassword") is True,
          f"an instance without rootInGuest is unchanged: host uids, plain binds, sudo with a password ({ok})")
    check_host_network()
    out = nix_eval("{ }", NO_ROOT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("allowed") == ["*"] and got.get("mounts") == want_mounts,
          f"with no rootInGuest instance allowed-users keeps its default, and the nosuid mounts stay as long as the host declares instances ({got or out.stderr.strip()[-300:]})")
    out = nix_eval(NONE_DECLARED, NO_ROOT)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got.get("nosuid") == [], f"a host that declares no instance gets no mount ({got or out.stderr.strip()[-300:]})")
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
    check_bounded()
    check_paused()
    check_blocked()
    out = nix_eval("{ }", DECLARATION)
    got = json.loads(out.stdout) if out.returncode == 0 else {}
    check(got == {"storeFree": True, "live": True, "restarts": True},
          f"the declaration unit holds no store path, a resize or prompt edit leaves it, a model change moves it ({got or out.stderr.strip()[-300:]})")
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
    out = run_eval(fleet(FLEET_INSTANCE, FLEET_FACTS))
    facts = json.loads(out.stdout) if out.returncode == 0 else {}
    check(facts.get("assertions") == [], f"msi-ms7758 with a claude instance fails no assertion ({facts.get('assertions', out.stderr.strip()[-600:])})")
    check_nested(facts)
    check_restart_notice(facts)
    check_hygiene(facts)
    check_alerts(facts)
    check_eval_cache(facts)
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
    check_push_filter()
    check_token_routes()
    check(got.get("config", "").startswith("/nix/store/") and "/run/secrets" not in caddy,
          f"the proxy's Caddyfile ({got.get('config')}) names no path under /run/secrets")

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
