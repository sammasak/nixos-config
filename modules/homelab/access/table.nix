{
  classes = {
    friends = {
      userTypes = [ "external" ];
      groups = [ "home-friends" ];
    };
    owners = {
      userTypes = [ "internal" ];
      groups = [
        "home-owners"
        "assistant-owners"
      ];
    };
    operators = {
      userTypes = [ "internal" ];
      groups = [
        "grafana-viewers"
        "grafana-admins"
        "artex-operators"
      ];
    };
    machines = {
      userTypes = [ ];
      groups = [ ];
    };
  };

  denied.friends = [
    "@apex"
    "@listeners"
    "artex"
    "grafana"
    "llm-gateway"
    "ntfy"
    "otlp"
  ];

  fleetOnly = [
    "@listeners"
    "otlp"
  ];

  networks = [
    "home-wifi"
    "lan"
    "fleet"
    "outside"
  ];

  apex = {
    status = "active";
    authentication = "authentik-forward-auth";
    anonymous = false;
    groups = [
      "grafana-viewers"
      "grafana-admins"
      "artex-operators"
    ];
    credentials = [ ];
    networks = [ "lan" ];
    enforcedBy = [
      "caddy"
      "authentik"
    ];
    pending = [ "#2199" ];
    launcher = {
      eligible = false;
      name = "Home";
      icon = "home";
      description = "The apex page itself, never a card: until #2199 it serves edge.nix's operator map behind the domain gate, which also admits superusers.";
      path = "/";
    };
  };

  listeners = {
    status = "active";
    authentication = "fleet-credential";
    anonymous = false;
    groups = [ ];
    credentials = [ "fleet-listener" ];
    networks = [ "fleet" ];
    enforcedBy = [ "firewall" ];
    pending = [ "#2195" ];
    launcher = {
      eligible = false;
      name = "Fleet listeners";
      icon = "server";
      description = "The sam.fleet.listeners ports as one row, not checked against that list: callers are fleet hosts, never a person.";
      path = null;
    };
  };

  sites = {
    auth = {
      status = "active";
      authentication = "authentik";
      anonymous = true;
      groups = [ ];
      credentials = [ ];
      networks = [
        "home-wifi"
        "lan"
      ];
      enforcedBy = [ "authentik" ];
      pending = [ ];
      launcher = {
        eligible = false;
        name = "Sign in";
        icon = "authentik";
        description = "The sign-in page; Authentik's own admin interface stays behind its superuser check.";
        path = "/";
      };
    };

    artex = {
      status = "active";
      authentication = "authentik-forward-auth";
      anonymous = false;
      groups = [ "artex-operators" ];
      credentials = [ ];
      networks = [ "lan" ];
      enforcedBy = [
        "caddy"
        "authentik"
        "artex"
      ];
      pending = [
        "#2193"
        "#2194"
      ];
      launcher = {
        eligible = true;
        name = "ARTEX";
        icon = "shield";
        description = "Security assessment of the fleet's listeners.";
        path = "/";
      };
    };

    grafana = {
      status = "active";
      authentication = "authentik-forward-auth-and-oidc";
      anonymous = false;
      groups = [
        "grafana-viewers"
        "grafana-admins"
      ];
      credentials = [ ];
      networks = [ "lan" ];
      enforcedBy = [
        "caddy"
        "authentik"
        "grafana"
      ];
      pending = [
        "#2193"
        "#2194"
      ];
      launcher = {
        eligible = true;
        name = "Grafana";
        icon = "grafana";
        description = "Fleet dashboards and alerts.";
        path = "/";
      };
    };

    herman = {
      status = "active";
      authentication = "none";
      anonymous = false;
      groups = [ "home-owners" ];
      credentials = [ ];
      networks = [ "lan" ];
      enforcedBy = [ "herman" ];
      pending = [
        "#2195"
        "#2204"
      ];
      launcher = {
        eligible = true;
        name = "Herman";
        icon = "map";
        description = "Trip planning on this device.";
        path = "/";
      };
    };

    llm-gateway = {
      status = "active";
      authentication = "project-key";
      anonymous = false;
      groups = [ ];
      credentials = [ "gateway-project-key" ];
      networks = [ "lan" ];
      enforcedBy = [
        "caddy"
        "llm-gateway"
      ];
      pending = [ "#2195" ];
      launcher = {
        eligible = false;
        name = "LLM gateway";
        icon = "cpu";
        description = "The model API for agents, by project key.";
        path = null;
      };
    };

    ntfy = {
      status = "active";
      authentication = "topic-token";
      anonymous = false;
      groups = [ ];
      credentials = [
        "ntfy-fleet-publisher"
        "ntfy-owner-token"
      ];
      networks = [ "lan" ];
      enforcedBy = [ "ntfy" ];
      pending = [ "#2219" ];
      launcher = {
        eligible = false;
        name = "ntfy";
        icon = "bell";
        description = "Push topics for native clients; the web interface has no human grant.";
        path = null;
      };
    };

    otlp = {
      status = "active";
      authentication = "bearer-token";
      anonymous = false;
      groups = [ ];
      credentials = [ "otlp-bearer" ];
      networks = [ "fleet" ];
      enforcedBy = [
        "caddy"
        "alloy"
      ];
      pending = [ ];
      launcher = {
        eligible = false;
        name = "OTLP";
        icon = "activity";
        description = "Telemetry intake from the fleet's relays.";
        path = null;
      };
    };

    chat = {
      status = "active";
      authentication = "authentik-oidc";
      anonymous = false;
      groups = [ "assistant-owners" ];
      credentials = [ ];
      networks = [ "lan" ];
      enforcedBy = [
        "caddy"
        "authentik"
        "open-webui"
      ];
      pending = [ "#2200" ];
      launcher = {
        eligible = true;
        name = "Chat";
        icon = "message";
        description = "The local assistant in Open WebUI.";
        path = "/";
      };
    };
  };
}
