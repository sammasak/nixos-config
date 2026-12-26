{
  config,
  inputs,
  lib,
  self,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  lenovo = hosts.lenovo.config;
  acer = hosts.acer-swift.config;
  inherit (lenovo.sam.fleet) listeners public lanCidr;
  ports = {
    ntfy = lenovo.sam.fleet.ntfy.port;
    loki = listeners.loki.port;
  };
  addresses = lib.mapAttrs (_: h: [ h.address ] ++ h.extraAddresses) lenovo.sam.fleet.hosts;
  egressOnVeths = map (p: p.port) (lib.filter (p: p.interface == "ve-+" && p.proto == "tcp") public);
  failing = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  firewallLib = import ../lib/firewall.nix lib;
  extend = host: modules: (hosts.${host}.extendModules { inherit modules; }).config;
  expect = name: ok: lib.assertMsg ok "fleet-contract: ${name}";
  search = re: s: builtins.match ".*(${re}).*" s != null;
  sp = "[[:space:]]";
  inputAccept = "(-j|-g|--jump|--goto)(${sp}+|=)?(nixos-fw-accept|ACCEPT|[$])|(^|${sp})(-g|--goto)(${sp}|=)|-[AI] +(nixos-fw|INPUT) .*-j +RETURN";
  loopback = "(^|${sp})(-i|--in-interface)${sp}+lo(${sp}|$)";
  forward = "-[AI] +(FORWARD|nixos-filter-forward)( |$)|-t +(nat|mangle|raw)( |$)";
  rule = "iptables -w -A nixos-fw -s ([^ ]+) -p (tcp|udp) --dport ([0-9]+) -j nixos-fw-accept";
  triple =
    a: proto: port:
    "${a} ${proto} ${toString port}";

  firewallWrong =
    hostName: fw:
    let
      lines = lib.concatMap (
        l:
        map (c: lib.replaceStrings [ "'" "\"" ] [ "" "" ] (lib.trim c)) (
          lib.filter lib.isString (builtins.split ";|&&|[|][|]" l)
        )
      ) (lib.splitString "\n" (lib.replaceStrings [ "\\\n" ] [ " " ] fw.extraCommands));
      accepted = lib.filter (
        l: search inputAccept l && !search forward l && !(search loopback l && !lib.hasInfix "!" l)
      ) lines;
      mine = lib.filter (p: p.host == null || p.host == hostName) public;
      served = lib.filter (l: l.host == hostName) (lib.attrValues listeners);
      servedPorts = map (l: "${l.proto} ${toString l.port}") served;
      want = lib.sort lib.lessThan (
        lib.concatMap (l: lib.concatMap (h: map (a: triple a l.proto l.port) addresses.${h}) l.from) served
      );
      parsed = map (l: {
        line = l;
        m = builtins.match rule l;
      }) accepted;
      got = lib.sort lib.lessThan (
        map (p: triple (lib.elemAt p.m 0) (lib.elemAt p.m 1) (lib.elemAt p.m 2)) (
          lib.filter (p: p.m != null && lib.elem "${lib.elemAt p.m 1} ${lib.elemAt p.m 2}" servedPorts) parsed
        )
      );
      rest = lib.filter (
        p: p.m == null || !lib.elem (triple (lib.elemAt p.m 0) (lib.elemAt p.m 1) (lib.elemAt p.m 2)) want
      ) parsed;
      unlisted = map (p: p.line) (
        lib.filter (
          p:
          !(
            p.m != null
            && lib.elemAt p.m 0 == lanCidr
            && lib.any (e: e.lan && toString e.port == lib.elemAt p.m 2 && e.proto == lib.elemAt p.m 1) mine
          )
        ) rest
      );
      openedIn =
        iface: sc:
        lib.concatMap
          (
            proto:
            let
              up = lib.toUpper proto;
            in
            map
              (port: {
                inherit iface proto port;
              })
              (
                sc."allowed${up}Ports" ++ map (r: "${toString r.from}-${toString r.to}") sc."allowed${up}PortRanges"
              )
          )
          [
            "tcp"
            "udp"
          ];
      opened = openedIn null fw ++ lib.concatLists (lib.mapAttrsToList openedIn fw.interfaces);
      stray = lib.filter (
        o:
        !lib.any (
          p:
          !p.lan && p.port == o.port && p.proto == o.proto && (p.interface == null || p.interface == o.iface)
        ) mine
      ) opened;
      trusted = lib.filter (
        i: i != "lo" && !lib.any (p: p.port == null && p.interface == i) mine
      ) fw.trustedInterfaces;
      veths = lib.filter (
        o:
        o.iface != null
        && lib.hasPrefix "ve-" o.iface
        && !(o.iface == "ve-+" && o.proto == "tcp" && lib.elem o.port egressOnVeths)
      ) opened;
    in
    lib.optional (
      !(fw.enable && fw.backend == "iptables")
    ) "runs ${fw.backend}, not the iptables firewall these checks read"
    ++ lib.optional (
      got != want
    ) "admits ${toString got} for its listeners, not exactly its callers ${toString want}"
    ++ lib.optional (
      unlisted != [ ]
    ) "accepts what no listener or lan public entry lists: ${toString unlisted}"
    ++ lib.optional (
      stray != [ ] || trusted != [ ]
    ) "opens ${builtins.toJSON stray} or trusts ${toString trusted}, no public entry"
    ++
      lib.optional (veths != [ ])
        "opens to its guests' veths more than the egress listeners' tcp ports on ve-+: ${builtins.toJSON veths}"
    ++ lib.optional (lib.any (lib.hasPrefix "ve-") fw.trustedInterfaces) "trusts a guest's veth";

  drift =
    bound: lib.filterAttrs (n: p: lib.toInt (toString p) != (listeners.${n}.port or null)) bound;
  boundOn =
    h: c:
    lib.optionalAttrs (h == "black-pi") {
      alertmanager = c.services.prometheus.alertmanager.port;
      prometheus = c.services.prometheus.port;
      grafana = c.services.grafana.settings.server.http_port;
      loki = c.services.loki.configuration.server.http_listen_port;
    }
    // lib.optionalAttrs (h == "acer-swift") {
      edge-metrics = lib.head (
        lib.concatLists (
          lib.filter (m: m != null) (
            map (builtins.match "http://:([0-9]+)") (lib.attrNames c.services.caddy.virtualHosts)
          )
        )
      );
      alloy-http = c.homelab.alloy.port;
    }
    // {
      "node-exporter-${c.networking.hostName}" = c.services.prometheus.exporters.node.port;
    }
    // lib.optionalAttrs (c.homelab.gpuTelemetry.enable or false) {
      "nvidia-gpu-${c.networking.hostName}" = c.services.prometheus.exporters.nvidia-gpu.port;
    }
    // lib.optionalAttrs c.sam.storeCache.enable {
      "store-cache-${c.networking.hostName}" = lib.last (
        lib.splitString ":" c.services.harmonia.cache.settings.bind
      );
    };

  lenovoFacts =
    let
      fw = lenovo.networking.firewall;
      mine = lib.filter (p: p.host == null || p.host == lenovo.networking.hostName) public;
      dns = lib.filter (
        p:
        lib.elem p.port [
          53
          853
          ports.ntfy
        ]
      ) mine;
      runtime = [
        "acer-swift"
        "asus-b460m"
        "msi-ms7758"
      ];
      windowed = lib.attrNames (lib.filterAttrs (_: h: h.power != null) lenovo.sam.fleet.hosts);
    in
    assert expect "the fleet's ports are ints" (lib.all lib.isInt (lib.attrValues ports));
    assert expect "a public entry gives no reason" (lib.all (p: lib.trim p.why != "") public);
    assert expect "Loki's callers are not every other fleet host" (
      lib.sort lib.lessThan listeners.loki.from
      == lib.sort lib.lessThan (lib.remove "black-pi" (lib.attrNames addresses))
    );
    assert expect "lenovo's AdGuard and ntfy entries are not lan-only ${builtins.toJSON dns}" (
      lib.sort lib.lessThan (
        map (p: "${toString p.port} ${p.proto} ${toString p.interface} ${lib.boolToString p.lan}") dns
      ) == lib.sort lib.lessThan [
        "53 udp  true"
        "853 tcp  true"
        "${toString ports.ntfy} tcp  true"
      ]
    );
    assert expect "lenovo's rendered rules lack a lan rule for AdGuard or ntfy" (
      lib.all (
        p:
        lib.hasInfix "iptables -w -A nixos-fw -s ${lanCidr} -p ${p.proto} --dport ${toString p.port} -j nixos-fw-accept" fw.extraCommands
      ) dns
    );
    assert expect "lenovo opens AdGuard or ntfy beyond lanCidr and tailscale0" (
      lib.all (
        sc:
        sc.allowedTCPPorts ++ sc.allowedUDPPorts ++ sc.allowedTCPPortRanges ++ sc.allowedUDPPortRanges
        == [ ]
      ) (lib.attrValues fw.interfaces)
      && !lib.elem 53 (fw.allowedUDPPorts ++ fw.allowedTCPPorts)
      && !lib.elem ports.ntfy fw.allowedTCPPorts
      && lib.elem "tailscale0" fw.trustedInterfaces
    );
    assert expect "homelab.ntfy declares more than enable, or lenovo's base-url is not the edge site's"
      (
        lib.attrNames hosts.lenovo.options.homelab.ntfy == [ "enable" ]
        && lenovo.services.ntfy-sh.settings.base-url == "https://ntfy.${lenovo.sam.fleet.domain}"
      );
    assert expect "a host with a power window is not a deploy.nodes attribute (${toString windowed})" (
      windowed != [ ] && lib.all (h: lib.elem h (lib.attrNames config.flake.deploy.nodes)) windowed
    );
    assert expect "lenovo's machines are not the runtime hosts" (
      lib.sort lib.lessThan (map (m: m.target) lenovo.sam.herdr.machines) == runtime
    );
    true;

  insideNames =
    h: fw:
    let
      c = hosts.${h}.config;
      fleet = c.sam.fleet;
      me = c.networking.hostName;
      prober = fleet.listeners.prometheus.host;
      sources = [
        fleet.hosts.${prober}.address
      ]
      ++ fleet.hosts.${prober}.extraAddresses
      ++ [ fleet.lanCidr ];
      accepts =
        e: l:
        let
          m = builtins.match rule (lib.trim l);
        in
        m != null
        && lib.elem (lib.elemAt m 0) sources
        && lib.elemAt m 1 == "tcp"
        && lib.elemAt m 2 == toString e.port;
      admits =
        e:
        me == prober
        || lib.elem e.port fw.allowedTCPPorts
        || lib.any (accepts e) (lib.splitString "\n" fw.extraCommands);
      mine = lib.filterAttrs (_: e: e.host == me) (fleet.listeners // { inherit (fleet) ntfy; });
      candidates = lib.filterAttrs (_: e: e.proto == "tcp" && !fleet.hosts.${me}.sleeps) mine;
    in
    {
      probed = lib.attrNames (
        lib.filterAttrs (_: e: e.host == me) (firewallLib.insideNames fleet prober)
      );
      admitted = lib.attrNames (lib.filterAttrs (_: admits) candidates);
      candidates = lib.attrNames candidates;
      ntfyHere = fleet.ntfy.host == me;
    };
  insideWrong =
    h: fw:
    let
      n = insideNames h fw;
    in
    lib.optional (n.probed != n.admitted)
      "black-pi's inside-names job probes ${builtins.toJSON n.probed} on ${h}, whose firewall admits ${builtins.toJSON n.admitted}"
    ++ lib.optional (
      n.ntfyHere && !lib.elem "ntfy" n.probed
    ) "black-pi's inside-names job does not probe ntfy on ${h}";

  jobWrong =
    c:
    let
      rendered = lib.sort lib.lessThan (
        lib.concatMap (j: map (sc: sc.labels.name) j.static_configs) (
          lib.filter (j: j.job_name == "inside-names")
            (builtins.fromJSON (builtins.unsafeDiscardStringContext c.services.prometheus.configText))
            .scrape_configs
        )
      );
      want = lib.attrNames (firewallLib.insideNames c.sam.fleet c.networking.hostName);
    in
    lib.optional (rendered != want)
      "black-pi's rendered inside-names job probes ${builtins.toJSON rendered}, but insideNames gives ${builtins.toJSON want}";

  slotsWrong =
    c:
    let
      dev = c.services.devEnvironments;
      user = c.sam.profile.username;
      slots = map (n: "dev${toString n}") (lib.range 1 c.sam.workers.slots);
      shells = lib.sort lib.lessThan (lib.attrNames (lib.filterAttrs (_: i: i.shell) dev.instances));
      rule = ''
        polkit.addRule(function(action, subject) {
          if (action.id == "org.freedesktop.machine1.shell" && subject.user == "${user}"
              && ${builtins.toJSON shells}.indexOf(action.lookup("machine")) >= 0
              && action.lookup("user") == "${user}") {
            return polkit.Result.YES;
          }
        });
      '';
      parts = lib.splitString "polkit.addRule(" c.security.polkit.extraConfig;
      blocks = map (b: lib.trim "polkit.addRule(${b}") (lib.tail parts);
      rulesWrong =
        lib.trim (lib.head parts) != ""
        || lib.filter (lib.hasInfix "machine1") blocks != [ (lib.trim rule) ]
        || !lib.all (b: lib.hasInfix "machine1" b || lib.hasInfix "action.id" b) blocks;
    in
    lib.optional (
      slots != [ ] && rulesWrong
    ) "the polkit rules are not exactly the shell rule for ${builtins.toJSON shells}"
    ++ lib.concatMap (
      s:
      let
        i = dev.instances.${s} or null;
      in
      if i == null then
        [ "${s} is not an instance" ]
      else
        lib.optional (!i.shell) "${s} has no machinectl shell rule"
        ++ lib.optional (!dev.egress.github.for i) "${s} has no GitHub egress"
    ) slots;

  githubFleetWrong =
    c:
    let
      l = c.sam.fleet.listeners.github-egress;
      callers = lib.concatMap (h: addresses.${h}) l.from;
    in
    lib.optional (l.host != "acer-swift") "github-egress is served by ${l.host}, not acer-swift"
    ++ lib.optional (
      lib.sort lib.lessThan l.from != [
        "asus-b460m"
        "msi-ms7758"
      ]
    ) "github-egress admits ${toString l.from}, not msi-ms7758 and asus-b460m alone"
    ++
      lib.optional (refuseWrong l.port callers c.services.devEnvironments.egressSites)
        "acer's github-egress site does not refuse every caller but ${toString callers} before any other route";

  words =
    s:
    lib.concatStringsSep " " (
      lib.filter (w: lib.isString w && w != "") (builtins.split "[[:space:]]+" s)
    );
  refuseWrong =
    port: callers: sites:
    let
      site = lib.splitString "http://:${toString port} {" sites;
      parts = lib.splitString "@outside not remote_ip ${toString callers} handle @outside { respond 403 }" (
        words (lib.last site)
      );
    in
    lib.length site != 2 || lib.length parts != 2 || lib.hasInfix "handle" (lib.head parts);

  perHost =
    h:
    let
      c = hosts.${h}.config;
      wrong = firewallWrong c.networking.hostName c.networking.firewall;
      off = drift (boundOn h c);
      serving =
        lib.optionals (h == "black-pi") [
          c.services.prometheus.enable
          c.services.prometheus.alertmanager.enable
          c.services.grafana.enable
          c.services.loki.enable
        ]
        ++ lib.optionals (h == "acer-swift") [
          c.services.caddy.enable
          c.services.alloy.enable
        ]
        ++ [ c.services.prometheus.exporters.node.enable ];
    in
    assert expect "${h} fails its assertions: ${toString (failing c)}" (failing c == [ ]);
    assert expect "${h}'s slots: ${lib.concatStringsSep "; " (slotsWrong c)}" (slotsWrong c == [ ]);
    assert expect "${h}: ${lib.concatStringsSep "; " (githubFleetWrong c)}" (
      h != "acer-swift" || githubFleetWrong c == [ ]
    );
    assert expect "${h}'s firewall: ${lib.concatStringsSep "; " wrong}" (wrong == [ ]);
    assert expect "${h} binds off its listeners' ports: ${builtins.toJSON off}" (off == { });
    assert expect "${h}: ${lib.concatStringsSep "; " (insideWrong h c.networking.firewall)}" (
      insideWrong h c.networking.firewall == [ ]
    );
    assert expect (lib.concatStringsSep "; " (jobWrong c)) (
      c.networking.hostName != c.sam.fleet.listeners.prometheus.host || jobWrong c == [ ]
    );
    assert expect
      "${h} has switched off a service the bound-port check reads (${builtins.toJSON serving})"
      (lib.all lib.id serving && lib.length (lib.attrNames (boundOn h c)) >= lib.length serving);
    h != "lenovo" || lenovoFacts;

  offFleet =
    modules:
    (inputs.nixpkgs.lib.nixosSystem {
      modules = [
        inputs.sops-nix.nixosModules.sops
        ../modules/core/fleet.nix
        ../modules/core/memory-budget.nix
        {
          networking.hostName = "off-fleet";
          nixpkgs.hostPlatform = "x86_64-linux";
          system.stateVersion = "25.11";
          boot.loader.grub.enable = false;
          fileSystems."/" = {
            device = "none";
            fsType = "tmpfs";
          };
        }
      ]
      ++ modules;
    }).config;
  withSites =
    host: sites:
    let
      fleetModule = ../modules/core/fleet.nix;
    in
    extend host [
      {
        disabledModules = [ fleetModule ];
        imports = [
          (
            args:
            let
              m = import fleetModule args;
            in
            m // { config = lib.recursiveUpdate m.config { sam.fleet = { inherit sites; }; }; }
          )
        ];
      }
    ];
  opens = "firewall opens what sam.fleet does not list";
  caught = markers: messages: lib.any (m: lib.all (mk: lib.hasInfix mk m) markers) messages;
  seeds = {
    github-egress-refuse = {
      what = "acer's github-egress site with its 403 handler off the @outside matcher, and a route ahead of it";
      found =
        let
          sites = acer.services.devEnvironments.egressSites;
          with' =
            f:
            acer
            // {
              services = acer.services // {
                devEnvironments = acer.services.devEnvironments // {
                  egressSites = f sites;
                };
              };
            };
          msg = "acer's github-egress site does not refuse every caller but ${
            toString (lib.concatMap (h: addresses.${h}) acer.sam.fleet.listeners.github-egress.from)
          } before any other route";
        in
        lib.all (f: githubFleetWrong (with' f) == [ msg ]) [
          (lib.replaceStrings [ "handle @outside {" ] [ "handle @unused {" ])
          (lib.replaceStrings [ "log github-fleet\n" ] [ "log github-fleet\nhandle {\n  respond 200\n}\n" ])
        ];
    };
    github-egress-no-site = {
      what = "msi without a GitHub token dropped from github-egress's callers";
      found = caught [ "does not call sam.fleet.listeners.github-egress" ] (
        failing (
          extend "msi-ms7758" [
            {
              sam.workers.ghTokenFile = null;
              sam.fleet.listeners.github-egress.from = lib.mkForce [ "asus-b460m" ];
            }
          ]
        )
      );
    };
    github-egress-callers = {
      what = "lenovo added to github-egress's callers";
      found =
        githubFleetWrong (
          extend "acer-swift" [
            {
              sam.fleet.listeners.github-egress.from = lib.mkForce [
                "asus-b460m"
                "lenovo-21CB001PMX"
                "msi-ms7758"
              ];
            }
          ]
        ) == [
          "github-egress admits asus-b460m lenovo-21CB001PMX msi-ms7758, not msi-ms7758 and asus-b460m alone"
        ];
    };
    polkit-rule-admits-more = {
      what = "msi's shell rule widened to every machine, a second machine1 rule beside it, and a rule admitting any action";
      found =
        lib.all
          (
            plant:
            lib.elem "the polkit rules are not exactly the shell rule for [\"dev1\",\"dev2\"]" (
              slotsWrong (extend "msi-ms7758" [ plant ])
            )
          )
          [
            {
              security.polkit.extraConfig = lib.mkForce ''
                polkit.addRule(function(action, subject) {
                  if (action.id == "org.freedesktop.machine1.shell" && subject.user == "lukas"
                      && (true || ["dev1","dev2"].indexOf(action.lookup("machine")) >= 0)
                      && action.lookup("user") == "lukas") {
                    return polkit.Result.YES;
                  }
                });
              '';
            }
            {
              security.polkit.extraConfig = lib.mkAfter ''
                polkit.addRule(function(action, subject) {
                  if (action.id == "org.freedesktop.machine1.shell") { return polkit.Result.YES; }
                });
              '';
            }
            {
              security.polkit.extraConfig = lib.mkAfter ''
                polkit.addRule(function(action, subject) { return polkit.Result.YES; });
              '';
            }
          ];
    };
    slot-without-shell-or-github = {
      what = "msi with no polkit rule, a slot outside the shell rule, and one with no GitHub repositories";
      found =
        slotsWrong (extend "msi-ms7758" [ { security.polkit.extraConfig = lib.mkForce ""; } ]) == [
          "the polkit rules are not exactly the shell rule for [\"dev1\",\"dev2\"]"
        ]
        &&
          slotsWrong (
            extend "msi-ms7758" [ { services.devEnvironments.instances.dev1.shell = lib.mkForce false; } ]
          ) == [ "dev1 has no machinectl shell rule" ]
        &&
          slotsWrong (
            extend "msi-ms7758" [
              { services.devEnvironments.instances.dev2.egress.github.repos = lib.mkForce [ ]; }
            ]
          ) == [ "dev2 has no GitHub egress" ];
    };
    open-port = {
      what = "allowedTCPPorts = [ 9999 ] on acer";
      found = caught [
        "acer-swift's ${opens}"
        ''"port":9999''
      ] (failing (extend "acer-swift" [ { networking.firewall.allowedTCPPorts = [ 9999 ]; } ]));
    };
    upstream-open = {
      what = "the node exporter's upstream openFirewall on msi";
      found = caught [
        "msi-ms7758's ${opens}"
        "--dport 9100"
      ] (failing (extend "msi-ms7758" [ { services.prometheus.exporters.node.openFirewall = true; } ]));
    };
    stray-rule = {
      what = "a hand-written accept rule on lenovo";
      found =
        caught
          [
            "lenovo-21CB001PMX's ${opens}"
            "192.168.10.50"
          ]
          (
            failing (
              extend "lenovo" [
                {
                  networking.firewall.extraCommands = "iptables -w -A nixos-fw -s 192.168.10.50 -p tcp --dport 9100 -j nixos-fw-accept";
                }
              ]
            )
          );
    };
    trusted = {
      what = "trustedInterfaces = [ eth0 ] on black-pi";
      found = caught [
        "black-pi's ${opens}"
        "eth0"
      ] (failing (extend "black-pi" [ { networking.firewall.trustedInterfaces = [ "eth0" ]; } ]));
    };
    dns-any-source = {
      what = "AdGuard's 53/udp and 853/tcp to any source on lenovo";
      found =
        let
          m = failing (
            extend "lenovo" [
              {
                networking.firewall = {
                  allowedUDPPorts = [ 53 ];
                  allowedTCPPorts = [ 853 ];
                };
              }
            ]
          );
        in
        caught [
          "lenovo-21CB001PMX's ${opens}"
          ''"port":53''
        ] m
        && caught [ ''"port":853'' ] m;
    };
    loki-any-source = {
      what = "Loki in black-pi's allowedTCPPorts";
      found = caught [
        "black-pi's ${opens}"
        ''"port":${toString ports.loki}''
      ] (failing (extend "black-pi" [ { networking.firewall.allowedTCPPorts = [ ports.loki ]; } ]));
    };
    ntfy-elsewhere = {
      what = "ntfy on msi, off its public entry's host";
      found =
        caught
          [
            "msi-ms7758's ${opens}"
            "--dport ${toString ports.ntfy}"
          ]
          (
            failing (
              extend "msi-ms7758" [
                ../modules/homelab/ntfy.nix
                { homelab.ntfy.enable = true; }
              ]
            )
          );
    };
    lan-unlisted = {
      what = "sam.firewall.lanPorts = [ 9998 ] on acer, no lan public entry";
      found =
        let
          m = failing (extend "acer-swift" [ { sam.firewall.lanPorts = [ { port = 9998; } ]; } ]);
        in
        caught [
          "sam.firewall.lanPorts on acer-swift names"
          ''"port":9998''
        ] m
        && caught [
          "acer-swift's ${opens}"
          "--dport 9998"
        ] m;
    };
    loki-loopback = {
      what = "black-pi's Loki on loopback";
      found =
        caught
          [
            "sam.fleet.listeners.loki is served here"
            "loopback"
          ]
          (
            failing (
              extend "black-pi" [ ({ lib, ... }: { homelab.loki.listenAddress = lib.mkForce "127.0.0.1"; }) ]
            )
          );
    };
    site-unlisted = {
      what = "sam.fleet.sites without herman on acer";
      found = caught [
        "modules/homelab/edge.nix serves"
        "but sam.fleet.sites is"
      ] (failing (withSites "acer-swift" (lib.remove "herman" acer.sam.fleet.sites)));
    };
    probe-exception-unlisted = {
      what = "sam.fleet.sites without ntfy on black-pi";
      found = caught [
        "probeExceptions names ntfy, which sam.fleet.sites does not list"
      ] (failing (withSites "black-pi" (lib.remove "ntfy" acer.sam.fleet.sites)));
    };
    machine-forgotten = {
      what = "a runtime host left out of sam.herdr.machines";
      found =
        caught
          [
            "sam.herdr.machines targets acer-swift msi-ms7758, not the runtime hosts"
          ]
          (
            failing (
              extend "lenovo" [
                (
                  { lib, ... }:
                  {
                    sam.herdr.machines = lib.mkForce (
                      lib.filter (m: m.target != "asus-b460m") lenovo.sam.herdr.machines
                    );
                  }
                )
              ]
            )
          );
    };
    table-without-asus = {
      what = "flake-modules/hosts.nix without asus-b460m, read by lenovo's machines assertion";
      found =
        let
          table = import ../flake-modules/hosts.nix;
          without = table // {
            configurations = table.configurations // {
              nixos = removeAttrs table.configurations.nixos [ "asus-b460m" ];
            };
          };
        in
        table.configurations.nixos ? asus-b460m
        && caught [ "sam.herdr.machines targets acer-swift msi-ms7758 asus-b460m, not the runtime hosts" ] (
          failing
            (hosts.lenovo.extendModules { modules = [ { _module.args.hostsTable = without; } ]; }).config
        );
    };
    inside-job-narrowed = {
      what = "black-pi's inside-names job without ntfy, which insideNames names";
      found =
        let
          base = hosts.black-pi.config.homelab.monitoring.server.scrapeConfigs;
          narrowed = map (
            j:
            if j.job_name == "inside-names" then
              j // { static_configs = lib.filter (sc: sc.labels.name != "ntfy") j.static_configs; }
            else
              j
          ) base;
        in
        caught [ "black-pi's rendered inside-names job probes" ] (
          jobWrong
            (hosts.black-pi.extendModules {
              modules = [ { homelab.monitoring.server.scrapeConfigs = lib.mkForce narrowed; } ];
            }).config
        );
    };
    inside-admitted-unprobed = {
      what = "acer's firewall admitting gateway-api, which black-pi does not probe";
      found =
        let
          fw = acer.networking.firewall;
        in
        !lib.elem "gateway-api" (insideNames "acer-swift" fw).probed
        &&
          insideWrong "acer-swift" (
            fw // { allowedTCPPorts = fw.allowedTCPPorts ++ [ listeners.gateway-api.port ]; }
          ) != [ ];
    };
    inside-admission-dropped = {
      what = "acer's firewall without its accept rules for node-exporter, which black-pi probes";
      found =
        let
          fw = acer.networking.firewall;
          port = "--dport ${toString listeners.node-exporter-acer-swift.port} ";
        in
        lib.elem "node-exporter-acer-swift" (insideNames "acer-swift" fw).probed
        &&
          insideWrong "acer-swift" (
            fw
            // {
              extraCommands = lib.concatStringsSep "\n" (
                lib.filter (l: !lib.hasInfix port l) (lib.splitString "\n" fw.extraCommands)
              );
            }
          ) != [ ];
    };
    exporter-off-fleet = {
      what = "node-exporter on off-fleet, which is not a fleet host";
      found = caught [
        "off-fleet has no sam.fleet listener node-exporter-off-fleet"
      ] (failing (offFleet [ ../modules/homelab/monitoring/node-exporter.nix ]));
    };
    collector-off-fleet = {
      what = "a collector on off-fleet, which has no fleet address";
      found = caught [ "off-fleet has no address in sam.fleet.hosts" ] (
        failing (offFleet [
          ../modules/homelab/journal-collector.nix
          { homelab.journalCollector.enable = true; }
        ])
      );
    };
    bound-off-port = {
      what = "prometheus bound off its listener's port, and a listener the drift check does not read";
      found =
        drift { prometheus = 9091; } == {
          prometheus = 9091;
        }
        && drift (removeAttrs (boundOn "black-pi" hosts.black-pi.config) [ "prometheus" ]) == { };
    };
    veth-egress-ports = {
      what = "the egress listeners' 4100 on ve-+ passes; 22 on ve-+, 4100 on a guest's own veth, or trusting ve-+ fails";
      found =
        let
          fw = hosts.black-pi.config.networking.firewall;
          open = iface: ports: {
            interfaces = fw.interfaces // {
              ${iface} = {
                allowedTCPPorts = ports;
                allowedUDPPorts = [ ];
                allowedTCPPortRanges = [ ];
                allowedUDPPortRanges = [ ];
              };
            };
          };
        in
        egressOnVeths != [ ]
        && firewallWrong "black-pi" (fw // open "ve-+" [ 4100 ]) == [ ]
        && firewallWrong "black-pi" (fw // open "ve-+" [ 22 ]) != [ ]
        && firewallWrong "black-pi" (fw // open "ve-dev1" [ 4100 ]) != [ ]
        &&
          firewallWrong "black-pi" (fw // { trustedInterfaces = fw.trustedInterfaces ++ [ "ve-+" ]; }) != [ ];
    };
    firewall-cross-read = {
      what = "a stray accept, a listener rule from a wrong source and an opened veth, read without network.nix";
      found =
        let
          fw = hosts.black-pi.config.networking.firewall;
        in
        firewallWrong "black-pi" (
          fw
          // {
            extraCommands =
              fw.extraCommands
              + "\niptables -w -A nixos-fw -s 192.168.10.50 -p tcp --dport 9100 -j nixos-fw-accept";
          }
        ) != [ ]
        &&
          firewallWrong "black-pi" (
            fw
            // {
              interfaces.ve-x = {
                allowedTCPPorts = [ 1 ];
                allowedUDPPorts = [ ];
                allowedTCPPortRanges = [ ];
                allowedUDPPortRanges = [ ];
              };
            }
          ) != [ ]
        &&
          firewallWrong "black-pi" (fw // { trustedInterfaces = fw.trustedInterfaces ++ [ "ve-x" ]; }) != [ ];
    };
  };

  facts = builtins.toJSON {
    inherit ports;
    lokiUrl = listeners.loki.url;
    prometheus = "http://${
      lib.head addresses.${listeners.prometheus.host}
    }:${toString listeners.prometheus.port}";
    pairs = lib.mapAttrsToList (_: e: {
      literal = "${lenovo.sam.fleet.hosts.${e.host}.address}:${toString e.port}";
      name = "${e.dnsName}:${toString e.port}";
    }) (listeners // { inherit (lenovo.sam.fleet) ntfy; });
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (
        lib.mapAttrs' (
          h: _:
          lib.nameValuePair "fleet-contract-${h}" (
            pkgs.writeText "fleet-contract-${h}" (lib.boolToString (perHost h))
          )
        ) hosts
        // lib.mapAttrs' (
          n: s:
          lib.nameValuePair "fleet-contract-seed-${n}" (
            assert expect "seeded: ${s.what} passes" s.found;
            pkgs.writeText "fleet-contract-seed-${n}" s.what
          )
        ) seeds
        // {
          fleet-contract-source =
            pkgs.runCommand "fleet-contract-source"
              {
                nativeBuildInputs = [ pkgs.python3 ];
                inherit facts;
                passAsFile = [ "facts" ];
              }
              ''
                python3 -I ${../scripts/test-fleet-source.py} ${self} "$factsPath"
                touch "$out"
              '';
        }
      );
    };
}
