# NixOS options that the Home Manager modules beside it read through osConfig.
{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  profile = config.sam.profile;
in
{
  options.sam = {
    herdr.trustedDirs = mkOption {
      type = types.listOf (types.strMatching "/[A-Za-z0-9_./-]*");
      default = [ ];
      example = [
        "/home/lukas/nixos-config"
        "/home/lukas/.cache/wt"
      ];
      description = "Directories whose Claude Code trust dialog is pre-accepted in `~/.claude.json`, besides the `$HOME` every host trusts; the trust covers their subdirectories too.";
    };

    claude = {
      bulkReader = {
        enable = mkOption {
          type = types.bool;
          default = false;
          description = ''
            Register the skills input's shunt PreToolUse hooks in Claude Code: a
            whole-file Read, or a cat/head/tail of a file, estimated over `minTokens`
            tokens (source code and instruction files excepted) is redirected once to the bulk-reader skill (its `bulk-read.sh`, a
            headless `claude -p` summary). Registers nothing while the skills pin
            lacks the hooks. A developer environment's guest does not inherit it
            from its host (CLAUDE.md, Claude Code, Bulk reader).
          '';
        };
        spillOutput = mkOption {
          type = types.bool;
          default = true;
          description = "With `enable`: also register the PostToolUse hook that saves a successful Bash output over 12000 chars to a log under ~/.cache/claude-spill and hands the session a head and tail excerpt with the path.";
        };
        minTokens = mkOption {
          type = types.nullOr types.ints.positive;
          default = null;
          description = "`SHUNT_MIN_TOKENS`, the estimated token count a read must exceed to be redirected; null leaves the skills default (8000).";
        };
        model = mkOption {
          type = types.nullOr (types.strMatching "[A-Za-z0-9._-]+");
          default = null;
          description = "`SHUNT_MODEL`, the model bulk-read.sh asks; null leaves the skills default (haiku).";
        };
      };

      nightlyRetro.enable = mkOption {
        type = types.bool;
        default = false;
        description = "23:00 user timer that closes the previous retro-* workspaces it created once their agent is idle, then opens a Herdr workspace `retro-<MMDD>` and runs Claude (Fable) in plan mode on nightly-retro.md beside this file, through the host's anthropic egress proxy (services.devEnvironments.hostEgress), holding only its placeholder token, and starts a transient waiter unit `claude-nightly-retro-close-<workspace>` (systemd-run) that closes only that workspace once its agent is done, within 12 hours. Fable reviews the last 24 hours, posts to nixos-config#1195 and sends a summary to the coordinator pane as data. One run a day on the owner's Claude allowance.";
      };

      memorySync.enable = mkOption {
        type = types.bool;
        default = false;
        description = "Hourly user timer that commits and pushes `~/.claude/projects/-home-<user>/memory`, a clone of sammasak/claude-memory; it refuses a commit whose staged files match a secret pattern.";
      };

      autoCompactWindow = mkOption {
        type = types.nullOr (types.ints.between 100000 1000000);
        default = null;
        example = 300000;
        description = "Claude Code's `autoCompactWindow` setting: a session compacts its context at this many tokens (2.1.300 takes 100000 to 1000000, capped by the model's own window); null leaves Claude's default. A developer environment's guest does not inherit it from its host.";
      };

      telemetry = {
        enable = mkOption {
          type = types.bool;
          default = profile.nativeOtel;
          defaultText = lib.literalExpression "config.sam.profile.nativeOtel";
          description = ''
            Claude Code exports OTLP metrics and events (no prompt or tool content) to
            `endpoint`, the native-otel-relay that adds the gateway token,
            and registers the skills input's emit-work-ref.sh hook once the pin carries it.
            A developer environment gets it from its host's otel egress, which forwards to that relay.
          '';
        };
        endpoint = mkOption {
          type = types.strMatching "http://[0-9.]+:[0-9]+";
          default = "http://127.0.0.1:4319";
          description = "Where Claude Code, its hooks and Codex send OTLP: the local native-otel-relay, or in a developer environment its host's otel egress on the veth host address.";
        };
        resourceAttributes = mkOption {
          type = types.attrsOf (types.strMatching "[A-Za-z0-9._-]+");
          default = {
            "host.name" = lib.toLower profile.hostname;
          };
          defaultText = lib.literalExpression ''{ "host.name" = lib.toLower config.sam.profile.hostname; }'';
          description = "`OTEL_RESOURCE_ATTRIBUTES` of the export, also `HARNESS_RESOURCE_ATTRIBUTES` for the hook.";
        };
      };
    };
  };

  config.assertions = [
    (
      let
        inherit (config.sam.profile) devTools nativeOtel;
        claudeOtel = config.sam.claude.telemetry.enable;
        codexOtel = devTools && (nativeOtel || claudeOtel);
        hm =
          config.home-manager.users.${config.sam.profile.username}
            or (throw "${config.networking.hostName}: home-manager.users.${config.sam.profile.username} is not set (fleetHome in flake-modules/nixos-configurations.nix); modules/programs/cli/claude-code/options.nix reads it");
        env = hm.programs.claude-code.settings.env or { };
        # The rollback (docs/native-otel-canary.md) is nativeOtel = false with sam.claude.telemetry at its default:
        # every surface off. Checked both ways: a surface whose option path moves fails where it is on, not passes as gone.
        surfaces = {
          "the native-otel-relay unit" = {
            present = config.systemd.services ? native-otel-relay;
            want = nativeOtel;
          };
          "the sops secret native_otlp_auth" = {
            present = (config.sops.secrets or { }) ? native_otlp_auth;
            want = nativeOtel;
          };
          "Claude's telemetry env (OTEL_*, HARNESS_*, CLAUDE_CODE_ENABLE_TELEMETRY)" = {
            present = lib.any (
              k: lib.hasPrefix "OTEL_" k || lib.hasPrefix "HARNESS_" k || k == "CLAUDE_CODE_ENABLE_TELEMETRY"
            ) (builtins.attrNames env);
            want = devTools && claudeOtel;
          };
          "Claude's DISABLE_TELEMETRY = \"1\"" = {
            present = (env.DISABLE_TELEMETRY or null) == "1";
            want = devTools && !claudeOtel;
          };
          # Not Codex's [otel] stanza: config.toml's text forces chromium and playwright-mcp.
          # `? text`, not the text: only native-otel.nix's script carries one, and reading it forces pkgs.codex.
          "the OTEL_ codex wrapper" = {
            present = lib.any (p: (p.pname or p.name or "") == "codex" && p ? text) hm.home.packages;
            want = codexOtel;
          };
        };
        wrong = lib.attrNames (lib.filterAttrs (_: s: s.present != s.want) surfaces);
      in
      {
        assertion = wrong == [ ];
        message = "sam.profile.nativeOtel = ${lib.boolToString nativeOtel}, sam.claude.telemetry.enable = ${lib.boolToString claudeOtel}: ${
          lib.concatMapStringsSep ", " (
            n: "${n} is ${if surfaces.${n}.present then "present" else "missing"}"
          ) wrong
        }.";
      }
    )
  ];
}
