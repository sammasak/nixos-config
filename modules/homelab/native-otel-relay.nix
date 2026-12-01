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
  relayConfig = pkgs.writeShellApplication {
    name = "native-otel-relay-config";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.gnugrep
    ];
    text = ''
      token_file="$CREDENTIALS_DIRECTORY/token"
      config_file="$RUNTIME_DIRECTORY/nginx.conf"
      token="$(cat "$token_file")"

      if ! printf '%s' "$token" | grep -Eq '^[A-Za-z0-9._~+/=-]+$'; then
        printf '%s\n' 'native-otel-relay: invalid bearer token format' >&2
        exit 1
      fi

      mkdir -p "$RUNTIME_DIRECTORY/client_body_temp" "$RUNTIME_DIRECTORY/proxy_temp"
      umask 077
      cat > "$config_file" <<EOF
      daemon off;
      pid $RUNTIME_DIRECTORY/nginx.pid;
      error_log stderr warn;
      events { worker_connections 32; }
      http {
        access_log off;
        client_body_temp_path $RUNTIME_DIRECTORY/client_body_temp;
        proxy_temp_path $RUNTIME_DIRECTORY/proxy_temp;
        # One bucket per environment (its egress proxy stamps X-Otel-Worker) and one for the host's own clients
        map \$http_x_otel_worker \$otlp_bucket { "" host; default w-\$http_x_otel_worker; }
        limit_req_zone \$otlp_bucket zone=otlp:1m rate=20r/s;
        server {
          listen 127.0.0.1:4319;
          server_tokens off;
          client_max_body_size 1m;
          limit_req zone=otlp burst=50 nodelay;
          limit_req_status 429;
          proxy_http_version 1.1;
          proxy_pass_request_headers off;
          proxy_set_header Host otlp.sammasak.dev;
          proxy_set_header Authorization "Bearer $token";
          proxy_set_header Content-Type \$http_content_type;
          proxy_set_header Content-Encoding \$http_content_encoding;
          proxy_set_header Accept \$http_accept;
          proxy_set_header X-Otel-Worker \$http_x_otel_worker;
          proxy_ssl_server_name on;
          proxy_ssl_name otlp.sammasak.dev;
          proxy_ssl_verify on;
          proxy_ssl_verify_depth 3;
          # off the LAN the edge is unreachable: fail in 3 s, not the default 60 s per request against 32 connections
          proxy_connect_timeout 3s;
          proxy_ssl_trusted_certificate ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt;
          location = /v1/metrics {
            if (\$request_method != POST) { return 405; }
            proxy_pass https://${edge}/v1/metrics;
          }
          location = /v1/logs {
            if (\$request_method != POST) { return 405; }
            proxy_pass https://${edge}/v1/logs;
          }
          location / { return 404; }
        }
      }
      EOF
      chmod 0600 "$config_file"
    '';
  };
in
{
  config = lib.mkIf config.sam.profile.nativeOtel {
    sops.secrets."native_otlp_auth" = {
      sopsFile = ../../secrets/claude/native-otlp-auth.yaml;
      key = "token";
      mode = "0400";
    };

    assertions = [
      {
        # LoadCredential reads it as root: no user process, an agent's tools included, needs the bearer token
        assertion =
          let
            s = config.sops.secrets.native_otlp_auth;
          in
          builtins.elem s.owner [
            null
            "root"
          ]
          && s.uid == 0
          && s.mode == "0400";
        message = "sam.profile.nativeOtel: the sops secret native_otlp_auth must be owned by root with mode 0400; only root reads it: the relay's LoadCredential and, on the OTLP intake, the alloy-otlp.env template.";
      }
    ];

    # nginx first parses the rendered config at service start; render it with the unit's own ExecStartPre and a
    # dummy token. The sandbox has no DNS, as a host booting offline has none: a proxy_pass host name fails here.
    system.checks = [
      (pkgs.runCommand "native-otel-relay-nginx-check" { nativeBuildInputs = [ pkgs.nginx ]; } ''
        mkdir credentials runtime
        printf '%s' dummy-token > credentials/token
        CREDENTIALS_DIRECTORY=$PWD/credentials RUNTIME_DIRECTORY=$PWD/runtime \
          ${relayConfig}/bin/native-otel-relay-config
        nginx -t -e stderr -p "$PWD/runtime/" -c "$PWD/runtime/nginx.conf"
        touch $out
      '')
    ];

    systemd.services.native-otel-relay = {
      description = "Credential-isolated OTLP metrics and logs relay";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [
        "network-online.target"
        "sops-nix.service"
      ];
      serviceConfig = {
        Type = "exec";
        DynamicUser = true;
        RuntimeDirectory = "native-otel-relay";
        RuntimeDirectoryMode = "0700";
        LoadCredential = [ "token:/run/secrets/native_otlp_auth" ];
        ExecStartPre = "${relayConfig}/bin/native-otel-relay-config";
        ExecStart = "${pkgs.nginx}/bin/nginx -c /run/native-otel-relay/nginx.conf -p /run/native-otel-relay/";
        ExecStopPost = "${pkgs.coreutils}/bin/rm -f /run/native-otel-relay/nginx.conf";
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
