{ config, lib, ... }:
let
  hosts = lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations;
  inherit (hosts) lenovo black-pi;
  settings = lenovo.services.ntfy-sh.settings;
  fleetTopics = map (e: lib.elemAt (lib.splitString ":" e) 1) (
    lib.filter (lib.hasPrefix "everyone:") settings.auth-access
  );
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
  watchdog = lenovo.systemd.services.cluster-watchdog;
  am = black-pi.services.prometheus.alertmanager;
  hook =
    lib.head
      (lib.findFirst (r: r.name == "ntfy") null am.configuration.receivers).webhook_configs;
  amCredential = "ntfy-token:${black-pi.sops.secrets."ntfy/publish_token".path}";
  sendsToken = {
    "the fleet topics are the four" =
      lib.sort lib.lessThan fleetTopics == [
        "homelab-alerts"
        "homelab-improvements"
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
        ];
    "a token rotation restarts Alertmanager" =
      lib.elem "alertmanager.service"
        black-pi.sops.secrets."ntfy/publish_token".restartUnits;
    "only lenovo declares the publisher hash" =
      lib.attrNames (lib.filterAttrs (_: c: c.sops.secrets or { } ? "ntfy/publisher_hash") hosts)
      == [ "lenovo" ];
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
      watchdog.environment.NTFY_AUTH == header lenovo
      &&
        lib.length (lib.splitString ''-H @"$NTFY_AUTH" "$NTFY_URL"'' watchdog.script)
        == lib.length (lib.splitString ''"$NTFY_URL"'' watchdog.script);
    "tailscale's page sends the header" =
      lib.hasInfix "-H @${header lenovo}" lenovo.systemd.services.tailscale-autoconnect.script;
    "Alertmanager's ntfy webhook sends the token it loads" =
      lib.elem amCredential black-pi.systemd.services.alertmanager.serviceConfig.LoadCredential
      &&
        hook.http_config.authorization.credentials_file
        == "/run/credentials/alertmanager.service/ntfy-token";
  };
  failed = lib.attrNames (lib.filterAttrs (_: ok: !ok) sendsToken);
  ph = lenovo.sops.placeholder;
in
{
  x86Checks.ntfy-access =
    { pkgs, ... }:
    assert lib.assertMsg (failed == [ ]) "ntfy-access: ${lib.concatStringsSep "; " failed}";
    pkgs.runCommand "ntfy-access-test"
      {
        nativeBuildInputs = [
          pkgs.curl
          pkgs.mkpasswd
          lenovo.services.ntfy-sh.package
        ];
        envTemplate = pkgs.writeText "ntfy.env" lenovo.sops.templates."ntfy.env".content;
        headerTemplate =
          pkgs.writeText "ntfy-publish.header"
            lenovo.sops.templates."ntfy-publish.header".content;
      }
      ''
        token=tk_$(od -An -tx1 -N15 /dev/urandom | tr -d ' \n' | cut -c1-29)
        hash=$(echo seeded-password | mkpasswd -s -m bcrypt -R 10)
        e=$(<"$envTemplate"); e=''${e//"${ph."ntfy/publisher_hash"}"/"$hash"}; e=''${e//"${ph."ntfy/publish_token"}"/"$token"}
        printf '%s\n' "$e" >ntfy.env
        h=$(<"$headerTemplate"); printf '%s\n' "''${h//"${ph."ntfy/publish_token"}"/"$token"}" >header
        set -a; . ./ntfy.env; set +a
        NTFY_LISTEN_HTTP=127.0.0.1:2586 NTFY_CACHE_FILE=$PWD/cache.db NTFY_AUTH_FILE=$PWD/user.db \
          NTFY_ATTACHMENT_CACHE_DIR=$PWD/attachments ntfy serve -c ${
            lenovo.environment.etc."ntfy/server.yml".source
          } &
        u=http://127.0.0.1:2586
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
        kill %1
        touch $out
      '';
}
