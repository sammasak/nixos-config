{ config, lib, ... }:
let
  matrix = import ../modules/homelab/access/matrix.nix lib;
  table = import ../modules/homelab/access/table.nix;
  acerSystem = config.flake.nixosConfigurations.acer-swift;
  acer = acerSystem.config;
  inherit (acer.sam.fleet) sites domain lanCidr;
  gate = lib.splitString "\n" (
    builtins.readFile ../modules/homelab/authentik/blueprints/custom/domain-gate.yaml
  );
  bound =
    key:
    lib.concatMap (
      l:
      let
        m = builtins.match " *${key}: !KeyOf ([a-z-]+)" l;
      in
      lib.optional (m != null) (lib.head m)
    ) gate;
  edgeOf =
    c:
    let
      apexHost = c.services.caddy.virtualHosts.${domain} or null;
      has = t: apexHost != null && lib.hasInfix t apexHost.extraConfig;
    in
    {
      served = apexHost != null;
      lanOnly = has "@outside not remote_ip ${lanCidr}\n" && has "respond @outside 403\n";
      groups = bound "group";
      policies = bound "policy";
    };
  edge = edgeOf acer;
  unguarded =
    edgeOf
      (acerSystem.extendModules {
        modules = [
          {
            services.caddy.virtualHosts.${domain}.extraConfig = lib.mkForce ''
              route {
                @outside not remote_ip ${lanCidr}
                import authentik
                file_server
              }
            '';
          }
        ];
      }).config;
  human = type: groups: network: {
    kind = "human";
    inherit type groups network;
  };
  machine = credential: network: {
    kind = "machine";
    inherit credential network;
  };
  friend = human "external" [ "home-friends" ];
  internal = human "internal";
  fixtures = {
    anonymous-lan = {
      who = {
        kind = "anonymous";
        network = "lan";
      };
      allow = [ "auth" ];
      cards = [ ];
    };
    anonymous-outside = {
      who = {
        kind = "anonymous";
        network = "outside";
      };
      allow = [ ];
      cards = [ ];
    };
    friend-on-wifi = {
      who = friend "home-wifi";
      allow = [ "auth" ];
      cards = [ ];
    };
    friend-off-wifi = {
      who = friend "outside";
      allow = [ ];
      cards = [ ];
    };
    friend-on-lan = {
      who = friend "lan";
      allow = [ "auth" ];
      cards = [ ];
    };
    disabled-friend = {
      who = friend "home-wifi" // {
        active = false;
      };
      allow = [ "auth" ];
      cards = [ ];
    };
    friend-with-privileged-groups = {
      who = human "external" [
        "home-friends"
        "home-owners"
        "assistant-owners"
        "grafana-admins"
        "artex-operators"
      ] "lan";
      allow = [ "auth" ];
      cards = [ ];
    };
    internal-without-grants = {
      who = internal [ ] "lan";
      allow = [ "auth" ];
      cards = [ ];
    };
    grafana-viewer = {
      who = internal [ "grafana-viewers" ] "lan";
      allow = [
        "@apex"
        "auth"
        "grafana"
      ];
      cards = [ "grafana" ];
    };
    grafana-admin = {
      who = internal [ "grafana-admins" ] "lan";
      allow = [
        "@apex"
        "auth"
        "grafana"
      ];
      cards = [ "grafana" ];
    };
    grafana-admin-on-wifi = {
      who = internal [ "grafana-admins" ] "home-wifi";
      allow = [ "auth" ];
      cards = [ ];
    };
    artex-operator = {
      who = internal [ "artex-operators" ] "lan";
      allow = [
        "@apex"
        "artex"
        "auth"
      ];
      cards = [ "artex" ];
    };
    disabled-operator = {
      who = internal [ "artex-operators" "grafana-admins" ] "lan" // {
        active = false;
      };
      allow = [ "auth" ];
      cards = [ ];
    };
    owner = {
      who = internal [
        "home-owners"
        "assistant-owners"
      ] "lan";
      allow = [
        "auth"
        "chat"
        "herman"
      ];
      cards = [
        "chat"
        "herman"
      ];
    };
    otlp-relay = {
      who = machine "otlp-bearer" "fleet";
      allow = [ "otlp" ];
      cards = [ ];
    };
    otlp-token-from-lan = {
      who = machine "otlp-bearer" "lan";
      allow = [ ];
      cards = [ ];
    };
    gateway-project = {
      who = machine "gateway-project-key" "lan";
      allow = [ "llm-gateway" ];
      cards = [ ];
    };
    gateway-key-on-wifi = {
      who = machine "gateway-project-key" "home-wifi";
      allow = [ ];
      cards = [ ];
    };
    fleet-publisher = {
      who = machine "ntfy-fleet-publisher" "lan";
      allow = [ "ntfy" ];
      cards = [ ];
    };
    owner-ntfy-client = {
      who = machine "ntfy-owner-token" "lan";
      allow = [ "ntfy" ];
      cards = [ ];
    };
    fleet-listener-caller = {
      who = machine "fleet-listener" "fleet";
      allow = [ "@listeners" ];
      cards = [ ];
    };
    revoked-machine = {
      who = machine "otlp-bearer" "fleet" // {
        active = false;
      };
      allow = [ ];
      cards = [ ];
    };
  };
  probed = t: lib.attrNames (matrix.rows t) ++ [ "wiki" ];
  mismatches =
    t:
    lib.concatLists (
      lib.mapAttrsToList (
        id: f:
        map (n: "${id} on ${n}: expected ${if lib.elem n f.allow then "allow" else "deny"}") (
          lib.filter (n: matrix.allows t f.who n != lib.elem n f.allow) (probed t)
        )
        ++ lib.optional (
          matrix.cards t f.who != f.cards
        ) "${id}: cards ${toString (matrix.cards t f.who)}, expected ${toString f.cards}"
      ) fixtures
    );
  verdict =
    t: s: e:
    matrix.failures t s ++ matrix.apexFailures t e ++ mismatches t;
  site = name: patch: lib.recursiveUpdate table { sites.${name} = patch; };
  redAt =
    e: what: t: s: reason:
    let
      v = verdict t s e;
    in
    lib.assertMsg (lib.any (lib.hasInfix reason) v) "home-access-matrix: ${what} passes; got ${toString v}";
  red = redAt edge;
  expect = what: ok: lib.assertMsg ok "home-access-matrix: ${what}";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        home-access-matrix = pkgs.writeText "home-access-matrix" (
          assert expect "the table fails: ${lib.concatStringsSep "; " (verdict table sites edge)}" (
            verdict table sites edge == [ ]
          );
          assert expect "the edge facts read nothing: ${builtins.toJSON edge}" (
            edge.served && edge.lanOnly && edge.groups != [ ]
          );
          assert redAt unguarded "an apex vhost whose LAN guard answers nothing" table sites
            "@apex: admits lan, but the edge has no network guard";
          assert redAt (edge // { policies = edge.policies ++ [ "anyone" ]; })
            "a domain-gate policy binding the table does not model"
            table
            sites
            "@apex: the domain gate also admits by policy anyone";
          assert red "an unclassified new site" table (
            sites ++ [ "wiki" ]
          ) "wiki is served (sam.fleet.sites) but has no access rule";
          assert red "a site dropped from sam.fleet.sites" table (lib.remove "otlp" sites)
            "otlp has an active access rule but is not in sam.fleet.sites";
          assert red "chat served while inactive" (site "chat" {
            status = "inactive";
          }) sites "chat is served but its access rule is inactive";
          assert red "an exposed machine endpoint" (site "otlp" {
            networks = [
              "fleet"
              "outside"
            ];
          }) sites "otlp: a machine endpoint must grant no person";
          assert red "fleet listeners opened to the flat LAN" (lib.recursiveUpdate table {
            listeners.networks = [
              "fleet"
              "lan"
            ];
          }) sites "@listeners: fleet-only, but admits fleet lan";
          assert red "otlp opened to the flat LAN" (site "otlp" {
            networks = [
              "fleet"
              "lan"
            ];
          }) sites "otlp: fleet-only, but admits fleet lan";
          assert red "a firewall-only endpoint left off the fleet-only list" (lib.recursiveUpdate table {
            sites.llm-gateway.authentication = "fleet-credential";
          }) sites "llm-gateway: enforced by fleet credential alone";
          assert red "a machine endpoint with a person's grant" (site "ntfy" {
            groups = [ "home-owners" ];
            launcher.eligible = true;
            launcher.path = "/";
          }) sites "ntfy: a machine endpoint must grant no person";
          assert red "a friend granted Grafana" (site "grafana" {
            groups = [
              "grafana-viewers"
              "grafana-admins"
              "home-friends"
            ];
          }) sites "grafana: denied to friends, but grants it";
          assert red "a friend granted Grafana, by its fixture" (site "grafana" {
            groups = [
              "grafana-viewers"
              "grafana-admins"
              "home-friends"
            ];
          }) sites "friend-on-lan on grafana: expected deny";
          assert red "a hidden but reachable operator app" (site "artex" {
            launcher.eligible = false;
          }) sites "artex: grants artex-operators but is hidden from the launcher";
          assert red "a grant to an undeclared group" (site "grafana" {
            groups = [ "everyone" ];
          }) sites "grafana: grants everyone, which no identity class declares";
          assert red "an unknown field" (site "herman" {
            owner = "me";
          }) sites "herman: its fields must be exactly";
          assert red "a served apex whose row is inactive" (lib.recursiveUpdate table {
            apex.status = "inactive";
          }) sites "@apex: the edge serves the apex, but its row is inactive";
          assert redAt (edge // { served = false; }) "an active apex row the edge does not serve" table sites
            "@apex: the edge does not serve the apex, but its row is active";
          assert red "an apex group the domain gate does not admit" (lib.recursiveUpdate table {
            apex.groups = table.apex.groups ++ [ "home-owners" ];
          }) sites "@apex: grants";
          assert red "an apex opened beyond the edge's LAN guard" (lib.recursiveUpdate table {
            apex.networks = [
              "lan"
              "home-wifi"
            ];
          }) sites "@apex: admits lan home-wifi, but the edge answers the LAN alone";
          assert redAt (edge // { lanOnly = false; }) "an apex row narrower than an unguarded edge" table
            sites
            "@apex: admits lan, but the edge has no network guard";
          assert red "an apex as a launcher card" (lib.recursiveUpdate table {
            apex.launcher.eligible = true;
          }) sites "@apex: is the page the cards sit on";
          assert red "a friend granted the apex map" (lib.recursiveUpdate table {
            apex.groups = table.apex.groups ++ [ "home-friends" ];
          }) sites "@apex: denied to friends, but grants it";
          assert red "a group grant with no authentication and no issue" (site "herman" {
            pending = [ ];
          }) sites "herman: grants by group with no authentication";
          assert red "an anonymous ARTEX" (site "artex" {
            anonymous = true;
          }) sites "artex: denied to friends, but grants it";
          assert red "an operator grant that opens another app" (site "artex" {
            groups = [
              "artex-operators"
              "grafana-viewers"
            ];
          }) sites "grafana-viewer on artex: expected deny";
          "ok"
        );
      };
    };
}
