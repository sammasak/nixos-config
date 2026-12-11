# NixOS options that default.nix, a Home Manager module, reads through osConfig.
{ config, lib, ... }:
let
  inherit (lib) mkOption types;
in
{
  options.sam.herdr = {
    machines = mkOption {
      type = types.listOf (
        types.submodule {
          options = {
            label = mkOption {
              type = types.strMatching "[A-Za-z0-9_][A-Za-z0-9_.-]*";
              description = "Herdr machine label, as in `herdr --machine <label>`.";
            };
            target = mkOption {
              type = types.strMatching "([A-Za-z0-9_.-]+@)?[A-Za-z0-9_.-]+";
              description = "SSH target `[user@]host` behind the label; the user's own key and known_hosts entry must already work.";
            };
          };
        }
      );
      default = [ ];
      description = ''
        Herdr saved machines this host should know: each is added with
        `herdr machine add <target> --label <label> --remote-session default`
        at Home Manager activation when the label is not saved yet (a saved
        label is left as herdr has it, even if the target here changed). Only
        the coordinator host declares its workers; a worker declares nothing
        and so sees its own agents only (docs/herdr.md).
      '';
    };

    alertTriage.enable = lib.mkEnableOption ''
      the alert-triage user unit: `ntfy subscribe` on the page topic, high and
      urgent only, opens a tool-less Sonnet Herdr pane per new alert of a known
      publisher shape and acts on its verdict (modules/programs/cli/herdr/triage.md):
      `coordinator` prompts the Herdr agent named coordinator, `owner` (and a
      coordinator verdict with no such agent) posts to homelab-urgent with the
      fleet token; the ntfy host only
    '';

    worker = {
      enable = mkOption {
        type = types.bool;
        default = false;
        description = ''
          This host runs unattended Claude Code workers started through Herdr
          (skills `coord:spawn`, or `claude-worker` here): they start with
          `--dangerously-skip-permissions` and Claude Code's settings skip its
          acknowledgment dialog (`skipDangerousModePermissionPrompt`), and a
          message the safeguards flag switches models instead of stopping at a
          dialog (`switchModelsOnFlag`, which the Herdr launcher also hands to a
          bypass-mode `claude` on any host). Plain
          `claude` is unchanged.
        '';
      };
    };
  };

  config = {
    systemd.tmpfiles.rules = lib.mkIf config.sam.herdr.alertTriage.enable [
      "d /var/lib/alert-triage-metrics 0755 ${config.sam.profile.username} users -"
    ];
    services.prometheus.exporters.node.extraFlags = lib.mkIf (
      config.sam.herdr.alertTriage.enable && config.services.prometheus.exporters.node.enable
    ) [ "--collector.textfile.directory=/var/lib/alert-triage-metrics" ];

    assertions = [
      {
        assertion =
          !config.sam.herdr.alertTriage.enable
          || (config.sam.profile.devTools && config.networking.hostName == config.sam.fleet.ntfy.host);
        message = "sam.herdr.alertTriage.enable is for the ntfy host (sam.fleet.ntfy.host, ${config.sam.fleet.ntfy.host}) with devTools, which runs Herdr: elsewhere it would subscribe across the LAN or have no Herdr to open a pane in.";
      }
      {
        assertion =
          lib.length (lib.unique (map (m: m.label) config.sam.herdr.machines))
          == lib.length config.sam.herdr.machines;
        message = "sam.herdr.machines labels must be unique (herdr --machine addresses a machine by its label).";
      }
      {
        assertion =
          !config.sam.profile.devTools
          || (
            (config.home-manager.users.${config.sam.profile.username}.systemd.user.services.herdr.Unit.X-SwitchMethod
              or null
            ) == "keep-old"
          );
        message = "a devTools host's Herdr user unit must carry X-SwitchMethod = keep-old, or a switch kills every agent session.";
      }
      {
        assertion =
          !config.sam.profile.devTools
          || (
            (config.home-manager.users.${config.sam.profile.username}.systemd.user.services.herdr.Service.OOMPolicy
              or null
            ) == "continue"
          );
        message = "a devTools host's Herdr user unit must carry OOMPolicy = continue, or one kernel OOM kill stops every agent session.";
      }
    ];
  };
}
