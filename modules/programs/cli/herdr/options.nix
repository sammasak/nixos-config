# NixOS options that default.nix and ../coordinator-wakeup.nix, Home Manager modules, read through osConfig.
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
          `claude` and the unattended Coordinator are unchanged, and a host
          running `coordinatorWakeup` cannot be a worker host.
        '';
      };
    };

    coordinatorWakeup = {
      enable = mkOption {
        type = types.bool;
        default = false;
        description = "Run `coord:changed` on a user timer and start one spend-capped headless Coordinator session only when it prints an actionable change; also schedules `coord:report:daily` (daily) and the bi-weekly report run (Mondays of even ISO weeks). Only on the coordinator host (declares `machines`, not a `worker`), asserted.";
      };
      interval = mkOption {
        type = types.strMatching "(1[5-9]|2[0-9]|30)min";
        default = "20min";
        description = "Pause between two `coord:changed` runs (systemd `OnUnitInactiveSec`), 15min to 30min; one run makes no model call: `coord:changed` costs about 0.6 s and 80 MB, plus the approved-issue dispatch (one search, one read per newly approved issue, at most five `pool:start` evaluations, bounded to 10 min).";
      };
      wakeMaxPerHour = mkOption {
        type = types.ints.positive;
        default = 2;
        description = "Wake sessions (headless Coordinator, model calls) started in any sliding hour; a pending change past it waits for the next free slot.";
      };
      wakeMinGapSeconds = mkOption {
        type = types.ints.unsigned;
        default = 1800;
        description = "Seconds between the starts of two wake sessions; 0 leaves only `wakeMaxPerHour`.";
      };
      quietFrom = mkOption {
        type = types.strMatching "([01][0-9]|2[0-3]):[0-5][0-9]";
        default = "21:00";
        description = "Local time from which no wake session starts (the check still runs and keeps actionable changes pending); equal to `quietUntil` disables the quiet hours.";
      };
      quietUntil = mkOption {
        type = types.strMatching "([01][0-9]|2[0-3]):[0-5][0-9]";
        default = "08:30";
        description = "Local time at which wake sessions may start again after `quietFrom`.";
      };
      maxBudgetUsd = mkOption {
        type = types.strMatching "[0-9]+([.][0-9]+)?";
        default = "1.00";
        description = "Spend cap for one wake-up session (`claude --max-budget-usd`).";
      };
      mayApprove = mkOption {
        type = types.bool;
        default = false;
        description = "Owner delegation (skills `coordinator.mayApprove`): the Coordinator may add the authorizing label to the owner's own issues; needs `approvalDecision`.";
      };
      approvalDecision = mkOption {
        type = types.nullOr (
          types.strMatching "https://github\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*#issuecomment-[1-9][0-9]*"
        );
        default = null;
        description = "URL of the issue comment quoting the owner's decision that `mayApprove` rests on (skills `coordinator.approvalDecision`).";
      };
      mayDeploy = mkOption {
        type = types.bool;
        default = false;
        description = "Owner switch: `coordinator-act deploy:host` from the interactive Coordinator also runs a chat-order issue the Coordinator opened (a `gh:issue` done line in its audit log, `needs-live`, the owner's line under `Owner order (chat, <RFC 3339>):`) without `approved`; never from the wake-up unit. Needs `deployDecision`.";
      };
      deployDecision = mkOption {
        type = types.nullOr (
          types.strMatching "https://github\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*#issuecomment-[1-9][0-9]*"
        );
        default = null;
        description = "URL of the issue comment quoting the owner's decision that `mayDeploy` rests on; the result comment of every chat-order deploy cites it.";
      };
      panes = mkOption {
        type = types.listOf types.str;
        default = [ ];
        example = [ "lenovo-21CB001PMX/wM:p1" ];
        description = "The Coordinator's own panes as host/agent_id (skills `coordinator.panes`): never workers for the idle wake, never handoff targets.";
      };
      interactiveQuietSeconds = mkOption {
        type = types.nullOr types.ints.unsigned;
        default = null;
        example = 600;
        description = "Skills `coordinator.interactiveQuietSeconds`: no wake session while a Coordinator pane (`panes`) works or worked within this many seconds, so the timer never races the owner's session; null passes nothing (the skills default, off). Needs a skills pin that declares the option.";
      };
      poolHost = mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "acer-swift";
        description = "The ssh host whose `exec-pool` CLI (modules/homelab/exec-pool.nix) holds the queue: this host gets an `exec-pool` that runs it there as the same user, and skills `coordinator.poolCommand` names it. Required with `enable`: the Coordinator dispatches only as pool sessions.";
      };
    };
  };

  config.assertions = [
    {
      assertion =
        lib.length (lib.unique (map (m: m.label) config.sam.herdr.machines))
        == lib.length config.sam.herdr.machines;
      message = "sam.herdr.machines labels must be unique (herdr --machine addresses a machine by its label).";
    }
    {
      # the unattended Coordinator stays on dontAsk: it must never share a settings.json that skips the bypass dialog;
      # elsewhere the module's coordinatorHost gate would drop the wake-up and report timers without a word
      assertion =
        config.sam.herdr.coordinatorWakeup.enable
        -> (config.sam.herdr.machines != [ ] && !config.sam.herdr.worker.enable);
      message = "sam.herdr.coordinatorWakeup (the wake-up and the coordinator-report timers) runs only on the coordinator host: one that declares sam.herdr.machines and is not a sam.herdr.worker (the Coordinator must not inherit worker permissions).";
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
}
