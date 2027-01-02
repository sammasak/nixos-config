# black-pi's promtool (config and rule files), amtool and blackbox --config.check run only in its toplevel's build, so on
# the Pi at deploy. Seeded onto msi, an x86 host, the same modules' checked files build in the flake check; building it
# realises only those files and their tools, never a toplevel. The rule test below feeds the rendered modules/homelab/monitoring/rules/homelab.nix the
# node-exporter targets as the seed renders them, one case per host, so a host the fleet marks sleeps is checked.
{ config, lib, ... }:
let
  inherit (config.flake.nixosConfigurations) black-pi msi-ms7758;
  serverModules = [
    ../modules/homelab/monitoring/prometheus.nix
    ../modules/homelab/monitoring/alertmanager.nix
  ];
  modules = serverModules ++ [ { homelab.monitoring.server.enable = true; } ];
  seeded = (msi-ms7758.extendModules { inherit modules; }).config;
  unenabled =
    (msi-ms7758.extendModules {
      modules = serverModules ++ [ ../modules/homelab/monitoring/grafana.nix ];
    }).config;
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions seeded;
  blackboxAlone =
    (msi-ms7758.extendModules {
      modules = [
        ../modules/homelab/monitoring/blackbox.nix
        { homelab.monitoring.server.enable = true; }
      ];
    }).config;
  offTypeJob = builtins.tryEval (
    builtins.deepSeq
      (msi-ms7758.extendModules {
        modules = modules ++ [
          {
            homelab.monitoring.server.scrapeConfigs = [
              {
                job_name = "seed";
                static_configs = [ ];
                honor_labels = true;
              }
            ];
          }
        ];
      }).config.homelab.monitoring.server.scrapeConfigs
      true
  );
  # a check switched off upstream or here would leave this derivation green and unchecked
  checksOn =
    c:
    c.services.prometheus.checkConfig == true
    && c.services.prometheus.alertmanager.checkConfig
    && c.services.prometheus.exporters.blackbox.enableConfigCheck
    && !c.services.prometheus.enableReload;
  s = seeded.systemd.services;
  units = [
    s.prometheus.serviceConfig.ExecStart
    s.alertmanager.serviceConfig.ExecStartPre
    s.prometheus-blackbox-exporter.serviceConfig.ExecStart
  ];

  targetsOf =
    job:
    lib.concatMap (c: c.static_configs) (
      lib.filter (c: c.job_name == job)
        (builtins.fromJSON (builtins.unsafeDiscardStringContext seeded.services.prometheus.configText))
        .scrape_configs
    );
  probedSites = lib.unique (
    map (
      u:
      let
        m = builtins.match "https://([^/]+).*" u;
      in
      if m == null then u else lib.head m
    ) (lib.concatMap (c: c.targets) (targetsOf "blackbox"))
  );
  servedSites = lib.filter (n: !lib.hasInfix "*" n && !lib.hasInfix "://" n) (
    lib.attrNames
      config.flake.nixosConfigurations.${seeded.sam.fleet.edge}.config.services.caddy.virtualHosts
  );
  jobTargets = lib.genAttrs [ "node-exporter" "nvidia-gpu" ] targetsOf;
  nodeTargets = jobTargets.node-exporter;
  gpuTargets = jobTargets.nvidia-gpu;
  node = t: t.labels.node;
  sleeping = lib.attrNames (lib.filterAttrs (_: h: h.sleeps) seeded.sam.fleet.hosts);
  # the scrape label is what the rules read; the fleet fact is what a new host sets
  labelled = map node (lib.filter (t: t.labels.sleeps or "" == "true") nodeTargets);
  awake = lib.subtractLists sleeping (map node nodeTargets);
  # promtool's clock starts at the Unix epoch, a Thursday 00:00 UTC, inside msi's off window; 10:00 is outside it,
  # Saturday 10:00 inside again, before msi's weekend wake. A host with a fleet power window and no power.manualOff (msi) is planned off in it
  # alone (modules/homelab/monitoring/rules/homelab.nix); the other sleeping hosts are planned off at any time.
  night = "20m";
  day = "10h";
  saturday = "58h";
  homelabRules = import ../modules/homelab/monitoring/rules/homelab.nix {
    inherit lib;
    hosts = lib.mapAttrs (_: h: h // { alwaysOnUntilOwnerSays = null; }) seeded.sam.fleet.hosts;
  };
  liveRules = import ../modules/homelab/monitoring/rules/homelab.nix {
    inherit lib;
    inherit (seeded.sam.fleet) hosts;
  };
  onDuty = lib.attrNames (
    lib.filterAttrs (_: h: h.sleeps && h.alwaysOnUntilOwnerSays != null) seeded.sam.fleet.hosts
  );
  plannedByDay = h: !(homelabRules.windowed ? ${h});
  paddockArms = import ../modules/homelab/paddock-arms.nix;
  paddockRules = import ../modules/homelab/monitoring/rules/paddock.nix {
    inherit lib;
    inherit (seeded.sam) fleet;
  };
  # every rule file black-pi's Prometheus loads, so a file added there is checked: the kube-prometheus-stack mixins
  # may name upstream's runbooks, the llm-bench scorecard holds records only
  loadedRules =
    map (f: builtins.appendContext f { ${f}.path = true; })
      (builtins.fromJSON (
        builtins.unsafeDiscardStringContext black-pi.config.services.prometheus.configText
      )).rule_files;
  storeName = f: builtins.substring 33 (-1) (baseNameOf f);
  filesIn = dir: lib.attrNames (lib.filterAttrs (_: t: t != "directory") (builtins.readDir dir));
  upstreamRules = filesIn ../modules/homelab/monitoring/rules/upstream;
  alertLimits = import ../modules/homelab/monitoring/rules/limits { inherit lib; };
  ruleYamls = lib.filter (lib.hasSuffix ".yaml") (
    filesIn ../modules/homelab/monitoring/rules ++ map (f: "upstream/${f}") upstreamRules
  );
  loadedNames = map storeName loadedRules;
  sharedRules = lib.intersectLists upstreamRules (filesIn ../modules/homelab/monitoring/rules);
  unloadedRules = lib.filter (
    f: !lib.elem (lib.removeSuffix ".nix" (lib.removeSuffix ".yaml" f) + ".yaml") loadedNames
  ) (filesIn ../modules/homelab/monitoring/rules ++ upstreamRules);
  ruleArg =
    f:
    let
      name = storeName f;
    in
    lib.optionalString (lib.elem name upstreamRules) "upstream="
    + lib.optionalString (lib.elem name [
      "llm-bench.yaml"
      "capacity.yaml"
    ]) "records="
    + f;
  # each seed must fail scripts/check-alert-annotations.py with its reason
  annotationSeed = annotations: {
    groups = [
      {
        name = "seed";
        rules = [
          {
            alert = "SeedAlert";
            expr = "vector(1)";
            annotations = {
              summary = "seed";
              description = "seed fires";
              query = "vector(1)";
              runbook_url = "https://github.com/sammasak/nixos-config/blob/main/docs/alert-runbooks.md#appdown";
            }
            // annotations;
          }
        ];
      }
    ];
  };
  recordsOnly.groups = [
    {
      name = "seed";
      rules = [
        {
          record = "seed:value";
          expr = "vector(1)";
        }
      ];
    }
  ];
  annotationSeeds = {
    no-query = {
      files = [ (annotationSeed { query = ""; }) ];
      reason = "SeedAlert: no query";
    };
    dangling-runbook = {
      files = [
        (annotationSeed {
          runbook_url = "https://github.com/sammasak/nixos-config/blob/main/docs/alert-runbooks.md#nosuchalert";
        })
      ];
      reason = "anchor #nosuchalert is no heading";
    };
    no-anchor = {
      files = [
        (annotationSeed {
          runbook_url = "https://github.com/sammasak/nixos-config/blob/main/docs/alert-runbooks.md";
        })
      ];
      reason = "runbook_url names no #heading";
    };
    # beside a good file, as the shipping rules sit beside homelab.yaml: the alerts of one do not cover the other
    empty-file = {
      files = [
        (annotationSeed { })
        { groups = [ ]; }
      ];
      reason = "seed-empty-file-1.json: no alert";
    };
    empty-beside-records = {
      files = [
        recordsOnly
        {
          groups = [
            {
              name = "seed";
              rules = [ ];
            }
          ];
        }
      ];
      reason = "seed-empty-beside-records-1.json: no alert";
    };
    upstream-other-page = {
      upstream = true;
      files = [
        (annotationSeed {
          runbook_url = "https://runbooks.prometheus-operator.dev/runbooks/general/targetdown";
        })
      ];
      reason = "is not upstream's page for SeedAlert";
    };
    # only a file passed as upstream= may name upstream's runbooks
    upstream-unmarked = {
      files = [
        (annotationSeed {
          runbook_url = "https://runbooks.prometheus-operator.dev/runbooks/general/seedalert";
        })
      ];
      reason = "is not a doc under";
    };
  };
  # a case at an instant (since the epoch, a Thursday 00:00 UTC) for one host, stated literally so the fleet facts and
  # the rule cannot drift together: the window's edges are 19:00 and 08:30 UTC (11:00 at weekends), read after the alerts' for (2m planned, 15m outage)
  windowCase =
    name: at: host: planned:
    ruleTest name at [ host ] {
      HostExpectedOff = lib.optional planned host;
      NodeChronicNotReady = lib.optional (!planned) host;
    };
  # downBy: the nodes each job's target is down on; targetDown: the jobs TargetDown fires for
  ruleCase = name: at: downBy: firing: targetDown: {
    inherit name;
    interval = "1m";
    input_series = lib.concatLists (
      lib.mapAttrsToList (
        job: targets:
        map (t: {
          series = "up{${
            lib.concatStringsSep "," (
              lib.mapAttrsToList (k: v: "${k}=${builtins.toJSON v}") (t.labels // { inherit job; })
            )
          }}";
          values = if lib.elem (node t) (downBy.${job} or [ ]) then "0x4200" else "1x4200";
        }) targets
      ) jobTargets
    );
    promql_expr_test =
      lib.mapAttrsToList (alertname: nodes: {
        expr = ''count by (node) (ALERTS{alertname="${alertname}",alertstate="firing"})'';
        eval_time = at;
        exp_samples = map (n: {
          labels = ''{node="${n}"}'';
          value = 1;
        }) nodes;
      }) firing
      ++ [
        {
          expr = ''count by (job) (ALERTS{alertname="TargetDown",alertstate="firing"})'';
          eval_time = at;
          exp_samples = map (job: {
            labels = ''{job="${job}"}'';
            value = 1;
          }) targetDown;
        }
      ];
  };
  # A host's GPU exporter goes down with its node-exporter. TargetDown counts a job's down targets only on a host down
  # outside its planned power-off: NodeExporterDown's (always on) or NodeChronicNotReady's (sleeps); for is longer.
  ruleTest =
    name: at: down: firing:
    let
      unplanned = firing.NodeChronicNotReady ++ (firing.NodeExporterDown or [ ]);
    in
    ruleCase name at
      {
        node-exporter = down;
        nvidia-gpu = down;
      }
      firing
      (
        lib.optional (unplanned != [ ]) "node-exporter"
        ++ lib.optional (lib.any (t: lib.elem (node t) unplanned) gpuTargets) "nvidia-gpu"
      );
  onDutyTests = {
    rule_files = [
      liveRules.file
      ../modules/homelab/monitoring/rules/upstream/general.yaml
    ];
    tests = lib.concatMap (
      h:
      map
        (
          at:
          ruleTest "${h} is on duty (alwaysOnUntilOwnerSays), off at ${at}: an outage" at [ h ] {
            HostExpectedOff = [ ];
            NodeChronicNotReady = [ h ];
          }
        )
        [
          night
          day
          saturday
        ]
    ) onDuty;
  };
  ruleTests = {
    rule_files = [
      homelabRules.file
      ../modules/homelab/monitoring/rules/upstream/general.yaml
    ];
    tests =
      lib.concatMap (h: [
        (ruleTest "${h} sleeps, off alone at night" night [ h ] {
          HostExpectedOff = [ h ];
          NodeChronicNotReady = [ ];
        })
        (ruleTest "${h} sleeps, off alone by day" day [ h ] {
          HostExpectedOff = lib.optional (plannedByDay h) h;
          NodeChronicNotReady = lib.optional (!plannedByDay h) h;
        })
      ]) sleeping
      ++ [
        (ruleTest "every sleeping host off at night" night sleeping {
          HostExpectedOff = sleeping;
          NodeChronicNotReady = [ ];
        })
        (ruleTest "every sleeping host off on a Saturday" saturday sleeping {
          HostExpectedOff = sleeping;
          NodeChronicNotReady = [ ];
        })
        # an unplanned outage among them fails open: no inhibit hides it behind the planned ones
        (ruleTest "every sleeping host off by day" day sleeping {
          HostExpectedOff = if lib.all plannedByDay sleeping then sleeping else [ ];
          NodeChronicNotReady = lib.filter (h: !plannedByDay h) sleeping;
        })
      ]
      ++ [
        (windowCase "msi off Thursday 10:00 UTC is an outage" "10h" "msi-ms7758" false)
        (windowCase "msi off Thursday 18:59 UTC is an outage" "18h59m" "msi-ms7758" false)
        (windowCase "msi off Thursday 19:05 UTC is planned" "19h5m" "msi-ms7758" true)
        (windowCase "msi off Friday 08:00 UTC is planned" "32h" "msi-ms7758" true)
        (windowCase "msi off Friday 08:46 UTC is an outage" "32h46m" "msi-ms7758" false)
        (windowCase "asus off Thursday 10:00 UTC is planned" "10h" "asus-b460m" true)
        (windowCase "asus off Friday 12:00 UTC is planned" "36h" "asus-b460m" true)
        (windowCase "msi off Saturday 10:55 UTC is planned" "58h55m" "msi-ms7758" true)
        (windowCase "msi off Saturday 11:20 UTC is an outage" "59h20m" "msi-ms7758" false)
        (windowCase "msi off Saturday 19:05 UTC is planned" "67h5m" "msi-ms7758" true)
        (windowCase "asus off Saturday 12:00 UTC is planned" "60h" "asus-b460m" true)
      ]
      # a host that is up with its GPU exporter down, inside its planned power-off: no plan hides it
      ++ map (
        t:
        ruleCase "${node t} up, GPU exporter down at night" night { nvidia-gpu = [ (node t) ]; } {
          GpuTelemetryDown = [ (node t) ];
          HostExpectedOff = [ ];
        } [ "nvidia-gpu" ]
      ) gpuTargets
      ++ lib.concatMap (h: [
        (ruleTest "${h} does not sleep, off" night [ h ] {
          HostExpectedOff = [ ];
          NodeChronicNotReady = [ ];
          NodeExporterDown = [ h ];
        })
        (ruleTest "${h} off with the sleeping hosts: fails open" night ([ h ] ++ sleeping) {
          HostExpectedOff = [ ];
          NodeChronicNotReady = [ ];
          NodeExporterDown = [ h ];
        })
      ]) awake;
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        monitoring-config-msi-ms7758 = pkgs.writeText "monitoring-config-msi-ms7758" (
          assert lib.assertMsg (failing == [ ]) "monitoring-check: the seeded msi fails ${toString failing}";
          assert lib.assertMsg (
            !unenabled.services.prometheus.enable
            && !unenabled.services.prometheus.alertmanager.enable
            && !unenabled.services.prometheus.exporters.blackbox.enable
            && !unenabled.services.grafana.enable
            && !(unenabled.sops.secrets ? "grafana/admin_user")
          ) "monitoring-check: the monitoring modules run something without homelab.monitoring.server.enable";
          assert lib.assertMsg
            (
              blackboxAlone.services.prometheus.exporters.blackbox.enable
              &&
                map (j: j.job_name) blackboxAlone.homelab.monitoring.server.scrapeConfigs == [
                  "blackbox-exporter"
                  "blackbox"
                  "inside-names-public"
                  "inside-names"
                ]
            )
            "monitoring-check: modules/homelab/monitoring/blackbox.nix imported alone does not run the exporter and its four probe jobs";
          assert lib.assertMsg (!offTypeJob.success)
            "monitoring-check: a scrape job with a key outside homelab.monitoring.server.scrapeConfigs's type (honor_labels) evaluates";
          assert lib.assertMsg (sharedRules == [ ])
            "monitoring-check: modules/homelab/monitoring/rules and rules/upstream share file names ${toString sharedRules}; upstream= is marked by name";
          assert lib.assertMsg (unloadedRules == [ ])
            "monitoring-check: modules/homelab/monitoring/rules or rules/upstream holds files Prometheus does not load as <name>.yaml: ${toString unloadedRules} (a rules/<name>.nix must render a file named <name>.yaml; anything else belongs outside rules/)";
          assert lib.assertMsg (lib.sort lib.lessThan probedSites == lib.sort lib.lessThan servedSites)
            "monitoring-check: the blackbox job probes ${toString probedSites}, the edge serves ${toString servedSites}";
          assert lib.assertMsg (
            checksOn seeded && checksOn black-pi.config
          ) "monitoring-check: promtool, amtool or blackbox --config.check is off on black-pi or the seed";
          # the strings, not the options, are what this builds: upstream moving a checked file elsewhere would leave it green
          assert lib.assertMsg (lib.all ({ fst, snd }: lib.hasInfix snd fst) (
            lib.zipLists units [
              "-checkconfig-checked"
              "-checked-config"
              "-checked-blackbox-exporter.conf"
            ]
          )) "monitoring-check: a unit no longer references its checked config";
          # --log.level alone left the per-probe logger at info: a redirect line per probe in the journal (#529)
          assert lib.assertMsg
            (lib.all
              (
                f:
                lib.hasInfix f black-pi.config.systemd.services.prometheus-blackbox-exporter.serviceConfig.ExecStart
              )
              [
                "--log.level=warn"
                "--log.prober=warn"
              ]
            )
            "monitoring-check: black-pi's blackbox exporter does not run with --log.level=warn and --log.prober=warn";
          assert lib.assertMsg
            (
              seeded.services.prometheus.alertmanager.configuration
              == black-pi.config.services.prometheus.alertmanager.configuration
              && seeded.services.prometheus.extraFlags == black-pi.config.services.prometheus.extraFlags
            )
            "monitoring-check: black-pi's Alertmanager configuration or Prometheus flags differ from the seed's";
          lib.concatStringsSep "\n" units
        );
        monitoring-rules-sleeping-hosts =
          assert lib.assertMsg (sleeping != [ ] && lib.sort lib.lessThan labelled == sleeping)
            "monitoring-check: the node-exporter targets labelled sleeps (${toString labelled}) are not the fleet's sleeping hosts (${toString sleeping})";
          pkgs.runCommand "monitoring-rules-sleeping-hosts"
            {
              nativeBuildInputs = [ pkgs.prometheus.cli ];
              tests = builtins.toJSON ruleTests;
              onDutyTests = builtins.toJSON onDutyTests;
              passAsFile = [
                "tests"
                "onDutyTests"
              ];
            }
            ''
              cp "$testsPath" tests.yaml
              promtool test rules tests.yaml
              ${lib.optionalString (onDuty != [ ]) ''
                cp "$onDutyTestsPath" on-duty.yaml
                promtool test rules on-duty.yaml
              ''}
              touch $out
            '';
        # who an alert notifies: Alertmanager's own routing (amtool) on black-pi's configuration. HostExpectedOff, a
        # notify="none" and an info alert reach no one; the paging temperature alert and a warning reach ntfy.
        monitoring-alert-routes =
          pkgs.runCommand "monitoring-alert-routes"
            {
              nativeBuildInputs = [
                pkgs.prometheus-alertmanager
                pkgs.jq
                pkgs.yq-go
              ];
              config = builtins.toJSON black-pi.config.services.prometheus.alertmanager.configuration;
              passAsFile = [ "config" ];
            }
            ''
              route() {
                want=$1
                shift
                amtool config routes test --config.file="$configPath" --verify.receivers="$want" "$@"
              }
              route null alertname=HostExpectedOff severity=none team=homelab node=msi-ms7758
              route null alertname=SeedAlert notify=none severity=warning team=homelab node=msi-ms7758
              route ntfy alertname=NodeTemperatureHigh severity=warning team=homelab node=black-pi
              route ntfy alertname=NodeCoreTemperatureNearTrip severity=warning team=homelab node=msi-ms7758
              route ntfy alertname=NodeMemoryAvailableLow severity=warning team=homelab job=node-exporter node=msi-ms7758
              route null alertname=SeedAlert severity=info node=acer-swift
              route ntfy alertname=NodeMemoryHighUtilization severity=warning node=acer-swift
              route ntfy alertname=HostBehindMain severity=warning team=homelab node=lenovo-21CB001PMX slot=agent1 check=dns
              slotStuck=$(yq -r '.groups[].rules[] | select(.alert == "FactorySlotStuck") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/factory.yaml})
              route ntfy-coordinator alertname=FactorySlotStuck $slotStuck host=acer-swift state=stuck
              gateRed=$(yq -r '.groups[].rules[] | select(.alert == "FlakeCheckRed") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/flake-check.yaml})
              route ntfy-coordinator alertname=FlakeCheckRed $gateRed node=acer-swift
              route ntfy-improvements alertname=FactoryReadyUnclaimed severity=warning team=shipping notify=improvements
              pickStale=$(yq -r '.groups[].rules[] | select(.alert == "FactoryPickStale") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/factory.yaml})
              route ntfy-improvements alertname=FactoryPickStale $pickStale
              batchFailed=$(yq -r '.groups[].rules[] | select(.alert == "FactoryDeployBatchFailed") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/factory.yaml})
              route ntfy-coordinator alertname=FactoryDeployBatchFailed $batchFailed node=black-pi sha=abc1234 reason=exit-code
              route ntfy alertname=FactoryDeployBatchFailed severity=warning team=shipping node=black-pi || {
                echo "monitoring-alert-routes: the seed without notify=coordinator did not reach the owner page" >&2
                exit 1
              }
              unitFailed=$(yq -r '.groups[].rules[] | select(.alert == "NodeSystemdUnitFailed") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/homelab.yaml})
              stuck=$(yq -r '.groups[].rules[] | select(.alert == "DeployUnitStuck") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/flake-check.yaml})
              jq -e '[.time_intervals[] | select(.name == "fleet-night") | .time_intervals[].location] == ["Europe/Stockholm"]' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: fleet-night is not read in Europe/Stockholm" >&2
                exit 1
              }
              night() {
                jq -e --arg t "$1" '[.time_intervals[] | select(.name == "fleet-night") | .time_intervals[].times[]
                  | select(.start_time <= $t and $t < .end_time)] | length > 0' "$configPath" > /dev/null
              }
              night 02:00 || { echo "monitoring-alert-routes: 02:00 Stockholm is not in fleet-night" >&2; exit 1; }
              for t in 12:00 20:30; do ! night $t || { echo "monitoring-alert-routes: $t Stockholm is in fleet-night" >&2; exit 1; }; done
              held() {
                want=$1
                shift
                route "$want" "$@"
                leaf=$(amtool config routes test --config.file="$configPath" --tree "$@" | grep -o '{[^ ]*}  receiver:' | sed 's/  receiver:$//') || true
                [ -n "$leaf" ] && jq -e --arg leaf "$leaf" '[.route.routes[]
                  | select("{" + (.matchers | map(sub(" (?<op>=~?) "; .op)) | join(",")) + "}" == $leaf)
                  | select((.mute_time_intervals // []) == ["fleet-night"])] | length == 1' "$configPath" > /dev/null || {
                  echo "monitoring-alert-routes: $* reaches $want at night, not held until fleet-night ends" >&2
                  exit 1
                }
              }
              held ntfy alertname=NodeSystemdUnitFailed $unitFailed node=lenovo-21CB001PMX name=deploy-acer-swift.service state=failed
              held ntfy alertname=DeployUnitStuck $stuck node=lenovo-21CB001PMX name=deploy-lenovo.service state=activating
              held ntfy-coordinator alertname=FactoryDeployBatchFailed $batchFailed node=black-pi sha=abc1234 reason=exit-code
              route ntfy alertname=NodeSystemdUnitFailed $unitFailed node=acer-swift name=caddy.service state=failed
              amtool config routes test --config.file="$configPath" --tree alertname=NodeSystemdUnitFailed $unitFailed node=acer-swift name=caddy.service | grep -F 'deploy-' > /dev/null && {
                echo "monitoring-alert-routes: a failed unit that is not a deploy is held at night" >&2
                exit 1
              }
              jq -e '[.route.routes[] | select(.matchers == ["notify = \"coordinator\""])]
                | length == 1 and .[0].group_by == ["alertname", "node", "sha"]
                and (.[0].mute_time_intervals // []) == [] and (.[0].active_time_intervals // []) == []' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: the coordinator route is muted at night, or not one group per alert, host and batch" >&2
                exit 1
              }
              jq -e '[.route.routes[] | select(.matchers == ["notify = \"improvements\""])]
                | length == 1 and (.[0].mute_time_intervals // []) == [] and (.[0].active_time_intervals // []) == []' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: the improvements route is muted at night" >&2
                exit 1
              }
              queueEmpty=$(yq -r '.groups[].rules[] | select(.alert == "FactoryQueueEmpty") | .labels | to_entries | .[] | .key + "=" + .value' ${../modules/homelab/monitoring/rules/factory.yaml})
              route ntfy-owner alertname=FactoryQueueEmpty $queueEmpty
              jq -e '[.route.routes[] | select(.matchers == ["notify = \"owner\""])]
                | length == 1 and .[0].repeat_interval == "120h" and .[0].group_by == ["alertname"]
                and .[0].mute_time_intervals == ["night"]' "$configPath" > /dev/null \
                && jq -e '.receivers[] | select(.name == "ntfy-owner") | .webhook_configs[0].payload.topic == "homelab-owner"' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: the owner route does not page homelab-owner once per episode, muted at night" >&2
                exit 1
              }
              ready="alertname=FactoryPrReadyToMerge severity=warning team=shipping repo=nixos-config pr=1713"
              route ntfy $ready
              amtool config routes test --config.file="$configPath" --tree $ready | grep -F '{alertname="FactoryPrReadyToMerge"}' > /dev/null || {
                echo "monitoring-alert-routes: a ready PR joins the shipping group, so a second one waits group_interval" >&2
                exit 1
              }
              jq -e '[.route.routes[] | select(.matchers == ["alertname = \"FactoryPrReadyToMerge\""])]
                | length == 1 and (.[0].group_by | index("repo") != null and index("pr") != null)
                and .[0].mute_time_intervals == ["night"]' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: the ready route is not one group per repo and pr, muted at night" >&2
                exit 1
              }
              route ntfy-improvements alertname=FactoryStateOverLimit severity=warning team=shipping repo=herman state=review
              jq -e '[.route.routes[] | select(.matchers == ["alertname = \"FactoryStateOverLimit\""])]
                | length == 1 and .[0].group_by == ["alertname", "repo", "state"]' "$configPath" > /dev/null || {
                echo "monitoring-alert-routes: the state route is not one group per repo and state" >&2
                exit 1
              }
              grafana=${lib.escapeShellArg black-pi.config.services.grafana.settings.server.root_url}
              bad=$(grafana=$grafana yq -r '.groups[].rules[] | select((.alert // "" | test("^Factory")) or .labels.notify == "coordinator")
                | select((.annotations.dashboard_url // "" | test("^" + strenv(grafana) + "/d/factory-(map|work-item)([?].*)?$") | not)
                  or (.annotations.next_action // "" | test("^(Coordinator|Picker|Owner): .*[.]$") | not)
                  or (.annotations.next_action | test("[{][{]")))
                | .alert' ${../modules/homelab/monitoring/rules/factory.yaml} ${../modules/homelab/monitoring/rules/flake-check.yaml})
              [ -z "$bad" ] || {
                echo "monitoring-alert-routes: no dashboard_url on $grafana's factory pages, or no plain next_action naming who acts, on: $bad" >&2
                exit 1
              }
              click() {
                jq -n --arg d "$1" '{receiver: "ntfy", status: "firing", alerts: [], groupLabels: {}, commonLabels: {},
                  externalURL: "http://am", commonAnnotations: ({runbook_url: "https://example.org/runbook"}
                    + (if $d == "" then {} else {dashboard_url: $d} end))}' > data.json
                touch none.tmpl
                amtool template render --template.glob=none.tmpl --template.data=data.json \
                  --template.text="$(jq -r '.receivers[] | select(.name == "ntfy") | .webhook_configs[0].payload.click' "$configPath")"
              }
              for want in "$grafana/d/factory-map?var-repo=skills|$grafana/d/factory-map?var-repo=skills" \
                "not a url|https://example.org/runbook" "|https://example.org/runbook"; do
                url=''${want%%|*}
                expect=''${want#*|}
                got=$(click "$url")
                [ "$got" = "$expect" ] || {
                  echo "monitoring-alert-routes: ntfy's Click for dashboard_url \"$url\" is \"$got\", not \"$expect\"" >&2
                  exit 1
                }
              done
              # seeded: without the label the same alert would notify
              if route null alertname=SeedAlert severity=warning team=homelab node=msi-ms7758; then
                echo "monitoring-alert-routes: the seed without notify=none reached no one" >&2
                exit 1
              fi
              touch $out
            '';
        # docs/alert-runbooks.md's contract on every alert Prometheus and the Loki ruler load, and each seed failing it
        monitoring-alert-annotations =
          pkgs.runCommand "monitoring-alert-annotations"
            { nativeBuildInputs = [ (pkgs.python3.withPackages (ps: [ ps.pyyaml ])) ]; }
            ''
              check() { python3 -I ${../scripts/check-alert-annotations.py} ${../docs} "$@"; }
              check ${toString (map ruleArg loadedRules)} ${../modules/homelab/loki-rules/fake/homelab.yaml}
              check ${builtins.toFile "seed-records-only.json" (builtins.toJSON recordsOnly)} || {
                echo "monitoring-alert-annotations: a file of recording rules only failed" >&2
                exit 1
              }
              ${lib.concatStrings (
                lib.mapAttrsToList (name: s: ''
                  if check ${
                    toString (
                      lib.imap0 (
                        i: f:
                        lib.optionalString (s.upstream or false) "upstream="
                        + builtins.toFile "seed-${name}-${toString i}.json" (builtins.toJSON f)
                      ) s.files
                    )
                  } > out.txt; then
                    echo "monitoring-alert-annotations: seed ${name} passed" >&2
                    exit 1
                  fi
                  grep -qF ${lib.escapeShellArg s.reason} out.txt || {
                    echo "monitoring-alert-annotations: seed ${name} failed without '${s.reason}':" >&2
                    cat out.txt >&2
                    exit 1
                  }
                '') annotationSeeds
              )}
              touch $out
            '';
        # the alerts' own cases, beside the rule files they read (their rule_files path is relative); homelab.yaml as
        # Prometheus loads it, rendered
        monitoring-rules-tests =
          pkgs.runCommand "monitoring-rules-tests" { nativeBuildInputs = [ pkgs.prometheus.cli ]; }
            ''
              cp -r ${../modules/homelab/monitoring/rules} rules
              chmod -R u+w rules
              cd rules
              ${lib.concatMapStrings (
                f: "cp ${alertLimits.file (../modules/homelab/monitoring/rules + "/${f}")} ${f}\n"
              ) ruleYamls}
              cp ${homelabRules.file} homelab.yaml
              cp ${paddockRules.file} paddock.yaml
              cp ${(import ../modules/homelab/monitoring/rules/factory.nix { inherit lib; }).file} factory.yaml
              cd tests
              substituteInPlace paddock.yaml --replace-fail @STABLE_ARM@ ${paddockArms.stem paddockArms.stable}
              for t in *.yaml; do promtool test rules "$t"; done
              touch $out
            '';
      };
    };
}
