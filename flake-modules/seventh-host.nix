{
  config,
  inputs,
  lib,
  ...
}:
let
  seeded =
    dir:
    inputs.flake-parts.lib.mkFlake { inherit inputs; } {
      imports = [
        ((inputs.import-tree.filtered (p: !lib.hasSuffix "/seventh-host.nix" p)) ./.)
        (import ../scripts/fixtures/seventh-host/seed.nix dir)
      ];
    };
  flake = config.flake.seventhFlake;
  host = h: flake.nixosConfigurations.${h}.config;
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  expect = name: ok: lib.assertMsg ok "seventh-host: ${name}";
  seventh = c: c.sam.fleet.hosts.seventh.address;
  jobs =
    c:
    (builtins.fromJSON (builtins.unsafeDiscardStringContext c.services.prometheus.configText))
    .scrape_configs;
  instances =
    job: js:
    lib.concatMap (j: map (s: s.labels.instance or "") j.static_configs) (
      lib.filter (j: j.job_name == job) js
    );
  lists = {
    node-exporter = {
      on = "black-pi";
      data = jobs;
      ok = js: lib.elem "seventh" (instances "node-exporter" js);
      drop =
        js:
        map (
          j:
          j // { static_configs = lib.filter (s: (s.labels.instance or "") != "seventh") j.static_configs; }
        ) js;
    };
    adguard = {
      on = "lenovo";
      data = c: {
        address = seventh c;
        rewrites = c.services.adguardhome.settings.filtering.rewrites;
      };
      ok =
        d:
        lib.elem {
          domain = "seventh";
          answer = d.address;
        } (map (r: { inherit (r) domain answer; }) d.rewrites);
      drop = d: d // { rewrites = lib.filter (r: r.domain != "seventh") d.rewrites; };
    };
    known-hosts = {
      on = "lenovo";
      data = c: {
        address = seventh c;
        known = c.programs.ssh.knownHosts;
      };
      ok = d: d.known ? seventh && lib.elem d.address d.known.seventh.hostNames;
      drop = d: d // { known = removeAttrs d.known [ "seventh" ]; };
    };
    loki = {
      on = "black-pi";
      data = c: {
        from = c.sam.fleet.listeners.loki.from;
        rule = "-s ${seventh c} -p tcp --dport ${toString c.sam.fleet.listeners.loki.port} -j nixos-fw-accept";
        rules = c.networking.firewall.extraCommands;
      };
      ok = d: lib.elem "seventh" d.from && lib.hasInfix d.rule d.rules;
      drop =
        d:
        d
        // {
          from = lib.remove "seventh" d.from;
          rules = lib.replaceStrings [ d.rule ] [ "" ] d.rules;
        };
    };
    edge = {
      on = "acer-swift";
      data = c: {
        address = seventh c;
        caddy = lib.concatMapStrings (v: v.extraConfig) (lib.attrValues c.services.caddy.virtualHosts);
      };
      ok = d: builtins.match ".*remote_ip [^\n]*${lib.escapeRegex d.address}( |\n).*" d.caddy != null;
      drop = d: d // { caddy = lib.replaceStrings [ " ${d.address}" ] [ "" ] d.caddy; };
    };
    not-cached-gpu = {
      on = "black-pi";
      data = c: {
        js = jobs c;
        listeners = lib.attrNames c.sam.fleet.listeners;
      };
      ok =
        d:
        !lib.elem "seventh" (instances "store-cache" d.js ++ instances "nvidia-gpu" d.js)
        && !lib.elem "store-cache-seventh" d.listeners
        && !lib.elem "nvidia-gpu-seventh" d.listeners;
      drop =
        d:
        d
        // {
          listeners = d.listeners ++ [ "store-cache-seventh" ];
        };
    };
  };
  check =
    name: l:
    let
      d = l.data (host l.on);
    in
    assert expect "${name}: ${l.on} renders the seed in its ${name} list" (l.ok d);
    assert expect "seeded: ${name}'s check passes with the seed removed from ${l.on}'s list" (
      !l.ok (l.drop d)
    );
    true;
in
{
  flake.seventhFlake = seeded ../scripts/fixtures/seventh-host;
  flake.seventhUnpinned = seeded ../scripts/fixtures/seventh-host-unpinned;
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (
        lib.mapAttrs' (
          name: l:
          lib.nameValuePair "seventh-${name}" (
            pkgs.writeText "seventh-${name}" (lib.boolToString (check name l))
          )
        ) lists
        // {
          seventh-toplevel =
            let
              s = flake.nixosConfigurations.seventh;
            in
            assert expect "the seed fails no assertion (${toString (failing s.config)})" (
              failing s.config == [ ]
            );
            assert expect "the seed's toplevel evaluates" (
              lib.hasInfix "-nixos-system-seventh-" s.config.system.build.toplevel.drvPath
            );
            pkgs.writeText "seventh-toplevel" (
              builtins.unsafeDiscardStringContext s.config.system.build.toplevel.drvPath
            );
          seventh-deploy-node =
            let
              nodes = lib.attrNames flake.deploy.nodes;
            in
            assert expect "seventhFlake has a deploy node for the seed" (lib.elem "seventh" nodes);
            assert expect "seventhFlake's deploy nodes are this flake's and the seed" (
              nodes == lib.sort lib.lessThan (lib.attrNames config.flake.deploy.nodes ++ [ "seventh" ])
            );
            pkgs.writeText "seventh-deploy-node" "ok";
          seventh-unpinned =
            let
              f = failing config.flake.seventhUnpinned.nixosConfigurations.seventh.config;
            in
            assert expect "the seed without ssh_known_hosts fails, naming the file (${toString f})" (
              lib.any (
                m: lib.hasInfix "no host key pinned at" m && lib.hasInfix "seventh-host-unpinned/ssh_known_hosts" m
              ) f
            );
            pkgs.writeText "seventh-unpinned" "ok";
        }
      );
    };
}
