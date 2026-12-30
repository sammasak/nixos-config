{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) hosts;
  inherit (config.sam.fleet.listeners) prometheus;
  address = hosts.${prometheus.host}.address;
  api = "http://${address}:${toString prometheus.port}/api/v1/query";
  ranges = [
    "15m"
    "1h"
    "6h"
    "24h"
  ];
  steps = [
    "1m"
    "5m"
    "15m"
    "1h"
  ];
  limit = 100;
  maxBytes = 65536;
  expression = {
    name = "query";
    "in" = "query";
    required = true;
    description = "A PromQL expression; a range selector is at most [1h] (seconds, minutes or 1h), and a subquery or any other bracket, a regex character class included, is refused; offset and @ move the window back. Hosts are the instance label, e.g. 100 * (1 - node_memory_MemAvailable_bytes{instance=\"acer-swift\"} / node_memory_MemTotal_bytes{instance=\"acer-swift\"}) is acer-swift's memory use in percent.";
    schema = {
      type = "string";
      minLength = 1;
      maxLength = 1000;
    };
  };
  enumParam = name: values: description: {
    inherit name description;
    "in" = "query";
    required = true;
    schema = {
      type = "string";
      enum = values;
    };
  };
  spec = {
    openapi = "3.1.0";
    info = {
      title = "Prometheus";
      version = "1";
    };
    paths = {
      "/prometheus-query".get = {
        operationId = "prometheus_query";
        description = "Evaluate a PromQL expression now against the fleet's Prometheus, read-only; at most ${toString limit} series and ${toString maxBytes} bytes of Prometheus JSON.";
        parameters = [ expression ];
      };
      "/prometheus-range".get = {
        operationId = "prometheus_range";
        description = "Evaluate a PromQL expression over the last range at each step, ending now, read-only; at most ${toString limit} series and ${toString maxBytes} bytes of Prometheus JSON.";
        parameters = [
          expression
          (enumParam "range" ranges "How far back from now.")
          (enumParam "step" steps "The resolution.")
        ];
      };
    };
  };
  match = name: regex: {
    match = {
      type = "regex";
      inherit regex;
      parameter = {
        source = "url";
        inherit name;
      };
    };
  };
  oneOf = values: "^(${lib.concatStringsSep "|" values})$";
  env = name: {
    source = "url";
    inherit name;
    envname = lib.toUpper name;
  };
  hook = names: rules: query: {
    execute-command = lib.getExe pkgs.curl;
    pass-arguments-to-command =
      map
        (name: {
          source = "string";
          inherit name;
        })
        (
          [
            "--silent"
            "--show-error"
            "--fail-with-body"
            "--connect-timeout"
            "5"
            "--max-time"
            "20"
            "--max-filesize"
            (toString maxBytes)
            "--get"
          ]
          ++ lib.concatMap (n: [
            "--variable"
            "%${lib.toUpper n}"
          ]) names
          ++ [
            "--expand-url-query"
            "query=${query}"
            "--url-query"
            "timeout=15s"
            "--url-query"
            "limit=${toString limit}"
            api
          ]
        );
    pass-environment-to-command = map env names;
    trigger-rule.and = [
      (match "query" "^.{1,1000}$")
      (match "query" ''^(?:[^\[\]]|\[(?:[1-9][0-9]?s|[1-5]?[1-9]m|[1-5]0m|1h)\])+$'')
    ]
    ++ rules;
    trigger-rule-mismatch-http-response-code = 400;
    include-command-output-in-response = true;
    include-command-output-in-response-on-error = true;
    http-methods = [ "GET" ];
    response-headers = [
      {
        name = "Content-Type";
        value = "text/plain";
      }
    ];
  };
in
{
  config = lib.mkIf config.homelab.assistant.enable {
    homelab.assistant.toolServers.prometheus = {
      type = "openapi";
      url = "http://127.0.0.1:${toString config.homelab.assistant.fleet.port}/hooks";
      spec = builtins.toJSON spec;
      name = "Prometheus";
      description = "Read-only PromQL queries against the fleet's metrics, now or over the last day.";
    };

    services.webhook.hooks = {
      prometheus-query = hook [ "query" ] [ ] "{{QUERY}}";
      prometheus-range =
        hook
          [ "query" "range" "step" ]
          [
            (match "range" (oneOf ranges))
            (match "step" (oneOf steps))
          ]
          "({{QUERY}})[{{RANGE}}:{{STEP}}]";
    };

    systemd.services.webhook.serviceConfig.IPAddressAllow = [ address ];

    assertions = [
      {
        assertion = lib.elem config.networking.hostName prometheus.from;
        message = "modules/homelab/assistant-prometheus.nix: ${config.networking.hostName} queries Prometheus on ${prometheus.host}, so sam.fleet.listeners.prometheus.from names it.";
      }
    ];
  };
}
