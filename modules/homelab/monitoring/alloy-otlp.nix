# The harnesses' OTLP intake behind otlp.sammasak.dev, a fragment of the host's one Alloy (../alloy.nix): sanitized
# metrics to Prometheus through a durable queue, logs to Loki. The session sum is per process.
{
  config,
  lib,
  ...
}:
let
  cfg = config.homelab.alloyOtlp;
  inherit (config.sam.fleet) hosts listeners;
  unsafeNames = lib.filter (n: builtins.match "[a-z0-9-]+" (lib.toLower n) == null) (
    lib.attrNames hosts
  );
  metrics =
    map (n: "codex.${n}") [
      "api_request"
      "api_request.duration_ms"
      "sse_event"
      "sse_event.duration_ms"
      "tool.call"
      "tool.call.duration_ms"
      "turn.token_usage"
    ]
    ++ map (n: "claude_code.${n}") [
      "token.usage"
      "cost.usage"
      "session.count"
      "active_time.total"
      "code_edit_tool.decision"
    ];
in
{
  imports = [ ../alloy.nix ];

  options.homelab.alloyOtlp = {
    enable = lib.mkEnableOption "the harnesses' OTLP intake on loopback, behind the edge's Caddy";
    metrics = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      default = metrics;
      defaultText = lib.literalMD "the Codex and Claude Code metrics the intake forwards";
      description = "The OTLP metric names the intake forwards to Prometheus, every other is dropped; derived, not set.";
    };
    configFile = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = config.homelab.alloy.files.otlp;
      defaultText = lib.literalExpression "config.homelab.alloy.files.otlp";
      description = "The rendered fragment, for the tests that run it; derived, not set.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.alloy = {
      enable = true;
      environmentFile = config.sops.templates."alloy-otlp.env".path;
    };

    homelab.alloy = {
      fragments.otlp =
        lib.replaceStrings
          [ "@otlp@" "@metrics@" "@prometheus@" "@loki@" "@hosts@" ]
          [
            "127.0.0.1:${toString config.sam.fleet.otlpPort}"
            (lib.concatMapStringsSep "|" (lib.replaceStrings [ "." ] [ "\\\\." ]) metrics)
            listeners.prometheus.url
            config.sam.fleet.loki.url
            # host.name is kept only for a fleet host, lower-cased as Claude Code reports it; any other becomes "other"
            (lib.concatMapStringsSep "|" lib.toLower (lib.attrNames hosts))
          ]
          (builtins.readFile ./alloy-otlp.alloy);
      # the fleet address would fail to bind while acer's Wi-Fi lease is missing; the firewall admits black-pi alone
      address = "0.0.0.0";
      inherit (listeners.alloy-http) port;
      # otelcol.processor.deltatocumulative and otelcol.processor.interval are experimental components
      stabilityLevel = "experimental";
      memoryMiB = 512;
    };

    sops.templates."alloy-otlp.env" = {
      content = "OTLP_BEARER_TOKEN=${config.sops.placeholder.native_otlp_auth}\n";
      restartUnits = [ "alloy.service" ];
    };

    assertions = [
      {
        # the names go into the host.name alternation unescaped
        assertion = unsafeNames == [ ];
        message = "modules/homelab/monitoring/alloy-otlp.nix: every sam.fleet host name, lower-cased, is [a-z0-9-]+ (not: ${toString unsafeNames}).";
      }
      {
        assertion = config.sops.secrets ? native_otlp_auth;
        message = "modules/homelab/monitoring/alloy-otlp.nix: the bearer token is the relay's native_otlp_auth; set sam.profile.nativeOtel.";
      }
      {
        assertion = config.networking.hostName == config.sam.fleet.edge;
        message = "modules/homelab/monitoring/alloy-otlp.nix: the intake runs on ${config.networking.hostName}, but sam.fleet.edge is ${config.sam.fleet.edge}, whose Caddy proxies otlp.sammasak.dev to loopback.";
      }
      {
        assertion = listeners.alloy-http.host == config.networking.hostName;
        message = "modules/homelab/monitoring/alloy-otlp.nix: Prometheus scrapes the intake at sam.fleet.listeners.alloy-http, whose host is ${listeners.alloy-http.host}, not ${config.networking.hostName}.";
      }
      {
        assertion = lib.all (i: i == "lo") config.networking.firewall.trustedInterfaces;
        message = "modules/homelab/monitoring/alloy-otlp.nix: trust only loopback: a trusted interface reaches the metrics port ${toString listeners.alloy-http.port} and the OTLP intake ${toString config.sam.fleet.otlpPort} whatever the firewall admits.";
      }
    ];
  };
}
