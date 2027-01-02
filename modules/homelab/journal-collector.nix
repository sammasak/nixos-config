{
  config,
  factsCheck,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.journalCollector;
  privateAuthentik = [
    "authentik"
    "authentik-worker"
  ];
  shippedAuthentik = [
    "authentik-backup"
    "authentik-migrate"
    "authentik-offhost"
    "authentik-state-read"
  ];
  unlisted = lib.filter (
    u: lib.hasPrefix "authentik" u && !lib.elem u (privateAuthentik ++ shippedAuthentik)
  ) (lib.attrNames config.systemd.services);
  private = lib.concatStringsSep "|" (
    map (u: "${u}[.]service") privateAuthentik
    ++ [
      "user@[0-9]+[.]service"
      "session"
    ]
  );
  watchdogTopics = lib.optional (
    config.homelab ? clusterWatchdog
  ) config.homelab.clusterWatchdog.topic;
  pageTopic = lib.removePrefix "${config.sam.fleet.ntfy.url}/" config.sam.fleet.pageUrl;
  improvementsTopic = lib.removePrefix "${config.sam.fleet.ntfy.url}/" config.sam.fleet.improvementsUrl;
  coordinatorTopic = lib.removePrefix "${config.sam.fleet.ntfy.url}/" config.sam.fleet.coordinatorUrl;
  alertTopics = lib.unique (
    [
      pageTopic
      improvementsTopic
      coordinatorTopic
      "homelab-owner"
    ]
    ++ watchdogTopics
  );
  platformKinds = [
    "checks-run"
    "coverage"
    "deploy"
    "gate"
    "gate-step"
    "instructions"
    "offload"
    "transition"
  ];
  isAlertTopic = lib.concatMapStringsSep " " (t: "(eq .topic ${builtins.toJSON t})") alertTopics;
  ntfyReceipt = lib.optionalString config.services.ntfy-sh.enable ''

    stage.match {
      selector = ${builtins.toJSON ''{unit="ntfy-sh.service"} |= "\"message\":\"Received message\""''}

      stage.json {
        expressions = {time = "", level = "", topic = "", ntfy_body = "message_body"}
      }

      stage.template {
        source   = "ntfy_keep"
        template = ${builtins.toJSON "{{ if or ${isAlertTopic} }}keep{{ else }}drop{{ end }}"}
      }

      stage.drop {
        source              = "ntfy_keep"
        value               = "drop"
        drop_counter_reason = "ntfy_other_topic"
      }

      stage.json {
        source      = "ntfy_body"
        expressions = {title = "", priority = "", tags = ""}
      }

      stage.template {
        source   = "ntfy_receipt"
        template = ${builtins.toJSON ''{"time":{{ toJson .time }},"level":{{ toJson .level }},"message":"Received message","topic":{{ toJson .topic }},"title":{{ toJson .title }},"priority":{{ with .priority }}{{ . }}{{ else }}null{{ end }},"tags":{{ with .tags }}{{ . }}{{ else }}null{{ end }}}''}
      }

      stage.output {
        source = "ntfy_receipt"
      }
    }

    stage.match {
      selector            = ${builtins.toJSON ''{unit="ntfy-sh.service"} |= "message_body"''}
      action              = "drop"
      drop_counter_reason = "ntfy_body_unparsed"
    }
  '';
  journal = ''
    loki.relabel "journal" {
      forward_to = []

      rule {
        source_labels = ["__journal__systemd_unit"]
        target_label  = "unit"
      }

      rule {
        source_labels = ["unit"]
        regex         = "session-.+\\.scope"
        target_label  = "unit"
        replacement   = "session"
      }

      rule {
        source_labels = ["unit"]
        regex         = "run-.+\\.(scope|service)"
        target_label  = "unit"
        replacement   = "transient"
      }

      rule {
        source_labels = ["unit"]
        regex         = "systemd-coredump@.+\\.service"
        target_label  = "unit"
        replacement   = "systemd-coredump"
      }
    }

    loki.process "drop" {
      forward_to = [loki.write.loki.receiver]

      stage.match {
        selector            = "{unit=~\"(${private})\"}"
        action              = "drop"
        drop_counter_reason = "private_unit"
      }

      stage.match {
        selector            = "{job=\"host-journal\"} |~ \"(lifecycle|bin)/ak |(^|[^A-Za-z0-9_.-])ak[^A-Za-z0-9_.-]+shell|[(]command continued[)]\""
        action              = "drop"
        drop_counter_reason = "ak_command"
      }

      stage.match {
        selector            = "{unit=\"loki.service\"} |~ \"(^| )level=info .*caller=(metrics|engine|roundtrip)[.]go:[0-9]+ .*query=\""
        action              = "drop"
        drop_counter_reason = "loki_query_log"
      }

      stage.match {
        selector            = "{unit=\"loki.service\"} |~ \"(^| )level=info .*caller=table_manager[.]go:[0-9]+ .*msg=\\\\x22get or create table\\\\x22 found=true( |$)\""
        action              = "drop"
        drop_counter_reason = "loki_table_lookup"
      }

      stage.match {
        selector = "{unit=\"dev-env-egress.service\"}"

        stage.json {
          expressions = {level = "", logger = "", status = ""}
        }

        stage.drop {
          source              = "level,logger,status"
          expression          = "^info;http\\.log\\.access\\.[^;]*;[1-3][0-9][0-9]$"
          drop_counter_reason = "egress_access_log"
        }
      }
    ${ntfyReceipt}}

    loki.source.journal "host" {
      forward_to    = [loki.process.drop.receiver]
      relabel_rules = loki.relabel.journal.rules
      max_age       = "72h"
      labels        = {job = "host-journal", host = ${builtins.toJSON config.networking.hostName}}
    }

    loki.relabel "platform" {
      forward_to = []

      rule {
        source_labels = ["__journal_syslog_identifier"]
        regex         = "platform-(.+)"
        target_label  = "kind"
      }
    }

    loki.source.journal "platform" {
      forward_to    = [loki.write.loki.receiver]
      relabel_rules = loki.relabel.platform.rules
      matches       = ${
        builtins.toJSON (lib.concatMapStringsSep " " (k: "SYSLOG_IDENTIFIER=platform-${k}") platformKinds)
      }
      max_age       = "72h"
      labels        = {job = "platform", host = ${builtins.toJSON config.networking.hostName}}
    }

    loki.write "loki" {
      endpoint {
        url                 = ${builtins.toJSON cfg.lokiUrl}
        max_backoff_retries = 0
      }
    }
  '';
in
{
  imports = [
    ./alloy.nix
    ./journal-metrics.nix
  ];
  options.homelab.journalCollector = {
    enable = lib.mkEnableOption "shipping this host's journal to Loki with Alloy";
    lokiUrl = lib.mkOption {
      type = lib.types.strMatching "https?://.+";
      default = "${config.sam.fleet.listeners.loki.url}/loki/api/v1/push";
      defaultText = lib.literalExpression ''"''${config.sam.fleet.listeners.loki.url}/loki/api/v1/push"'';
      description = "Loki push endpoint.";
    };
    alertTopics = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      default = alertTopics;
      defaultText = lib.literalMD "the topics of `sam.fleet.pageUrl`, `sam.fleet.improvementsUrl` and `sam.fleet.coordinatorUrl`, and cluster-watchdog's topic";
      description = "The ntfy topics whose publish lines ship as receipts; derived, not set.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.alloy.enable = true;
    homelab.alloy.fragments.journal = journal;

    system.checks = [
      (factsCheck pkgs "journal-collector" ./test-journal-collector.py {
        inherit (config.networking) hostName;
        fragment = config.homelab.alloy.files.journal;
        planted = [ ];
      })
    ];

    assertions = [
      {
        assertion = config.sam.fleet.hosts ? ${config.networking.hostName};
        message = "modules/homelab/journal-collector.nix: ${config.networking.hostName} has no address in sam.fleet.hosts (modules/core/fleet.nix), so Loki would refuse its journal.";
      }
      {
        assertion =
          !config.services.ntfy-sh.enable
          || lib.hasPrefix "${config.sam.fleet.ntfy.url}/" config.sam.fleet.pageUrl;
        message = "modules/homelab/journal-collector.nix: sam.fleet.pageUrl is not a topic on sam.fleet.ntfy.url, so the ntfy receipt stage would drop every page's receipt.";
      }
      {
        assertion = unlisted == [ ];
        message = "modules/homelab/journal-collector.nix: put ${toString unlisted} in privateAuthentik (never shipped) or shippedAuthentik; a new Authentik unit's lines may carry OAuth codes.";
      }
    ];
  };
}
