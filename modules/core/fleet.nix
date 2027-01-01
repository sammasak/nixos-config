{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  domain = "sammasak.dev";
  octet = "(25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])";
  ipv4Pattern = "${octet}([.]${octet}){3}";
  ipv4 = types.strMatching ipv4Pattern;
  addressInt = address: lib.foldl' (n: o: n * 256 + lib.toInt o) 0 (lib.splitString "." address);
  network = cidr: addressInt (lib.head (lib.splitString "/" cidr));
  block =
    cidr:
    lib.foldl' builtins.mul 1 (
      lib.genList (_: 2) (32 - lib.toInt (lib.last (lib.splitString "/" cidr)))
    );
  inside = cidr: address: addressInt address / block cidr == network cidr / block cidr;
  hostName = fleet: types.enum (lib.attrNames fleet.hosts);
  endpointType =
    fleet:
    types.submodule (
      { name, config, ... }:
      {
        options = {
          host = mkOption {
            type = hostName fleet;
            description = "networking.hostName of the host serving it; its address comes from hosts.";
          };
          port = mkOption {
            type = types.port;
            description = "The port it listens on, at least on that host's LAN address.";
          };
          proto = mkOption {
            type = types.enum [
              "tcp"
              "udp"
            ];
            default = "tcp";
            description = "The port's protocol.";
          };
          from = mkOption {
            type = types.listOf (hostName fleet);
            default = [ ];
            description = "The hosts that call it: modules/core/network.nix admits each one's address and extraAddresses, nothing else.";
          };
          url = mkOption {
            type = types.str;
            readOnly = true;
            description = "http://<host's address>:<port>, without a trailing slash; derived, not set.";
            default = "http://${fleet.hosts.${config.host}.address}:${toString config.port}";
          };
          dnsName = mkOption {
            type = types.str;
            readOnly = true;
            description = "<name>.<zone>: lenovo's AdGuard answers it with the host's address (adguardhome.nix), for agents, scripts and docs; derived, not set. A service keeps `url`, so it needs no DNS.";
            default = "${lib.toLower name}.${fleet.zone}";
          };
          dnsUrl = mkOption {
            type = types.str;
            readOnly = true;
            description = "http://<dnsName>:<port>; derived, not set.";
            default = "http://${config.dnsName}:${toString config.port}";
          };
        };
      }
    );
  loki = {
    host = "black-pi";
    port = 3100;
    from = lib.remove loki.host (lib.attrNames config.sam.fleet.hosts);
  };
  night = {
    start = "21:00";
    end = "08:30";
  };
  hosts = {
    lenovo-21CB001PMX = {
      address = "192.168.10.154";
      slots = true;
      storeCacheKey = "lenovo-21CB001PMX-store-1:Ifjt/zTBnDw6GFhAw6w6L0JGWHblrWr4V7L/BfphwPU=";
      quiet = {
        driver = "intel_pstate";
        maxPerfPct = 60;
      };
    };
    acer-swift = {
      address = "192.168.10.110";
      slots = true;
      storeCacheKey = "acer-swift-store-1:iDCzz1UQib6s9pZ818Evy6d8naQ+4jaI6YYZmlGsz5A=";
      quiet = {
        driver = "intel_pstate";
        maxPerfPct = 60;
      };
    };
    msi-ms7758 = {
      address = "192.168.10.235";
      slots = true;
      sleeps = true;
      storeCacheKey = "msi-ms7758-store-1:xIr/Ee7u3rhCm4bhycovNFbfA2UAB6OITroVVWmv7wQ=";
      power = {
        mac = "d4:3d:7e:4a:f9:3d";
        interface = "enp3s0";
        wake = "Mon-Fri 11:00";
        off = "Mon-Fri ${night.start}";
        offCalendar = [
          "Mon-Fri 2027..2199-*-* ${night.start}"
          "2027-01-01 01:00:00"
        ];
      };
    };
    asus-b460m = {
      address = "192.168.10.113";
      slots = true;
      sleeps = true;
      storeCacheKey = "asus-b460m-store-1:UkdmV23WWg1N85R4uTEl0JHp5MB6Inx36T+08F/cpdg=";
      gpu = "nvidia";
      sunshine = 47989;
      power = {
        mac = "f0:2f:74:32:6b:7f";
        interface = "eno1";
        wake = "Mon-Fri 11:00";
        off = "*-*-* ${night.start}";
        offCalendar = [
          "2027..2199-*-* ${night.start}"
          "2027-01-01 01:00:00"
        ];
        manualOff = true;
      };
    };
    # address is end0, extraAddresses wlan0
    black-pi = {
      address = "192.168.10.137";
      storeCacheCaller = true;
      extraAddresses = [ "192.168.10.136" ];
    };
  };
  edge = "acer-swift";
  sunshineOffsets = {
    tcp = [
      (-5)
      0
      21
    ];
    udp = [
      9
      10
      11
      13
      21
    ];
  };
  scraped =
    name: port: only:
    lib.mapAttrs' (
      h: _:
      lib.nameValuePair "${name}-${h}" {
        host = h;
        inherit port;
        from = [ "black-pi" ];
      }
    ) (lib.filterAttrs (_: only) config.sam.fleet.hosts);
  ntfy = {
    host = "lenovo-21CB001PMX";
    port = 2586;
  };
  dns = {
    host = "lenovo-21CB001PMX";
    port = 53;
    proto = "udp";
  };
in
{
  options.sam.fleet = mkOption {
    description = "Fleet-wide LAN facts, set in modules/core/fleet.nix; a seed adds a host to `hosts` (scripts/fixtures/seventh-host/fleet.nix).";
    type = types.submodule (fleet: {
      options = {
        hosts = mkOption {
          description = "The fleet's hosts, keyed by networking.hostName (not the flake attribute).";
          type = types.attrsOf (
            types.submodule (host: {
              options = {
                address = mkOption {
                  type = ipv4;
                  description = "The host's LAN IPv4 address, the one other hosts reach it on.";
                };
                extraAddresses = mkOption {
                  type = types.listOf ipv4;
                  description = "Other LAN addresses the host can send from (another NIC), for a source-scoped rule.";
                  default = [ ];
                };
                sleeps = mkOption {
                  type = types.bool;
                  description = "The host may be powered off at any time: the store caches skip it, the alerts expect it (modules/homelab/monitoring/rules/homelab.yaml).";
                  default = false;
                };
                alwaysOnUntilOwnerSays = mkOption {
                  type = types.nullOr (types.strMatching "[0-9]{4}-[0-9]{2}-[0-9]{2}");
                  default = null;
                  description = "The date (YYYY-MM-DD) from which the owner keeps this sleeping host on around the clock, until the owner says otherwise: it does not power itself off (modules/core/power-schedule.nix) and the alerts never expect it off (modules/homelab/monitoring/rules/homelab.nix); if it is sam.fleet.builder, its builder window stays open around the clock while it answers (modules/core/remote-builds.nix); its deploys keep its power window's hours and run every day (modules/homelab/deploy-units.nix), its weekly lane keeps its power window. null: its power window holds.";
                };
                power = mkOption {
                  default = null;
                  description = "A work-hours power window (modules/core/power-schedule.nix); null for an always-on host.";
                  type = types.nullOr (
                    types.submodule (power: {
                      options = {
                        mac = mkOption {
                          type = types.strMatching "[0-9a-f]{2}(:[0-9a-f]{2}){5}";
                          description = "The MAC the waker sends the Wake-on-LAN packet to.";
                        };
                        interface = mkOption {
                          type = types.str;
                          description = "The NIC the host arms for Wake-on-LAN (upstream's wakeOnLan, as 40-<interface>.link).";
                        };
                        wake = mkOption {
                          type = types.str;
                          description = "When the waker sends the packet, as a systemd OnCalendar expression.";
                        };
                        off = mkOption {
                          type = types.str;
                          description = "When the host powers itself off, as a systemd OnCalendar expression.";
                        };
                        offCalendar = mkOption {
                          type = types.listOf types.str;
                          default = [ power.config.off ];
                          description = "The OnCalendar expressions of the host's poweroff timer (modules/core/power-schedule.nix): off, unless a one-off moves a poweroff. Only the timer reads it; the alerts, deploys and picker read off.";
                        };
                        manualOff = mkOption {
                          type = types.bool;
                          description = "The owner also powers the host off by hand, so the alerts expect it off at any time, not only outside this window (modules/homelab/monitoring/rules/homelab.nix).";
                          default = false;
                        };
                      };
                    })
                  );
                };
                quiet = mkOption {
                  default = null;
                  description = "Throttled every night instead of powered off, for a host whose fans stay on (modules/core/power-schedule.nix); null for none. Not with a power window.";
                  type = types.nullOr (
                    types.submodule {
                      options = {
                        driver = mkOption {
                          type = types.enum [ "intel_pstate" ];
                          description = "The CPU frequency driver the throttle writes to (/sys/devices/system/cpu/intel_pstate): stated, not assumed; the host asserts it can have it.";
                        };
                        maxPerfPct = mkOption {
                          type = types.ints.between 10 100;
                          description = "intel_pstate's max_perf_pct through the night, with turbo off; 100 and turbo on by day.";
                        };
                      };
                    }
                  );
                };
                slots = mkOption {
                  type = types.bool;
                  default = false;
                  description = "The host runs worker slots (services.devEnvironments.instances): cAdvisor serves their cgroups on its cadvisor-<hostName> listener to black-pi's cadvisor scrape job (modules/workers/core/cadvisor.nix); each side asserts the other.";
                };
                gpu = mkOption {
                  type = types.nullOr (types.enum [ "nvidia" ]);
                  description = "The host's GPU, for its telemetry (modules/homelab/monitoring/gpu-exporter.nix) and black-pi's nvidia-gpu scrape job.";
                  default = null;
                };
                storeCacheKey = mkOption {
                  type = types.nullOr (types.strMatching "[A-Za-z0-9.-]+-store-1:[A-Za-z0-9+/]{43}=");
                  default = null;
                  description = "The public half of the host's store-cache signing key, <hostName>-store-1:<base64>, as `cat /var/lib/store-cache/public-key` prints it on the host (docs/new-host.md step 5). Set: the host serves its Nix store as a signed binary cache on its store-cache-<hostName> listener, to the other cache hosts and the Prometheus host when awake and to no host when it sleeps (docs/adr/0085-store-cache-callers.md), and it substitutes from the awake caches; and sam.storeCache.enable must be on there (modules/core/store-cache.nix). null: it serves none.";
                };
                storeCacheCaller = mkOption {
                  type = types.bool;
                  default = false;
                  description = "The host substitutes from the awake store caches and trusts their keys without serving one (modules/core/store-cache.nix); the awake caches admit it on their store-cache listeners (docs/adr/0085-store-cache-callers.md). A host with a storeCacheKey is a caller already.";
                };
                sunshine = mkOption {
                  type = types.nullOr types.port;
                  default = null;
                  description = "Sunshine's base port where the host streams to Moonlight clients (services.sunshine.settings.port, modules/specialisations/gaming.nix); its stream ports are sunshinePorts. null: the host streams nothing.";
                };
                sunshinePorts = mkOption {
                  type = types.listOf (
                    types.submodule {
                      options = {
                        port = mkOption {
                          type = types.port;
                          description = "One of Sunshine's stream ports, admitted from lanCidr in the gaming boot entry.";
                        };
                        proto = mkOption {
                          type = types.enum [
                            "tcp"
                            "udp"
                          ];
                          description = "The stream port's protocol, tcp or udp.";
                        };
                      };
                    }
                  );
                  readOnly = true;
                  default = lib.optionals (host.config.sunshine != null) (
                    lib.concatLists (
                      lib.mapAttrsToList (
                        proto:
                        map (offset: {
                          port = host.config.sunshine + offset;
                          inherit proto;
                        })
                      ) sunshineOffsets
                    )
                  );
                  defaultText = lib.literalMD "the stream ports of `sunshine`, none when it is null";
                  description = "Sunshine's stream ports for the base port `sunshine`: base ${
                    lib.concatStringsSep "; " (
                      lib.mapAttrsToList (
                        proto: offsets:
                        "${
                          lib.concatMapStringsSep ", " (o: if o < 0 then toString o else "+${toString o}") offsets
                        } over ${proto}"
                      ) sunshineOffsets
                    )
                  } (https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2configuration.html#port); derived, not set. Each is a lan public entry, and the gaming boot entry admits exactly these (sam.firewall.lanPorts). The web UI (base +1) is left out: it sets the password and pairs clients, reached through an SSH tunnel.";
                };
              };
            })
          );
        };
        night = mkOption {
          description = "The fleet's night, as times of day: power windows switch off at its start and wake at its end on their days, quiet hosts throttle through it every night.";
          type = types.submodule {
            options = {
              start = mkOption {
                type = types.strMatching "([01][0-9]|2[0-3]):[0-5][0-9]";
                description = "HH:MM the night starts.";
              };
              end = mkOption {
                type = types.strMatching "([01][0-9]|2[0-3]):[0-5][0-9]";
                description = "HH:MM the night ends.";
              };
            };
          };
        };
        gateway = mkOption {
          type = ipv4;
          description = "The LAN's default gateway, which the Wi-Fi watchdogs ping to judge the link.";
        };
        lanCidr = mkOption {
          type = types.strMatching "${ipv4Pattern}/([89]|[12][0-9]|30)";
          description = "The trusted LAN as a CIDR: the firewall's source scope for SSH and each lan public entry, and Tailscale's advertised route.";
        };
        deployer = mkOption {
          type = hostName fleet.config;
          description = "networking.hostName of the host whose user key deploys every host.";
        };
        builder = mkOption {
          type = hostName fleet.config;
          description = "networking.hostName of the host the always-on store caches (no sleeps, a storeCacheKey) send their x86_64-linux and aarch64-linux builds to over ssh-ng as nix-builder (modules/core/remote-builds.nix); while it is off they build locally.";
        };
        builderHelper = mkOption {
          type = types.nullOr (hostName fleet.config);
          default = null;
          description = "networking.hostName of the host sam.fleet.builder itself sends its x86_64-linux builds to over ssh-ng as nix-builder, as many at once as the helper's nix-daemon MemoryMax holds at 5G a job (modules/core/remote-builds.nix), inside the helper's power window while it answers; otherwise the builder builds them itself. null: none.";
        };
        zone = mkOption {
          type = types.strMatching "[a-z0-9-]+([.][a-z0-9-]+)+";
          description = "The inside name space: each listener and ntfy as <name>.<zone>, answered only by lenovo's AdGuard with a LAN address, with no edge site and no public record (modules/homelab/monitoring/blackbox.nix probes that). The outside names are sites.";
        };
        domain = mkOption {
          type = types.strMatching "[a-z0-9-]+([.][a-z0-9-]+)+";
          description = "The public domain: the edge serves each of sites as <site>.<domain> under one wildcard certificate.";
        };
        sites = mkOption {
          type = types.listOf (types.strMatching "[a-z0-9-]+");
          description = "The names edge.nix serves as <site>.<domain>, each through Caddy on the edge with its own auth; black-pi's Prometheus probes every one.";
        };
        edge = mkOption {
          type = hostName fleet.config;
          description = "networking.hostName of the host that serves *.<domain> (edge.nix): the DNS rewrite and the OTLP relay.";
        };
        otlpPort = mkOption {
          type = types.port;
          description = "The edge's loopback port of the harnesses' OTLP/HTTP receiver (alloy-otlp.nix), where its Caddy proxies otlp.<domain>.";
        };
        # by LAN address: a page must not need acer's Caddy
        ntfy = mkOption {
          description = "The ntfy server every host pages: the host it runs on and its port, with the base URL derived from them.";
          type = endpointType fleet.config;
        };
        listeners = mkOption {
          description = "Every port one fleet host serves another: modules/core/network.nix renders each one's firewall rule from `from`, and fails a host whose firewall admits anything not here or in public. Its serving module takes its port from here (config.sam.fleet.listeners.<name>.port).";
          type = types.attrsOf (endpointType fleet.config);
        };
        public = mkOption {
          description = "What may be open beyond the listeners, each with its reason: a port to any source or (lan) to lanCidr, or a trusted interface (port null).";
          type = types.listOf (
            types.submodule {
              options = {
                host = mkOption {
                  type = types.nullOr (hostName fleet.config);
                  default = null;
                  description = "networking.hostName it may be open on; null: every host.";
                };
                port = mkOption {
                  type = types.nullOr types.port;
                  default = null;
                  description = "The port; null: every port of `interface`, a trusted interface.";
                };
                proto = mkOption {
                  type = types.enum [
                    "tcp"
                    "udp"
                  ];
                  default = "tcp";
                  description = "The port's protocol.";
                };
                interface = mkOption {
                  type = types.nullOr types.str;
                  default = null;
                  description = "Open on this interface only; null: every interface.";
                };
                lan = mkOption {
                  type = types.bool;
                  default = false;
                  description = "Admitted from lanCidr, not open to any source: the serving module lists it in sam.firewall.lanPorts and network.nix renders the source rule.";
                };
                why = mkOption {
                  type = types.str;
                  description = "Why it is open.";
                };
              };
            }
          );
        };
        pageUrl = mkOption {
          type = types.str;
          readOnly = true;
          description = "The ntfy topic URL a failed service pages; derived from ntfy, not set.";
          default = "${fleet.config.ntfy.url}/homelab-alerts";
        };
        improvementsUrl = mkOption {
          type = types.str;
          readOnly = true;
          description = "The ntfy topic URL an improvement alert notifies, not the owner page; derived from ntfy, not set.";
          default = "${fleet.config.ntfy.url}/homelab-improvements";
        };
        coordinatorUrl = mkOption {
          type = types.str;
          readOnly = true;
          description = "The ntfy topic URL a factory page (notify=coordinator) goes to, which starts a coordinator session, not the owner page; derived from ntfy, not set.";
          default = "${fleet.config.ntfy.url}/homelab-coordinator";
        };
      };
      config = {
        listeners =
          let
            caches = lib.filterAttrs (_: h: h.storeCacheKey != null) fleet.config.hosts;
          in
          lib.mapAttrs' (
            h: v:
            lib.nameValuePair "store-cache-${h}" {
              host = h;
              port = 5000;
              from =
                if v.sleeps then
                  lib.optionals (h == fleet.config.builder) [ "acer-swift" ]
                else
                  lib.remove h (
                    lib.unique (
                      lib.attrNames caches
                      ++ lib.attrNames (lib.filterAttrs (_: c: c.storeCacheCaller) fleet.config.hosts)
                      ++ [ fleet.config.listeners.prometheus.host ]
                    )
                  );
            }
          ) caches;
        # Moonlight runs on the TV and on laptops, which are no fleet hosts: the LAN, with Sunshine's pairing PIN
        public = lib.mkAfter (
          lib.concatLists (
            lib.mapAttrsToList (
              h: v:
              map (s: {
                host = h;
                inherit (s) port proto;
                lan = true;
                why = "Sunshine's stream ports, served in the gaming boot entry only (specialisations/gaming.nix).";
              }) v.sunshinePorts
            ) fleet.config.hosts
          )
        );
      };
    });
  };

  config.assertions =
    let
      inherit (config.sam.fleet) lanCidr gateway;
      addresses = lib.concatMap (h: [ h.address ] ++ h.extraAddresses) (
        lib.attrValues config.sam.fleet.hosts
      );
      outside = lib.filter (a: !inside lanCidr a) ([ gateway ] ++ addresses);
      shared = lib.filter (a: lib.count (b: b == a) addresses > 1) (lib.unique addresses);
      socket = e: "${e.host}:${toString e.port}/${e.proto}";
      endpoints =
        lib.mapAttrsToList (name: e: {
          inherit name;
          socket = socket e;
        }) config.sam.fleet.listeners
        ++ [
          {
            name = "ntfy";
            socket = socket config.sam.fleet.ntfy;
          }
        ];
      doubled = map (e: "${e.name} on ${e.socket}") (
        lib.filter (e: lib.count (o: o.socket == e.socket) endpoints > 1) endpoints
      );
      both = lib.attrNames (
        lib.filterAttrs (_: h: h.storeCacheCaller && h.storeCacheKey != null) config.sam.fleet.hosts
      );
      misnamed = lib.attrNames (
        lib.filterAttrs (
          n: h: h.storeCacheKey != null && !lib.hasPrefix "${n}-store-1:" h.storeCacheKey
        ) config.sam.fleet.hosts
      );
    in
    [
      {
        assertion = lib.mod (network lanCidr) (block lanCidr) == 0;
        message = "sam.fleet.lanCidr ${lanCidr} has host bits set: the firewall rules and Tailscale's route take it verbatim, so write the network address.";
      }
      {
        assertion = outside == [ ];
        message = "sam.fleet: addresses outside lanCidr ${lanCidr}: ${lib.concatStringsSep ", " outside}; a rule scoped to lanCidr (SSH, each public `lan` entry) refuses them.";
      }
      {
        assertion = shared == [ ] && !lib.elem gateway addresses;
        message = "sam.fleet: ${
          lib.concatStringsSep ", " (shared ++ lib.intersectLists [ gateway ] addresses)
        } listed more than once across the hosts' address, extraAddresses and the gateway: each source-scoped rule would admit the wrong host.";
      }
      {
        assertion = doubled == [ ];
        message = "sam.fleet: ${lib.concatStringsSep ", " doubled}: two endpoints on one host, port and protocol; each listener's rule and inside name must name one service.";
      }
      {
        assertion = !(config.sam.fleet.listeners ? ntfy);
        message = "sam.fleet.listeners.ntfy shadows sam.fleet.ntfy: both would answer as ntfy.${config.sam.fleet.zone}; give the listener another name.";
      }
      {
        assertion = misnamed == [ ];
        message = "sam.fleet: the storeCacheKey of ${lib.concatStringsSep ", " misnamed} is not named <hostName>-store-1, the name modules/core/store-cache.nix generates the host's key under.";
      }
      {
        assertion = both == [ ];
        message = "sam.fleet: ${lib.concatStringsSep ", " both} set storeCacheCaller and storeCacheKey; a host with a storeCacheKey is a caller already, so drop storeCacheCaller.";
      }
    ];

  config.sam.fleet = {
    inherit
      hosts
      night
      edge
      ;
    inherit domain;
    zone = "fleet.${domain}";
    otlpPort = 4318;
    sites = [
      "artex"
      "auth"
      "chat"
      "grafana"
      "herman"
      "llm-gateway"
      "ntfy"
      "otlp"
    ];
    gateway = "192.168.10.1";
    lanCidr = "192.168.10.0/24";
    deployer = "lenovo-21CB001PMX";
    builder = "msi-ms7758";
    builderHelper = "asus-b460m";
    inherit ntfy;
    listeners = {
      inherit loki;
      edge-metrics = {
        host = edge;
        port = 9180;
        from = [ "black-pi" ];
      };
      alertmanager = {
        host = "black-pi";
        port = 9093;
        # the cluster-watchdog reads /-/ready and the Watchdog alert; Prometheus there arrives on loopback
        from = [ "lenovo-21CB001PMX" ];
      };
      prometheus = {
        host = "black-pi";
        port = 9090;
        # acer's alloy-otlp pushes OTLP, lenovo's watchdog and harness usage report read; Grafana there is loopback
        from = [
          "acer-swift"
          "lenovo-21CB001PMX"
        ];
      };
      grafana = {
        host = "black-pi";
        port = 3000;
        from = [ edge ];
      };
      gateway-api = {
        host = "acer-swift";
        port = 8081;
        from = [ "lenovo-21CB001PMX" ];
      };
      gateway-admin = {
        host = "acer-swift";
        port = 9091;
        # black-pi scrapes its metrics; lenovo's pi-ticket reads /status, which only this listener serves
        from = [
          "black-pi"
          "lenovo-21CB001PMX"
        ];
      };
      alloy-http = {
        host = "acer-swift";
        port = 12346;
        from = [ "black-pi" ];
      };
      assistant-notes = {
        host = "lenovo-21CB001PMX";
        port = 8098;
        from = [ "acer-swift" ];
      };
      # Paddock (modules/homelab/paddock.nix) serves with no key: acer's gateway and black-pi's Prometheus are its callers
      paddock-asus = {
        host = "asus-b460m";
        port = 11540;
        from = [
          "acer-swift"
          "black-pi"
        ];
      };
      artex-ui = {
        host = "asus-b460m";
        port = 11541;
        from = [ edge ];
      };
      artex-metrics = {
        host = "asus-b460m";
        port = 11542;
        from = [ "black-pi" ];
      };
    }
    // scraped "node-exporter" 9100 (_: true)
    // scraped "nvidia-gpu" 9835 (h: h.gpu or null != null)
    // scraped "cadvisor" 9338 (h: h.slots);
    public = [
      {
        port = 22;
        lan = true;
        why = "SSH, key-only: management and break-glass from the LAN (network.nix).";
      }
    ]
    ++
      map
        (port: {
          inherit port;
          interface = "ve-+";
          why = "a dev environment's egress listener on its veth's host address (modules/workers/core.nix); the dev-environments nft table admits each guest to its own address and services only (ADR 0067).";
        })
        [
          4100
          4102
          4108
          4110
          4116
          4117
        ]
    ++ [
      {
        inherit (config.sam.fleet.listeners.paddock-asus) host port;
        interface = "artex0";
        why = "Paddock for ARTEX's container on its veth (modules/homelab/artex.nix); the table inet artex admits the container to this port alone (ADR 0100).";
      }
      {
        port = 67;
        proto = "udp";
        interface = "wlan0";
        why = "DHCP for the rf-lab AP's own clients, on its radio only (rf-lab/ap.nix; off while nothing enables it).";
      }
      {
        inherit (dns) host port proto;
        lan = true;
        why = "AdGuard, the LAN's resolver; the tailnet reaches it on tailscale0 (adguardhome.nix).";
      }
      {
        host = "lenovo-21CB001PMX";
        port = 853;
        lan = true;
        why = "AdGuard DNS-over-TLS, Android Private DNS on home Wi-Fi or the tailnet (adguardhome.nix).";
      }
      {
        inherit (ntfy) host port;
        lan = true;
        why = "ntfy, unauthenticated, for the phone on home Wi-Fi; the tailnet reaches it on tailscale0 (ntfy.nix).";
      }
      {
        host = "lenovo-21CB001PMX";
        port = 41641;
        proto = "udp";
        why = "tailscaled's direct path.";
      }
      {
        host = "lenovo-21CB001PMX";
        interface = "tailscale0";
        why = "the phone's tailnet path: every port, to every tailnet peer (tailscale.nix).";
      }
      {
        host = edge;
        port = 80;
        why = "Caddy, the edge: ACME and the redirect to 443.";
      }
      {
        host = edge;
        port = 443;
        why = "Caddy, the edge: every *.${domain} site; grafana behind Authentik, llm-gateway and otlp keyed, herman and ntfy unauthenticated (edge.nix).";
      }
      {
        host = edge;
        port = 443;
        proto = "udp";
        why = "Caddy, the edge: HTTP/3.";
      }
    ];
  };
}
