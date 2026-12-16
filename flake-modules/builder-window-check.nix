{ config, lib, ... }:
let
  condition =
    host:
    config.flake.nixosConfigurations.${host}.config.systemd.services.nix-builder-window.serviceConfig.ExecCondition;
  open = [
    "2026-12-16 08:30:00"
    "2026-12-16 12:00:00"
    "2026-12-18 20:59:59"
  ];
  shut = [
    "2026-12-16 08:29:59"
    "2026-12-16 21:00:00"
    "2026-12-16 21:00:01"
    "2026-12-16 23:00:00"
    "2026-12-18 21:00:00"
    "2026-12-19 12:00:00"
    "2026-12-20 10:00:00"
  ];
  cases =
    host:
    lib.concatMapStrings (t: ''
      ${condition host} "${t}" || { echo "FAIL ${host} $TZ: closed at ${t}"; exit 1; }
    '') open
    + lib.concatMapStrings (t: ''
      if ${condition host} "${t}"; then echo "FAIL ${host} $TZ: open at ${t}"; exit 1; fi
    '') shut;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        builder-window = pkgs.runCommand "builder-window" { TZDIR = "${pkgs.tzdata}/share/zoneinfo"; } ''
          for TZ in UTC Europe/Stockholm; do
            export TZ
            ${cases "lenovo"}
            ${cases "acer-swift"}
          done
          echo "PASS (UTC, Europe/Stockholm): open Mon-Fri 08:30-20:59, shut at 21:00, before 08:30 and at weekends" > $out
          cat $out
        '';
      };
    };
}
