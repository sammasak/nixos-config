# grafana.sammasak.dev on black-pi through upstream services.grafana, reached through Caddy on acer. Sign-in
# through Authentik (generic_oauth, no proxy auth), and only through it: users and roles come with the first OIDC
# sign-in. The dashboards are the host ones in ./dashboards, as ./dashboards.nix renders them.
{ config, lib, ... }:
let
  inherit (config.sam.fleet) hosts domain;
  inherit (config.sam.fleet.listeners) loki;
  address = hosts.${config.networking.hostName}.address;
  inherit (config.sam.fleet.listeners.grafana) port;
  keys = [
    "admin_user"
    "admin_password"
    "oidc_client_id"
    "oidc_client_secret"
    "secret_key"
  ];
  file = key: "$__file{/run/credentials/grafana.service/${key}}";
  auth = "https://auth.${domain}/application/o";
  # every dashboard parses at evaluation (importJSON throws), and each datasource reference anywhere in it (panels,
  # targets, templating, annotations) is a provisioned uid or a template variable; Grafana would only log the rest
  inherit (config.homelab.grafana) dashboards;
  dashboardDir = "grafana-dashboards";
  provisioned = config.services.grafana.provision.datasources.settings.datasources;
  uids = map (d: d.uid) provisioned;
  # a legacy string datasource resolves by name too; the rest are Grafana's built-in sources
  known =
    uids
    ++ map (d: d.name) provisioned
    ++ [
      "-- Grafana --"
      "-- Mixed --"
      "-- Dashboard --"
      "grafana"
    ];
  refs =
    v:
    if builtins.isAttrs v then
      lib.optional (v ? datasource) v.datasource ++ lib.concatMap refs (builtins.attrValues v)
    else if builtins.isList v then
      lib.concatMap refs v
    else
      [ ];
  uidOf = d: if builtins.isAttrs d then d.uid or null else d;
  unknownUids = lib.concatLists (
    lib.mapAttrsToList (
      f: j:
      map (u: "${f}: ${u}") (
        lib.filter (u: u != null && !lib.hasPrefix "$" u && !lib.elem u known) (map uidOf (refs j))
      )
    ) dashboards
  );
in
{
  imports = [ ./server.nix ];

  options.homelab.grafana.dashboards = lib.mkOption {
    type = lib.types.attrsOf (lib.types.attrsOf lib.types.anything);
    readOnly = true;
    default = (import ./dashboards.nix { inherit lib hosts; }).dashboards;
    description = "The provisioned dashboards by file name, host variables filled from sam.fleet.hosts; flake-modules/grafana-dashboards-check.nix checks these.";
  };

  config = lib.mkIf config.homelab.monitoring.server.enable {
    sops.secrets = lib.genAttrs (map (k: "grafana/${k}") keys) (_: {
      sopsFile = ../../../secrets/homelab/grafana.yaml;
      owner = "root";
      mode = "0400";
      restartUnits = [ "grafana.service" ];
    });

    services.grafana = {
      enable = true;
      settings = {
        server = {
          http_addr = address;
          http_port = port;
          domain = "grafana.${domain}";
          root_url = "https://grafana.${domain}";
        };
        # Grafana needs an admin to start and provision; nothing can sign in as it (below)
        security = {
          admin_user = file "admin_user";
          admin_password = file "admin_password";
          secret_key = file "secret_key";
        };
        # OIDC only: no login form, no basic auth. No local fallback either: with Authentik down, so is Grafana.
        auth.disable_login_form = true;
        "auth.basic".enabled = false;
        "auth.generic_oauth" = {
          enabled = true;
          name = "Authentik";
          allow_sign_up = true;
          auto_login = true;
          client_id = file "oidc_client_id";
          client_secret = file "oidc_client_secret";
          scopes = "openid email profile groups";
          auth_url = "${auth}/authorize/";
          token_url = "${auth}/token/";
          api_url = "${auth}/userinfo/";
          # Authentik sends no email for users without one (the owner account); without a fallback Grafana probes
          # <api_url>/emails and 404s.
          email_attribute_path = "email || join('', [preferred_username, '@users.${domain}'])";
          login_attribute_path = "preferred_username";
          # members of Authentik's grafana-admins group are org Admin, anyone else Viewer
          role_attribute_path = "contains(groups[*], 'grafana-admins') && 'Admin' || 'Viewer'";
          use_pkce = true;
        };
      };
      provision = {
        enable = true;
        datasources.settings = {
          apiVersion = 1;
          datasources = [
            {
              name = "Prometheus";
              type = "prometheus";
              uid = "prometheus";
              url = "http://${address}:${toString config.services.prometheus.port}";
              access = "proxy";
              isDefault = true;
            }
            {
              name = "Loki";
              type = "loki";
              uid = "loki";
              inherit (loki) url;
              access = "proxy";
            }
          ];
        };
        dashboards.settings.providers = [
          {
            name = "homelab";
            folder = "Observability";
            # a file gone from the directory deletes its dashboard; with true Grafana only unprovisions it, and it stays
            disableDeletion = false;
            # a fixed path: Grafana keys a dashboard by its file name under it; with deletion on, a path that moves
            # per deploy would delete and recreate every dashboard (new id, history lost). setup-etc removes a
            # dropped file's link
            options.path = "/etc/${dashboardDir}";
          }
        ];
      };
    };

    environment.etc = lib.mapAttrs' (
      f: d: lib.nameValuePair "${dashboardDir}/${f}" { source = builtins.toFile f (builtins.toJSON d); }
    ) dashboards;

    systemd.services.grafana = {
      environment.GOMEMLIMIT = "320MiB";
      serviceConfig = {
        LoadCredential = map (k: "${k}:${config.sops.secrets."grafana/${k}".path}") keys;
        # Grafana alone peaked at 354 MB
        MemoryMax = "384M";
        # DHCP: .137 can appear after the unit, and upstream's Restart=on-failure would spend its start limit at once
        RestartSec = 10;
        MemorySwapMax = 0;
      };
    };

    assertions = [
      {
        assertion =
          let
            s = config.services.grafana.settings;
          in
          s.auth.disable_login_form
          && !s."auth.basic".enabled
          && !(s."auth.proxy".enabled or false)
          && !(s."auth.anonymous".enabled or false);
        message = "modules/homelab/monitoring/grafana.nix: keep the login form, basic, proxy and anonymous auth off; the admin password copied from the cluster is weak, and sign-in goes through Authentik.";
      }
      {
        assertion = config.sam.hostSecrets.enable;
        message = "modules/homelab/monitoring/grafana.nix: its credentials are sops secrets; set sam.hostSecrets.enable.";
      }
      {
        assertion = unknownUids == [ ];
        message = "modules/homelab/monitoring/grafana.nix: dashboard datasources not provisioned (${toString uids}): ${lib.concatStringsSep ", " unknownUids}.";
      }
    ];
  };
}
