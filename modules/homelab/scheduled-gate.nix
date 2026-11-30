# The full nixos:qa the pre-push hook owes, a few times a day on origin/main when it has moved (pkgs/scheduled-gate), as
# the owner from its own clone of the public repo, queued behind any build by the heavy-work lock. Records go to Loki
# (mode=scheduled); its textfile feeds ScheduledGateRed and ScheduledGateOverdue (monitoring/rules/shipping.nix).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.scheduledGate;
  user = config.sam.profile.username;
  dir = "/var/lib/scheduled-gate";
  metrics = "${dir}/metrics";
  runner = pkgs.callPackage ../../pkgs/scheduled-gate/package.nix { };
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  options.homelab.scheduledGate.enable = lib.mkEnableOption "the scheduled full gate on nixos-config's main";

  config = lib.mkIf cfg.enable {
    services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${metrics}" ];
    systemd = {
      # node-exporter counts a missing directory as a textfile scrape error until the first run
      tmpfiles.rules = [ "d ${metrics} 0755 ${user} - -" ];
      services.scheduled-gate = {
        description = "The full nixos:qa on nixos-config's origin/main, when it has moved";
        # the tests run the system's and the owner's tools, as from a login shell
        path = [
          config.nix.package
          pkgs.git
          pkgs.devenv
          "/run/wrappers"
          "/etc/profiles/per-user/${user}"
          "/run/current-system/sw"
        ];
        environment = {
          HOME = "/home/${user}";
          # nixos:qa's check-tuning step reads the fleet's 7 days of gate-step records from Loki, not the local spool
          LOKI_ADDR = config.sam.fleet.listeners.loki.url;
        };
        serviceConfig = {
          Type = "oneshot";
          User = user;
          ExecStart = lib.escapeShellArgs [
            (lib.getExe runner)
            "--repo"
            "https://github.com/sammasak/nixos-config.git"
            "--state"
            dir
            "--metrics"
            "${metrics}/scheduled-gate.prom"
          ];
          StateDirectory = "scheduled-gate";
          StateDirectoryMode = "0755";
          # a wait behind another heavy job, then a 20 to 40 minute gate; a run killed here records nothing, so the
          # next timer run gates that head again
          TimeoutStartSec = "8h";
          Nice = 10;
        };
      };
      timers.scheduled-gate = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          # 8 h apart: ScheduledGateOverdue's 18 h (modules/homelab/monitoring/shipping-policy.json) lets one run be
          # missed (scripts/test-scheduled-gate.py holds the two together); why three: goals.md, Check tuning
          OnCalendar = "*-*-* 03,11,19:20:00";
          Persistent = true;
        };
      };
    };

  };
}
