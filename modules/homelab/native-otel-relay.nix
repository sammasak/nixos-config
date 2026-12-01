# Credential-isolated OTLP relay on every nativeOtel host: Claude, Codex and the environments' egress proxy
# send here, and only this unit reads the gateway token.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  # the edge host (edge.nix), by address: otlp.sammasak.dev answers only it (lenovo's *.sammasak.dev rewrite), and a
  # name in proxy_pass would make nginx's start, or with `resolver` every request, depend on DNS. SNI and Host keep the name
  edge = config.sam.fleet.hosts.${config.sam.fleet.edge}.address;
  runtime = "/run/native-otel-relay";
  credentials = "/run/credentials/native-otel-relay.service";
  nginxConf = pkgs.writeText "native-otel-relay.conf" ''
    daemon off;
    pid ${runtime}/nginx.pid;
    error_log stderr warn;
    events { worker_connections 32; }
    http {
      access_log off;
      client_body_temp_path ${runtime}/client_body_temp;
      proxy_temp_path ${runtime}/proxy_temp;
      # One bucket per environment (its egress proxy stamps X-Otel-Worker) and one for the host's own clients
      map $http_x_otel_worker $otlp_bucket { "" host; default w-$http_x_otel_worker; }
      limit_req_zone $otlp_bucket zone=otlp:1m rate=20r/s;
      server {
        listen 127.0.0.1:4319;
        server_tokens off;
        client_max_body_size 1m;
        limit_req zone=otlp burst=50 nodelay;
        limit_req_status 429;
        proxy_http_version 1.1;
        proxy_pass_request_headers off;
        proxy_set_header Host otlp.sammasak.dev;
        include ${credentials}/auth.conf;
        proxy_set_header Content-Type $http_content_type;
        proxy_set_header Content-Encoding $http_content_encoding;
        proxy_set_header Accept $http_accept;
        proxy_set_header X-Otel-Worker $http_x_otel_worker;
        proxy_ssl_server_name on;
        proxy_ssl_name otlp.sammasak.dev;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 3;
        # off the LAN the edge is unreachable: fail in 3 s, not the default 60 s per request against 32 connections
        proxy_connect_timeout 3s;
        proxy_ssl_trusted_certificate ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt;
        location = /v1/metrics {
          if ($request_method != POST) { return 405; }
          proxy_pass https://${edge}/v1/metrics;
        }
        location = /v1/logs {
          if ($request_method != POST) { return 405; }
          proxy_pass https://${edge}/v1/logs;
        }
        location / { return 404; }
      }
    }
  '';
in
{
  config = lib.mkIf config.sam.profile.nativeOtel {
    sops.secrets."native_otlp_auth" = {
      sopsFile = ../../secrets/claude/native-otlp-auth.yaml;
      key = "token";
      mode = "0400";
    };
    sops.templates."native-otel-relay-auth.conf" = {
      content = "proxy_set_header Authorization \"Bearer ${config.sops.placeholder.native_otlp_auth}\";\n";
      restartUnits = [ "native-otel-relay.service" ];
    };

    assertions = [
      {
        # root alone reads the token and the auth.conf LoadCredential hands over: no user process, an agent's tools included, needs it
        assertion =
          lib.all
            (
              s:
              builtins.elem s.owner [
                null
                "root"
              ]
              && s.uid == 0
              && s.mode == "0400"
            )
            [
              config.sops.secrets.native_otlp_auth
              config.sops.templates."native-otel-relay-auth.conf"
            ];
        message = "sam.profile.nativeOtel: the sops secret native_otlp_auth and the relay's auth.conf template must be owned by root with mode 0400; only root reads them: sops-nix rendering the template, LoadCredential handing it to the relay and, on the OTLP intake, the alloy-otlp.env template.";
      }
    ];

    # The sandbox has no DNS, as a host booting offline has none: a proxy_pass host name fails here.
    system.checks = [
      (pkgs.runCommand "native-otel-relay-nginx-check" { nativeBuildInputs = [ pkgs.nginx ]; } ''
        mkdir -p credentials runtime/client_body_temp runtime/proxy_temp
        printf '%s\n' 'proxy_set_header Authorization "Bearer dummy-token";' > credentials/auth.conf
        sed -e "s|${runtime}|$PWD/runtime|g" -e "s|${credentials}|$PWD/credentials|g" ${nginxConf} > nginx.conf
        nginx -t -e stderr -p "$PWD/runtime/" -c "$PWD/nginx.conf"
        touch $out
      '')
    ];

    systemd.services.native-otel-relay = {
      description = "Credential-isolated OTLP metrics and logs relay";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      serviceConfig = {
        Type = "exec";
        DynamicUser = true;
        RuntimeDirectory = [
          "native-otel-relay"
          "native-otel-relay/client_body_temp"
          "native-otel-relay/proxy_temp"
        ];
        RuntimeDirectoryMode = "0700";
        LoadCredential = [ "auth.conf:${config.sops.templates."native-otel-relay-auth.conf".path}" ];
        ExecStart = "${pkgs.nginx}/bin/nginx -e stderr -c ${nginxConf} -p ${runtime}/";
        Restart = "on-failure";
        RestartSec = 5;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        NoNewPrivileges = true;
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
      };
    };
  };
}
