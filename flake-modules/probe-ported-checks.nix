{
  config,
  lib,
  self,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  lenovo = hosts.lenovo.config;
  acer = hosts.acer-swift.config;
  failing = c: map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  extend = host: modules: (hosts.${host}.extendModules { inherit modules; }).config;
  sections = {
    caddy-edge = {
      caddy = lib.getExe acer.services.caddy.package;
      inherit (acer.services.caddy) configFile enableReload;
      sites = {
        herman = "${hosts.acer-swift.pkgs.hermanWeb}";
      };
      fleet = lib.mapAttrs (_: h: h.address) acer.sam.fleet.hosts;
      ntfyPort = acer.sam.fleet.ntfy.port;
      edgeMetrics = {
        address = acer.sam.fleet.hosts.${acer.sam.fleet.listeners.edge-metrics.host}.address;
        inherit (acer.sam.fleet.listeners.edge-metrics) port;
      };
      rewrites = lenovo.homelab.dns.rewrites;
      prometheusConfig = hosts.black-pi.config.services.prometheus.configText;
      cert = { inherit (acer.security.acme.certs."sammasak.dev") directory extraDomainNames; };
      failing.acer = failing acer;
    };
    journal-collector =
      let
        facts =
          c:
          builtins.fromJSON (
            builtins.unsafeDiscardStringContext (
              builtins.toJSON {
                enable = c.homelab.journalCollector.enable or false;
                hostName = c.networking.hostName;
                memoryBudget = (c.sam.memory.ram or null) != null;
                alloy = c.services.alloy.enable;
                config = c.homelab.alloy.fragments.journal or null;
                execStart = c.systemd.services.alloy.serviceConfig.ExecStart or null;
                checks = map (d: d.name) c.system.checks;
                flags = c.services.alloy.extraFlags;
                environmentFile = c.services.alloy.environmentFile;
                unit = lib.genAttrs [ "onFailure" "startLimitIntervalSec" "startLimitBurst" ] (
                  n: c.systemd.services.alloy.${n} or null
                );
                configPath = c.services.alloy.configPath;
                service = lib.genAttrs [
                  "ExecStartPost"
                  "TimeoutStartSec"
                  "MemoryMax"
                  "MemorySwapMax"
                  "RestartSec"
                  "LoadCredential"
                  "EnvironmentFile"
                ] (n: c.systemd.services.alloy.serviceConfig.${n} or null);
                failed = c.systemd.services.alloy-failed.script or null;
              }
            )
          );
      in
      {
        hosts = lib.mapAttrs (_: h: facts h.config) hosts;
        deployNodes = builtins.attrNames config.flake.deploy.nodes;
        refused = {
          noFragment = failing (
            extend "black-pi" [ ({ lib, ... }: { homelab.alloy.fragments = lib.mkForce { }; }) ]
          );
          badName = failing (extend "black-pi" [ { homelab.alloy.fragments."a/b" = ""; } ]);
          otlpOffEdge = failing (
            extend "lenovo" [
              "${self}/modules/homelab/monitoring/alloy-otlp.nix"
              { homelab.alloyOtlp.enable = true; }
            ]
          );
        };
        merged = {
          acerLevel =
            (extend "acer-swift" [ { homelab.alloy.stabilityLevel = "public-preview"; } ])
            .homelab.alloy.stabilityLevel;
          msi =
            lib.getAttrs [ "stabilityLevel" "memoryMiB" "address" ]
              (extend "msi-ms7758" [
                {
                  homelab.alloy = {
                    stabilityLevel = "public-preview";
                    memoryMiB = 300;
                    address = "127.0.0.1";
                  };
                }
                {
                  homelab.alloy = {
                    stabilityLevel = "generally-available";
                    memoryMiB = 200;
                    address = "0.0.0.0";
                  };
                }
              ]).homelab.alloy;
          budgeted =
            let
              s =
                (extend "msi-ms7758" [
                  {
                    sam.memory.ram = "64G";
                    homelab.alloy.memoryMiB = 300;
                  }
                ]).systemd.services.alloy.serviceConfig;
            in
            lib.genAttrs [ "MemoryMax" "MemorySwapMax" ] (n: s.${n} or null);
        };
        seeded = facts (
          extend "msi-ms7758" [
            (
              { lib, ... }:
              {
                homelab.journalCollector.enable = lib.mkForce false;
                services.alloy.enable = lib.mkForce false;
              }
            )
          ]
        );
      };
    known-hosts = {
      pinned = {
        lenovo = lenovo.programs.ssh.knownHosts;
        acer-swift = acer.programs.ssh.knownHosts;
      };
      knownHostsFile = lenovo.environment.etc."ssh/ssh_known_hosts".text;
      sshConfig = lib.mapAttrs (_: c: c.environment.etc."ssh/ssh_config".text) {
        inherit lenovo;
        acer-swift = acer;
      };
      sshOpts = lib.mapAttrs (_: n: n.sshOpts) (
        lib.getAttrs [ "lenovo" "acer-swift" "black-pi" ] config.flake.deploy.nodes
      );
      sops =
        let
          files = c: lib.mapAttrs (_: s: lib.removePrefix "${self}/" (toString s.sopsFile)) c.sops.secrets;
        in
        {
          hosts = builtins.mapAttrs (_: h: {
            inherit (h.config.networking) hostName;
            files = files h.config;
            keys = lib.mapAttrs (_: s: { inherit (s) key format; }) h.config.sops.secrets;
            age = { inherit (h.config.sops.age) sshKeyPaths keyFile generateKey; };
            gnupg = { inherit (h.config.sops.gnupg) home sshKeyPaths; };
          }) hosts;
          seeded = files (
            extend "black-pi" [ ({ lib, ... }: { sam.profile.nativeOtel = lib.mkForce true; }) ]
          );
        };
      deployNodes = builtins.attrNames config.flake.deploy.nodes;
      fleet = lenovo.sam.fleet.hosts;
      failing = {
        lenovo = failing lenovo;
        unpinned = failing (
          extend "lenovo" [
            (
              { lib, ... }:
              {
                programs.ssh.knownHosts = lib.mkForce (removeAttrs lenovo.programs.ssh.knownHosts [ "asus-b460m" ]);
              }
            )
          ]
        );
        uncached = failing (
          extend "black-pi" [ ({ lib, ... }: { sam.storeCache.enable = lib.mkForce true; }) ]
        );
      };
      roles = lib.mapAttrs (_: h: h.config.sam.profile.roles) hosts;
    };
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      run =
        name: inputs': facts:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.python3 ] ++ inputs';
            facts = builtins.toJSON facts;
            passAsFile = [ "facts" ];
          }
          ''
            python3 ${self}/scripts/test-${name}.py "$factsPath"
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        caddy-edge = run "caddy-edge" [ pkgs.openssl ] sections.caddy-edge;
        journal-collector = run "journal-collector" [ ] sections.journal-collector;
        ssh-known-hosts =
          pkgs.runCommand "ssh-known-hosts"
            {
              nativeBuildInputs = with pkgs; [
                python3
                openssh
                ssh-to-age
                just
                gawk
                bash
                jq
              ];
              facts = builtins.toJSON sections.known-hosts;
              passAsFile = [ "facts" ];
            }
            ''
              cp -r ${self} repo
              chmod -R u+w repo
              patchShebangs --build repo/scripts >/dev/null
              cd repo && python3 scripts/test-ssh-known-hosts.py "$factsPath" && cd ..
              touch $out
            '';
      };
    };
}
