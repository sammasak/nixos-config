{ config, lib, ... }:
let
  hosts = lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations;
  inherit (hosts) lenovo;
  settings = lenovo.services.ntfy-sh.settings;
  fleetTopics = map (e: lib.elemAt (lib.splitString ":" e) 1) (
    lib.filter (lib.hasPrefix "fleet-publisher:") settings.auth-access
  );
  topicOf = url: lib.removePrefix "${lenovo.sam.fleet.ntfy.url}/" url;
  provisioned = {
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
    "a token or hash rotation restarts ntfy-sh" =
      lib.all (n: lib.elem "ntfy-sh.service" lenovo.sops.secrets.${n}.restartUnits)
        [
          "ntfy/publish_token"
          "ntfy/publisher_hash"
        ];
  };
  failed = lib.attrNames (lib.filterAttrs (_: ok: !ok) provisioned);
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
      }
      ''
        token=tk_$(od -An -tx1 -N15 /dev/urandom | tr -d ' \n' | cut -c1-29)
        hash=$(echo seeded-password | mkpasswd -s -m bcrypt -R 10)
        e=$(<"$envTemplate"); e=''${e//"${ph."ntfy/publisher_hash"}"/"$hash"}; e=''${e//"${ph."ntfy/publish_token"}"/"$token"}
        printf '%s\n' "$e" >ntfy.env
        printf 'Authorization: Bearer %s\n' "$token" >header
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
          expect "$t: anonymous publish" 200 -d anon $u/$t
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
