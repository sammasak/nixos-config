{ config, lib, ... }:
let
  hosts = lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations;
  inherit (hosts) lenovo black-pi;
  settings = lenovo.services.ntfy-sh.settings;
  fleetTopics = import ../modules/homelab/ntfy-topics.nix;
  anonymousReads = [
    "homelab-alerts"
    "homelab-coordinator"
    "homelab-improvements"
    "homelab-owner"
    "homelab-urgent"
  ];
  grantsOf = who: lib.filter (lib.hasPrefix "${who}:") settings.auth-access;
  probeTopics = fleetTopics ++ [
    "personal-test"
    "personal-assistant"
    "homelab-alerts-raw"
  ];
  seededGrants = [
    "everyone:homelab-*:read-only"
    "everyone:personal-test:write-only"
    "fleet-publisher:*:read-write"
  ];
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
    "the fleet topics are the six" =
      lib.sort lib.lessThan fleetTopics == [
        "homelab-alerts"
        "homelab-coordinator"
        "homelab-improvements"
        "homelab-owner"
        "homelab-urgent"
        "homelab-watchdog"
      ];
    "sam.fleet.pageUrl's topic is a fleet topic" =
      lib.elem (topicOf lenovo.sam.fleet.pageUrl) fleetTopics;
    "cluster-watchdog's topic is a fleet topic" =
      lib.elem lenovo.homelab.clusterWatchdog.topic fleetTopics;
    "a topic no grant names is denied to everyone" = settings.auth-default-access == "deny-all";
    "the fleet publisher only writes, and only the fleet topics" =
      grantsOf "fleet-publisher" == map (t: "fleet-publisher:${t}:write-only") fleetTopics;
    "anonymous clients only read, and only the five topics the phone, alert-finding and the coordinator subscribe to" =
      grantsOf "everyone" == map (t: "everyone:${t}:read-only") anonymousReads;
    "only the owner's grant is a wildcard" =
      lib.filter (e: lib.hasInfix "*" e) settings.auth-access == [ "${owner}:*:read-write" ];
    "only the owner, the fleet publisher and everyone hold grants" =
      lib.length settings.auth-access
      == 1 + lib.length (grantsOf "fleet-publisher") + lib.length (grantsOf "everyone");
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
    "sam.fleet.coordinatorUrl's topic is a fleet topic" =
      lib.elem (topicOf lenovo.sam.fleet.coordinatorUrl) fleetTopics;
    "no egress publishes to homelab-coordinator" =
      lib.filterAttrs (_: c: lib.hasInfix "homelab-coordinator" (egressSite c)) ntfyEgress == { };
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
              spass=$(od -An -tx1 -N16 /dev/urandom | tr -d ' \n')
              shash=$(printf '%s\n' "$spass" | mkpasswd -s -m bcrypt -R 10)
              e=$(<"$envTemplate"); e=''${e//"${ph."ntfy/publisher_hash"}"/"$hash"}; e=''${e//"${ph."ntfy/publish_token"}"/"$token"}
              e=''${e//"${ph."ntfy/owner_hash"}"/"$ohash"}; e=''${e//"${ph."ntfy/owner_token"}"/"$otoken"}
              printf '%s\n' "$e" >ntfy.env
              h=$(<"$headerTemplate"); printf '%s\n' "''${h//"${ph."ntfy/publish_token"}"/"$token"}" >header
              set -a; . ./ntfy.env; set +a
              export NTFY_AUTH_USERS="$NTFY_AUTH_USERS,stranger:$shash:user" NTFY_VISITOR_REQUEST_LIMIT_EXEMPT_HOSTS=127.0.0.1
              pids=
              code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
              expect() { got=$(code "''${@:3}"); [ "$got" = "$2" ] || { echo "FAIL $1: $got, expected $2"; exit 1; }; echo "ok $1: $got"; }
              serve() {
                mkdir -p "$1"
                NTFY_LISTEN_HTTP=127.0.0.1:$2 NTFY_CACHE_FILE=$PWD/$1/cache.db NTFY_AUTH_FILE=$PWD/$1/user.db \
                  NTFY_ATTACHMENT_CACHE_DIR=$PWD/$1/attachments ntfy serve -c "$3" >"$1/log" 2>&1 &
                pids="$pids $!"
                for _ in $(seq 50); do curl -sf http://127.0.0.1:$2/v1/health >/dev/null && return; sleep 0.2; done
                echo "FAIL: ntfy $1 did not start"; cat "$1/log"; exit 1
              }
              matrix() {
                local u=$1 bad=0 t r fleet anon got
                want() { got=$(code "''${@:3}"); if [ "$got" = "$2" ]; then echo "ok $1: $got"; else echo "MISMATCH $1: $got, expected $2"; bad=1; fi; }
                for t in ${lib.escapeShellArgs probeTopics}; do
                  want "$t: the owner token's publish" 200 -H "Authorization: Bearer $otoken" -d "cached $t" $u/$t
                done
                for t in ${lib.escapeShellArgs probeTopics}; do
                  fleet=403; anon=403
                  case " ${toString fleetTopics} " in *" $t "*) fleet=200 ;; esac
                  case " ${toString anonymousReads} " in *" $t "*) anon=200 ;; esac
                  want "$t: anonymous publish" 403 -d anon $u/$t
                  want "$t: anonymous PUT" 403 -X PUT -d anon $u/$t
                  want "$t: the stranger's publish" 403 -u "stranger:$spass" -d stranger $u/$t
                  want "$t: a wrong token's publish" 401 -H "Authorization: Bearer tk_$(printf 'x%.0s' $(seq 29))" -d wrong $u/$t
                  want "$t: the fleet header's publish" $fleet -H @header -d "fleet $t" $u/$t
                  want "$t: the owner's app login publishes" 200 -u "${owner}:$password" -d app $u/$t
                  for r in json sse raw; do
                    want "$t/$r: anonymous cached read" $anon "$u/$t/$r?poll=1&since=all"
                    want "$t/$r: the stranger's cached read" $anon -u "stranger:$spass" "$u/$t/$r?poll=1&since=all"
                    want "$t/$r: the fleet header's cached read" 403 -H @header "$u/$t/$r?poll=1&since=all"
                    want "$t/$r: the owner token's cached read" 200 -H "Authorization: Bearer $otoken" "$u/$t/$r?poll=1&since=all"
                  done
                  want "$t: the owner's app login reads" 200 -u "${owner}:$password" "$u/$t/json?poll=1&since=all"
                  curl -s -H "Authorization: Bearer $otoken" "$u/$t/json?poll=1&since=all" | grep -q "\"message\":\"cached $t\"" \
                    || { echo "MISMATCH $t: the owner does not read the cached message back"; bad=1; }
                done
                want "a multi-topic read with one denied topic, anonymous" 403 "$u/homelab-alerts,homelab-watchdog/json?poll=1&since=all"
                want "a multi-topic read of two allowed topics, anonymous" 200 "$u/homelab-alerts,homelab-owner/json?poll=1&since=all"
                return $bad
              }
              u=http://127.0.0.1:${toString lenovo.sam.fleet.ntfy.port}
              serve live ${toString lenovo.sam.fleet.ntfy.port} ${lenovo.environment.etc."ntfy/server.yml".source}
              matrix $u || { echo "FAIL: lenovo's ntfy breaks the access matrix"; exit 1; }
              printf '%s' "$token" >ntfy_publish_token
              sed "s|@TOKENDIR@|$PWD|g" "$egressCaddyfile" >egress.Caddyfile
              HOME=$PWD caddy run --adapter caddyfile --config egress.Caddyfile >caddy.log 2>&1 &
              caddy=$!
              ${lib.concatImapStrings (i: h: ''
                e=http://127.0.0.1:${toString (egressPort + i)}
                for _ in $(seq 50); do [ "$(code -X POST $e/)" = 403 ] && break; sleep 0.2; done
                for t in ${
                  lib.escapeShellArgs (
                    lib.subtractLists [
                      "homelab-owner"
                      "homelab-coordinator"
                    ] fleetTopics
                  )
                }; do
                  expect "${h}'s egress: $t" 200 -d "via ${h}" $e/$t
                done
                expect "${h}'s egress: homelab-coordinator" 403 -d "coordinator via ${h}" $e/homelab-coordinator
                expect "${h}'s egress: homelab-owner" ${
                  if h == "lenovo" then "200" else "403"
                } -d "owner via ${h}" $e/homelab-owner
              '') egressHosts}
              owned() { curl -sf -H "Authorization: Bearer $otoken" "$u/homelab-owner/json?poll=1"; }
              owned | grep -q '"message":"owner via lenovo"' || { echo "FAIL: lenovo's owner page is not read back"; exit 1; }
              ! owned | grep -q '"message":"owner via acer-swift"' || { echo "FAIL: acer's owner page reached ntfy"; exit 1; }
              echo "ok only lenovo's egress pages the owner"
              kill $caddy
              account=$(curl -s -H @header $u/v1/account)
              case "$account" in *fleet-publisher*) ;; *) echo "FAIL: the fleet token reads no account"; exit 1 ;; esac
              case "$account" in *'$2'*) echo "FAIL: the fleet token's account view holds a hash"; exit 1 ;; esac
              echo "ok the fleet token's account view holds no password hash"
              got=$(code -H @header $u/v1/users)
              [ "$got" != 200 ] || { echo "FAIL: the fleet token lists users"; exit 1; }
              echo "ok the fleet token cannot list users or their hashes: $got"
              ${lib.concatImapStrings (
                i: g:
                let
                  port = toString (egressPort + 10 + i);
                in
                ''
                  serve seeded-${toString i} ${port} ${
                    (pkgs.formats.yaml { }).generate "seeded-${toString i}.yml" (
                      settings // { auth-access = settings.auth-access ++ [ g ]; }
                    )
                  }
                  if matrix http://127.0.0.1:${port} >seeded-${toString i}/matrix; then
                    echo ${lib.escapeShellArg "FAIL: the matrix passes with the seeded grant ${g}"}; exit 1
                  fi
                  echo ${lib.escapeShellArg "ok the seeded grant ${g} fails:"} "$(grep -m1 MISMATCH seeded-${toString i}/matrix)"
                ''
              ) seededGrants}
              kill $pids
              touch $out
            '';
      };
    };
}
