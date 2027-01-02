{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  seed =
    host: facts: script: planted: module:
    let
      c = hosts.${host}.config;
    in
    pkgs:
    hosts.${host}._module.args.factsCheck pkgs "${facts}-seed-${host}" script (
      (lib.findFirst (d: d.name == "${facts}-check") { }
        (hosts.${host}.extendModules { modules = [ (module c) ]; }).config.system.checks
      ).facts
      // {
        inherit planted;
      }
    );
  seeds = {
    ssh-pins-seed-lenovo =
      seed "lenovo" "ssh-pins" ../modules/core/test-ssh-pins.py [ "loopback" "open" "unpinned" ]
        (c: {
          programs.ssh.knownHosts = {
            asus-b460m.publicKey = lib.mkForce c.programs.ssh.knownHosts.github.publicKey;
            loopback = {
              hostNames = [ "localhost" ];
              inherit (c.programs.ssh.knownHosts.github) publicKey;
            };
          };
          programs.ssh.extraConfig = lib.mkBefore ''
            Host *
              StrictHostKeyChecking accept-new
          '';
        });
    caddy-edge-seed-acer-swift =
      seed "acer-swift" "caddy-edge" ../modules/homelab/test-caddy-edge.py
        [
          "admin"
          "forward-auth"
          "framing"
          "llm-gateway"
          "native-oidc"
          "otlp"
          "outpost-checks"
          "probe"
          "routes"
        ]
        (
          c:
          let
            inherit ((lib.findFirst (d: d.name == "caddy-edge-check") { } c.system.checks).facts)
              domain
              backends
              ;
          in
          {
            services.caddy = {
              globalConfig = lib.mkForce (
                builtins.replaceStrings [ "unix//run/caddy/admin.sock|0200" ] [ "localhost:2019" ]
                  c.services.caddy.globalConfig
              );
              virtualHosts = {
                "chat.${domain}".extraConfig = lib.mkForce (
                  "import authentik\n" + c.services.caddy.virtualHosts."chat.${domain}".extraConfig
                );
                "grafana.${domain}".extraConfig = lib.mkForce "reverse_proxy ${backends.grafana}";
                "otlp.${domain}".extraConfig = lib.mkForce "reverse_proxy ${backends.otlp}";
                "llm-gateway.${domain}".extraConfig = lib.mkForce "reverse_proxy ${backends.llm-gateway}";
                "stray.${domain}" = {
                  useACMEHost = domain;
                  extraConfig = "respond 200";
                };
              };
            };
          }
        );
    journal-collector-seed-msi-ms7758 =
      seed "msi-ms7758" "journal-collector" ../modules/homelab/test-journal-collector.py
        [
          "private"
          "secret"
          "source"
        ]
        (c: {
          homelab.alloy.fragments.journal = lib.mkForce (
            builtins.replaceStrings [ "authentik[.]service|" ] [ "" ] c.homelab.alloy.fragments.journal
            + ''
              local.file "token" {
                filename = "/run/secrets/token"
              }
            ''
          );
        });
  };
  seeded =
    lib.concatMapAttrs
      (
        name: on:
        lib.listToAttrs (
          map (
            host:
            lib.nameValuePair "${name}-${host}" (
              assert lib.elem name hosts.${host}._module.args.seededChecks;
              hosts.${host}.config.sam.checks.${name}
            )
          ) on
        )
      )
      {
        adguard-dns = [ "lenovo" ];
        dual-boot = [
          "asus-b460m"
          "msi-ms7758"
        ];
        edge-inside-names = [ "acer-swift" ];
      };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (lib.mapAttrs (_: s: s pkgs) seeds // seeded);
    };
}
