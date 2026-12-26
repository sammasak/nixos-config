{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  services = acer.systemd.services;
  package = services.authentik-worker.serviceConfig.WorkingDirectory;
  python = lib.head (lib.splitString " " services.authentik-migrate.serviceConfig.ExecStart);
  script = ../scripts/test-authentik-library.py;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        authentik-library = pkgs.runCommand "authentik-library" { nativeBuildInputs = [ pkgs.ruff ]; } ''
          export HOME="$TMPDIR/home" PYTHONDONTWRITEBYTECODE=1 AUTHENTIK_LOG_LEVEL=warning
          mkdir -p "$HOME" "$TMPDIR/runtime"
          ruff check --isolated --no-cache --select E4,E7,E9,F,B ${script}
          ${python} -I ${script} ${package} "$TMPDIR/runtime" ${acer.services.postgresql.package}/bin > probe.jsonl || {
            cat probe.jsonl
            exit 1
          }
          grep -Fx '{"seeded_leak_caught": true}' probe.jsonl
          cat probe.jsonl
          touch "$out"
        '';
      };
    };
}
