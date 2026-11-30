# The host's own journal to Loki through upstream services.alloy. While Loki is away the writer retries forever and its queue
# blocks the reader, so the journal holds the backlog up to max_age. Residual gaps:
# - Alloy stopping or restarting while Loki is away drops its in-memory queue after the 15 s drain timeout (about
#   12 MiB: the 10 MiB send queue plus a batch), since the reader saves its cursor before the send.
# - A crash loop with fewer than 5 start attempts per 600 s never reaches failed, so it pages only once an absence
#   alert exists (P5).
# - dev-env-egress.service: info-level 2xx/3xx Caddy access lines are dropped (72% of msi's volume, one line per
#   proxied request); 4xx, 5xx and all non-access lines are kept. Those kept access lines carry request headers into
#   Loki: X-Claude-Code-Session-Id and user agent in clear, Authorization logged as REDACTED.
# - loki.service: its info-level per-query lines (caller metrics.go, engine.go or roundtrip.go with a query= field) are
#   dropped, most of black-pi's volume since every dashboard refresh logs itself. Lines at warn and error level and
#   every other Loki line are kept; a failed query's own stats line is info, so it goes too.
# - loki.service: routine INFO table-manager lookups with found=true are dropped; creation paths and
#   WARN/ERROR stay. Per-query lines are handled separately above.
# - After a start-limit hit the unit stays failed; recover with `systemctl reset-failed alloy` and a start.
# - Loki is unauthenticated to its allowed sources, so these lines never ship: authentik.service and
#   authentik-worker.service (request lines carry OAuth code and state query strings), user@<uid>.service (every user
#   unit's lines: agent output), login session scopes (sudo's COMMAND= lines) and any line naming `ak`'s
#   command (its shell -c code: PID 1's Started lines, polkit's and sudo's lines, sudo's continuations, any unit).
# - ntfy-sh.service, only where ntfy runs: each publish line (its TRACE "Received message") is cut to a receipt of time,
#   level, topic, title, priority and tags, and kept only for the alert topics; no message body, click or attachment URL
#   ships. A body ntfy cut at 5000 bytes is not JSON, so its receipt carries a null title, priority and tags. Any other
#   ntfy line naming message_body is dropped (ntfy_body_unparsed); every other ntfy line ships.
# - Only this host's own journal is read: with no path, sdjournal opens it SD_JOURNAL_LOCAL_ONLY.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.journalCollector;
  listen = "127.0.0.1:12345";
  # server and worker request lines carry OAuth codes; the assertion refuses an authentik* unit in neither list
  privateAuthentik = [
    "authentik"
    "authentik-worker"
  ];
  shippedAuthentik = [
    # pg_dump to a file and a restore check: counts and errors, no request
    "authentik-backup"
    # Django migrations at start: schema steps, no request
    "authentik-migrate"
    # lenovo pulls the dump over ssh into a file; only errors reach the journal
    "authentik-offhost"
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
  # Alertmanager publishes to the page topic, cluster-watchdog to the one in its unit's NTFY_URL.
  watchdogTopics = lib.optional (config.systemd.services ? cluster-watchdog) (
    lib.removePrefix "${config.sam.fleet.ntfy.url}/" config.systemd.services.cluster-watchdog.environment.NTFY_URL
  );
  pageTopic = lib.removePrefix "${config.sam.fleet.ntfy.url}/" config.sam.fleet.pageUrl;
  alertTopics = lib.unique ([ pageTopic ] ++ watchdogTopics);
  isAlertTopic = lib.concatMapStringsSep " " (t: "(eq .topic ${builtins.toJSON t})") alertTopics;
  # the escaped copy of "message" inside message_body has a space after its colon, so only the top-level field matches.
  # The last match fails closed: an ntfy line the receipt missed (a format change) still names message_body, and so does
  # a receipt whose title does; both are dropped and counted, never shipped.
  # indented by hand: an interpolated '' string keeps none of the block's indentation
  ntfyReceipt = lib.optionalString config.services.ntfy-sh.enable (
    lib.concatMapStrings (l: if l == "" then "\n" else "  ${l}\n") (
      lib.splitString "\n" ''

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
        }''
    )
  );
  # https://grafana.com/docs/alloy/latest/reference/components/loki/loki.source.journal/
  # max_age 72h: spans msi's weekend power-off, equals Loki's retention and stays under its 168h reject_old_samples_max_age.
  configFile = pkgs.writeText "config.alloy" ''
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

    loki.write "loki" {
      endpoint {
        url                 = ${builtins.toJSON cfg.lokiUrl}
        max_backoff_retries = 0
      }
    }
  '';
in
{
  imports = [ ./journal-metrics.nix ];
  options.homelab.journalCollector = {
    enable = lib.mkEnableOption "shipping this host's journal to Loki with Alloy";
    lokiUrl = lib.mkOption {
      type = lib.types.strMatching "https?://.+";
      default = "${config.sam.fleet.loki.url}/loki/api/v1/push";
      defaultText = lib.literalExpression ''"''${config.sam.fleet.loki.url}/loki/api/v1/push"'';
      description = "Loki push endpoint.";
    };
    ntfyUrl = lib.mkOption {
      type = lib.types.strMatching "https?://.+";
      default = config.sam.fleet.pageUrl;
      defaultText = lib.literalExpression "config.sam.fleet.pageUrl";
      description = "ntfy topic URL paged when Alloy fails.";
    };
    alertTopics = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      default = alertTopics;
      defaultText = lib.literalMD "the topic of `sam.fleet.pageUrl` and cluster-watchdog's topic";
      description = "The ntfy topics whose publish lines ship as receipts; derived, not set.";
    };
  };

  options.homelab.failurePages = lib.mkOption {
    type = lib.types.attrsOf (
      lib.types.submodule {
        options = {
          unit = lib.mkOption {
            type = lib.types.str;
            description = "The service whose failure starts the pager.";
          };
          message = lib.mkOption {
            type = lib.types.strMatching ''[^"$`\\]+'';
            description = "The page's text, quoted by the pager's script as is.";
          };
          url = lib.mkOption {
            type = lib.types.strMatching "https?://.+";
            default = config.sam.fleet.pageUrl;
            defaultText = lib.literalExpression "config.sam.fleet.pageUrl";
            description = "ntfy topic URL the page posts to.";
          };
        };
      }
    );
    default = { };
    description = "Each `<name>` is a `<name>-failed` oneshot, the OnFailure of `unit`, that posts `message` to `url`.";
  };

  config = lib.mkMerge [
    {
      systemd.services = lib.mkMerge (
        lib.mapAttrsToList (name: page: {
          ${page.unit}.onFailure = [ "${name}-failed.service" ];
          "${name}-failed" = {
            serviceConfig = {
              Type = "oneshot";
              DynamicUser = true;
            };
            script = ''
              ${pkgs.curl}/bin/curl -fsS -m 10 --retry 3 --retry-connrefused --retry-all-errors -H "Priority: high" -d "${page.message}" ${lib.escapeShellArg page.url}
            '';
          };
        }) config.homelab.failurePages
      );
      assertions = lib.mapAttrsToList (name: page: {
        assertion = config.systemd.services.${page.unit}.serviceConfig ? ExecStart;
        message = "homelab.failurePages.${name}: ${page.unit}.service has no ExecStart, so it never fails and never pages.";
      }) config.homelab.failurePages;
    }
    (lib.mkIf cfg.enable {
      homelab.failurePages.journal-collector = {
        unit = "alloy";
        message = "alloy failed on ${config.networking.hostName}";
        url = cfg.ntfyUrl;
      };

      services.alloy = {
        enable = true;
        configPath = configFile;
        extraFlags = [
          "--server.http.listen-addr=${listen}"
          "--disable-reporting"
        ];
      };

      system.checks = [
        (pkgs.runCommand "alloy-config-check" { nativeBuildInputs = [ config.services.alloy.package ]; } ''
          alloy validate ${configFile}
          touch $out
        '')
      ];

      assertions = [
        {
          # Loki admits the fleet's addresses only (sam.fleet.loki.from)
          assertion = config.sam.fleet.hosts ? ${config.networking.hostName};
          message = "modules/homelab/journal-collector.nix: ${config.networking.hostName} has no address in sam.fleet.hosts (modules/core/fleet.nix), so Loki would refuse its journal.";
        }
        {
          assertion =
            !config.services.ntfy-sh.enable
            || lib.all (t: builtins.match "[A-Za-z0-9_-]+" t != null) alertTopics;
          message = "modules/homelab/journal-collector.nix: the ntfy receipt stage's alert topics ${toString alertTopics} are not all topics on sam.fleet.ntfy.url, so it would drop those alerts' receipts.";
        }
        {
          assertion = unlisted == [ ];
          message = "modules/homelab/journal-collector.nix: put ${toString unlisted} in privateAuthentik (never shipped) or shippedAuthentik; a new Authentik unit's lines may carry OAuth codes.";
        }
      ];

      systemd.services.alloy = {
        # the Go heap target under MemoryMax: a catch-up of the 72h backlog otherwise meets the cap as an OOM kill
        environment.GOMEMLIMIT = "200MiB";
        startLimitIntervalSec = 600;
        startLimitBurst = 4;
        serviceConfig = {
          # Local only: a probe of Loki would fail the host deploy whenever Loki is away. It covers the config load;
          # a dead journal reader shows only in the post-deploy Loki query.
          ExecStartPost = "${pkgs.curl}/bin/curl -fsS -o /dev/null --max-time 2 --retry 30 --retry-delay 2 --retry-connrefused --retry-max-time 60 http://${listen}/-/ready";
          TimeoutStartSec = 90;
          MemoryMax = "256M";
          # mkForce: upstream's 2 s spends the start limit in seconds, so a rollback's own start could be refused.
          RestartSec = lib.mkForce 30;
        };
      };
    })
  ];
}
