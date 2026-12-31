{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  inherit (config.sam.fleet) edge hosts;
  cfg = config.homelab.fleetStatus;
  systemctl = lib.getExe' config.systemd.package "systemctl";
  key =
    command:
    ''restrict,from="${
      lib.concatStringsSep "," ([ hosts.${edge}.address ] ++ hosts.${edge}.extraAddresses)
    }",command="${command}" ${config.programs.ssh.knownHosts.${edge}.publicKey}'';
  users = lib.mapAttrs' (check: command: {
    name = "fleet-status-${check}";
    value = {
      isSystemUser = true;
      group = "fleet-status";
      shell = pkgs.bash;
      openssh.authorizedKeys.keys = [ (key command) ];
    };
  }) cfg.checks;
in
{
  options.homelab.fleetStatus.checks = mkOption {
    type = types.attrsOf types.str;
    readOnly = true;
    default = {
      uptime = lib.getExe' pkgs.procps "uptime";
      failed = "${systemctl} --failed --no-pager --plain";
      generation = "${lib.getExe' pkgs.coreutils "readlink"} /run/current-system";
      factory = "${lib.getExe' pkgs.gnugrep "grep"} -hsE '^factory_(state_items|slots|free_slots|wip_batches|pr_awaiting_live|unattended_merges_total|prs_merged_24h|pick_)' /var/lib/factory-outcomes/factory.prom /var/lib/herdr-metrics/factory-pick.prom";
    };
    description = "The read-only status checks the assistant's host (sam.fleet.edge) runs here over SSH: one system user fleet-status-<check> per check, whose only key is the edge's host key with from= its LAN address, restrict, and command= this fixed command, so the client's command line never reaches a shell (docs/adr/0107-assistant-fleet-status.md).";
  };

  config = {
    users = {
      groups.fleet-status = { };
      inherit users;
    };
    services.openssh.settings.AllowUsers = lib.attrNames users;

    assertions = [
      {
        assertion = lib.all (
          n:
          config.users.users.${n}.openssh.authorizedKeys.keys == users.${n}.openssh.authorizedKeys.keys
          && config.users.users.${n}.openssh.authorizedKeys.keyFiles == [ ]
          && config.users.users.${n}.extraGroups == [ ]
          && !config.users.users.${n}.isNormalUser
        ) (lib.attrNames users);
        message = "modules/homelab/fleet-status.nix: each fleet-status-<check> user holds only ${edge}'s host key with restrict, from= and its fixed command=, no key file and no extra group (no wheel, no systemd-journal).";
      }
      {
        assertion =
          !lib.any (c: lib.hasInfix "$" c || lib.hasInfix "SSH_ORIGINAL_COMMAND" c) (
            lib.attrValues cfg.checks
          );
        message = "modules/homelab/fleet-status.nix: a check's command expands a variable; the client's command line (SSH_ORIGINAL_COMMAND) must never reach it.";
      }
      {
        assertion =
          !lib.any (r: lib.any (u: lib.elem u (r.users or [ ])) (lib.attrNames users)) (
            config.security.sudo.extraRules or [ ]
          );
        message = "modules/homelab/fleet-status.nix: a fleet-status-<check> user has a sudo rule; the assistant's status reach is read-only.";
      }
    ];
  };
}
