{ config, lib, ... }:
let
  hosts = lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations;
  inherit (hosts) lenovo black-pi;
  settings = lenovo.services.ntfy-sh.settings;
  fleetTopics = map (e: lib.elemAt (lib.splitString ":" e) 1) (
    lib.filter (lib.hasPrefix "everyone:") settings.auth-access
  );
  owner = lib.head (
    map (e: lib.head (lib.splitString ":" e)) (
      lib.filter (lib.hasSuffix ":*:read-write") settings.auth-access
    )
  );
  egressPort = 18110;
  egressSite =
    c:
    lib.replaceStrings
      [ lenovo.sam.fleet.ntfy.url "${c.services.devEnvironments.paths.egress.credentials}/" ]
      [ "http://127.0.0.1:${toString lenovo.sam.fleet.ntfy.port}" "@TOKENDIR@/" ]
      (c.services.devEnvironments.egress.ntfy.site { name = "host"; });
  ntfyEgress = lib.filterAttrs (
    _: c: lib.elem "ntfy" (c.services.devEnvironments.hostEgress or [ ])
  ) hosts;
  topicOf = url: lib.removePrefix "${lenovo.sam.fleet.ntfy.url}/" url;
  header = c: c.sops.templates."ntfy-publish.header".path;
  credential = c: [ "ntfy-auth:${header c}" ];
  viaCredential = ''-H @"$CREDENTIALS_DIRECTORY/ntfy-auth"'';
  paging = lib.filterAttrs (_: c: c.homelab.failurePages or { } != { }) hosts;
  pages = lib.concatLists (
    lib.mapAttrsToList (
      h: c:
      lib.mapAttrsToList (n: _: {
        name = "${h}: ${n}-failed";
        unit = c.systemd.services."${n}-failed";
        inherit c;
      }) c.homelab.failurePages
    ) paging
  );
  runtime = lib.filterAttrs (
    _: c: c.sam.workers.ntfyUrl or null != null && c.services.devEnvironments.instances or { } != { }
  ) hosts;
  watchdog = map (n: lenovo.systemd.services.${n}) [
    "cluster-watchdog"
    "cluster-watchdog-page"
    "cluster-watchdog-ok"
  ];
  watchdogScript = lib.concatMapStrings (u: u.script) watchdog;
  am = black-pi.services.prometheus.alertmanager;
  hook =
    lib.head
      (lib.findFirst (r: r.name == "ntfy") null am.configuration.receivers).webhook_configs;
  amCredential = "ntfy-token:${black-pi.sops.secrets."ntfy/publish_token".path}";
  sendsToken = {
    "the fleet topics are the five" =
      lib.sort lib.lessThan fleetTopics == [
        "homelab-alerts"
        "homelab-improvements"
        "homelab-owner"
        "homelab-urgent"
        "homelab-watchdog"
      ];
    "sam.fleet.pageUrl's topic is a fleet topic" =
      lib.elem (topicOf lenovo.sam.fleet.pageUrl) fleetTopics;
    "cluster-watchdog's topic is a fleet topic" =
      lib.elem lenovo.homelab.clusterWatchdog.topic fleetTopics;
    "every other topic stays read-write without a login" = settings.auth-default-access == "read-write";
    "anyone reads a fleet topic, the fleet publisher also writes it" = lib.all (
      t:
      lib.elem "everyone:${t}:read-only" settings.auth-access
      && lib.elem "fleet-publisher:${t}:read-write" settings.auth-access
    ) fleetTopics;
    "a token or hash rotation restarts ntfy-sh" =
      lib.all (n: lib.elem "ntfy-sh.service" lenovo.sops.secrets.${n}.restartUnits)
        [
          "ntfy/publish_token"
          "ntfy/publisher_hash"
          "ntfy/owner_hash"
          "ntfy/owner_token"
        ];
    "a token rotation restarts Alertmanager" =
      lib.elem "alertmanager.service"
        black-pi.sops.secrets."ntfy/publish_token".restartUnits;
    "every failure page loads the header and sends it" =
      pages != [ ]
      && lib.all (
        p: p.unit.serviceConfig.LoadCredential == credential p.c && lib.hasInfix viaCredential p.unit.script
      ) pages;
    "every runtime host's dev-env-alert@ loads the header and its script sends it" =
      runtime != { }
      && lib.all (
        c:
        c.systemd.services."dev-env-alert@".serviceConfig.LoadCredential == credential c
        && lib.hasInfix viaCredential c.services.devEnvironments.alert.text
      ) (lib.attrValues runtime);
    "cluster-watchdog sends the header on each of its publishes" =
      lib.all (u: u.environment.NTFY_AUTH == header lenovo) (lib.tail watchdog)
      && lib.hasInfix ''"$NTFY_URL"'' watchdogScript
      &&
        lib.length (lib.splitString ''-H @"$NTFY_AUTH" "$NTFY_URL"'' watchdogScript)
        == lib.length (lib.splitString ''"$NTFY_URL"'' watchdogScript);
    "tailscale's page sends the header" =
      lib.hasInfix "-H @${header lenovo}" lenovo.systemd.services.tailscale-autoconnect.script;
    "Alertmanager's ntfy webhook sends the token it loads" =
      lib.elem amCredential black-pi.systemd.services.alertmanager.serviceConfig.LoadCredential
      &&
        hook.http_config.authorization.credentials_file
        == "/run/credentials/alertmanager.service/ntfy-token";
    "a new ntfy.env restarts ntfy-sh" =
      lib.elem "ntfy-sh.service"
        lenovo.sops.templates."ntfy.env".restartUnits;
    "only lenovo's egress publishes to homelab-owner" =
      lib.attrNames (lib.filterAttrs (_: c: lib.hasInfix "homelab-owner" (egressSite c)) ntfyEgress)
      == [ "lenovo" ];
    "the owner reads and writes every topic" = lib.elem "${owner}:*:read-write" settings.auth-access;
    "only lenovo declares the hashes and the owner's token" =
      lib.attrNames (
        lib.filterAttrs (
          _: c:
          lib.any (n: c.sops.secrets or { } ? ${n}) [
            "ntfy/publisher_hash"
            "ntfy/owner_hash"
            "ntfy/owner_token"
          ]
        ) hosts
      ) == [ "lenovo" ];
  };
  egressHosts = [
    "acer-swift"
    "lenovo"
  ];
  failed = lib.attrNames (lib.filterAttrs (_: ok: !ok) sendsToken);
  ph = lenovo.sops.placeholder;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        ntfy-access =
          assert lib.assertMsg (failed == [ ]) "ntfy-access: ${lib.concatStringsSep "; " failed}";
          pkgs.runCommand "ntfy-access-test"
            {
              nativeBuildInputs = [
                pkgs.curl
                pkgs.mkpasswd
                pkgs.caddy
                lenovo.services.ntfy-sh.package
              ];
              egressCaddyfile = pkgs.writeText "egress.Caddyfile" (
                ''
                  {
                    admin off
                    auto_https off
                  }
                ''
                + lib.concatImapStrings (i: h: ''
                  http://127.0.0.1:${toString (egressPort + i)} {
                    bind 127.0.0.1
                    ${egressSite hosts.${h}}
                  }
                '') egressHosts
              );
              envTemplate = pkgs.writeText "ntfy.env" lenovo.sops.templates."ntfy.env".content;
              headerTemplate =
                pkgs.writeText "ntfy-publish.header"
                  lenovo.sops.templates."ntfy-publish.header".content;
            }
            ''
              token=tk_$(od -An -tx1 -N15 /dev/urandom | tr -d ' \n' | cut -c1-29)
              hash=$(echo seeded-password | mkpasswd -s -m bcrypt -R 10)
              password=$(od -An -tx1 -N16 /dev/urandom | tr -d ' \n')
              ohash=$(printf '%s\n' "$password" | mkpasswd -s -m bcrypt -R 10)
              otoken=tk_$(od -An -tx1 -N15 /dev/urandom | tr -d ' \n' | cut -c1-29)
              e=$(<"$envTemplate"); e=''${e//"${ph."ntfy/publisher_hash"}"/"$hash"}; e=''${e//"${ph."ntfy/publish_token"}"/"$token"}
              e=''${e//"${ph."ntfy/owner_hash"}"/"$ohash"}; e=''${e//"${ph."ntfy/owner_token"}"/"$otoken"}
              printf '%s\n' "$e" >ntfy.env
              h=$(<"$headerTemplate"); printf '%s\n' "''${h//"${ph."ntfy/publish_token"}"/"$token"}" >header
              set -a; . ./ntfy.env; set +a
              NTFY_LISTEN_HTTP=127.0.0.1:${toString lenovo.sam.fleet.ntfy.port} NTFY_CACHE_FILE=$PWD/cache.db NTFY_AUTH_FILE=$PWD/user.db \
                NTFY_ATTACHMENT_CACHE_DIR=$PWD/attachments ntfy serve -c ${
                  lenovo.environment.etc."ntfy/server.yml".source
                } &
              u=http://127.0.0.1:${toString lenovo.sam.fleet.ntfy.port}
              for _ in $(seq 50); do curl -sf $u/v1/health >/dev/null && break; sleep 0.2; done
              code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
              expect() { got=$(code "''${@:3}"); [ "$got" = "$2" ] || { echo "FAIL $1: $got, expected $2"; exit 1; }; echo "ok $1: $got"; }
              for t in ${lib.escapeShellArgs fleetTopics}; do
                expect "$t: anonymous publish" 403 -d anon $u/$t
                expect "$t: a wrong token's publish" 401 -H "Authorization: Bearer tk_$(printf 'x%.0s' $(seq 29))" -d wrong $u/$t
                expect "$t: the header's publish" 200 -H @header -d "fleet $t" $u/$t
                expect "$t: anonymous read" 200 "$u/$t/json?poll=1"
                curl -sf "$u/$t/json?poll=1" | grep -q "\"message\":\"fleet $t\"" || { echo "FAIL $t: the published page is not read back"; exit 1; }
              done
              for t in personal-test homelab-alerts-raw; do
                expect "$t: anonymous publish" 200 -d anon $u/$t
                expect "$t: anonymous read" 200 "$u/$t/json?poll=1"
              done
              for t in ${lib.escapeShellArgs fleetTopics} personal-test; do
                expect "$t: the owner token's publish" 200 -H "Authorization: Bearer $otoken" -d owner $u/$t
                expect "$t: the owner token's read" 200 -H "Authorization: Bearer $otoken" "$u/$t/json?poll=1"
              done
              expect "homelab-urgent: the owner's app login publishes" 200 -u "${owner}:$password" -d app $u/homelab-urgent
              printf '%s' "$token" >ntfy_publish_token
              sed "s|@TOKENDIR@|$PWD|g" "$egressCaddyfile" >egress.Caddyfile
              HOME=$PWD caddy run --adapter caddyfile --config egress.Caddyfile >caddy.log 2>&1 &
              ${lib.concatImapStrings (i: h: ''
                e=http://127.0.0.1:${toString (egressPort + i)}
                for _ in $(seq 50); do [ "$(code -X POST $e/)" = 403 ] && break; sleep 0.2; done
                for t in ${lib.escapeShellArgs (lib.remove "homelab-owner" fleetTopics)}; do
                  expect "${h}'s egress: $t" 200 -d "via ${h}" $e/$t
                done
                expect "${h}'s egress: homelab-owner" ${
                  if h == "lenovo" then "200" else "403"
                } -d "owner via ${h}" $e/homelab-owner
              '') egressHosts}
              curl -sf "$u/homelab-owner/json?poll=1" | grep -q '"message":"owner via lenovo"' || { echo "FAIL: lenovo's owner page is not read back"; exit 1; }
              ! curl -sf "$u/homelab-owner/json?poll=1" | grep -q '"message":"owner via acer-swift"' || { echo "FAIL: acer's owner page reached ntfy"; exit 1; }
              echo "ok only lenovo's egress pages the owner"
              kill %2
              account=$(curl -s -H @header $u/v1/account)
              case "$account" in *fleet-publisher*) ;; *) echo "FAIL: the fleet token reads no account"; exit 1 ;; esac
              case "$account" in *'$2'*) echo "FAIL: the fleet token's account view holds a hash"; exit 1 ;; esac
              echo "ok the fleet token's account view holds no password hash"
              got=$(code -H @header $u/v1/users)
              [ "$got" != 200 ] || { echo "FAIL: the fleet token lists users"; exit 1; }
              echo "ok the fleet token cannot list users or their hashes: $got"
              kill %1
              touch $out
            '';
      };
    };
}
