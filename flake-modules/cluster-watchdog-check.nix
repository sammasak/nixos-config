{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  script = n: lenovo.systemd.services.${n}.script;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      scripts = pkgs.runCommand "cluster-watchdog-scripts" { } ''
        mkdir -p $out/bin
        cp ${pkgs.writeText "check.sh" (script "cluster-watchdog")} $out/check.sh
        cp ${pkgs.writeText "page.sh" (script "cluster-watchdog-page")} $out/page.sh
        cp ${pkgs.writeText "ok.sh" (script "cluster-watchdog-ok")} $out/ok.sh
        printf '%s\n' '#!${pkgs.runtimeShell}' \
          'title=""; body=""; prev=""' \
          'for a in "$@"; do case "$prev" in -H) case "$a" in Title:*) title=''${a#Title: } ;; esac ;; -d) body=$a ;; esac; prev=$a; done' \
          'if [ -n "$title" ]; then case "$body" in *"check itself failed"*) echo "SEND $title (crash)" ;; *) echo "SEND $title" ;; esac >>"$FAKE_LOG"; exit 0; fi' \
          '[ -z "''${FAKE_DOWN:-}" ] || exit 7' \
          'case "''${!#}" in *api/v2/alerts*) echo "[{\"labels\":{\"alertname\":\"Watchdog\"}}]" ;; esac' > $out/bin/curl
        chmod +x $out/bin/curl
      '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        cluster-watchdog-lenovo =
          pkgs.runCommand "cluster-watchdog-lenovo"
            {
              nativeBuildInputs = [
                pkgs.coreutils
                pkgs.gnugrep
              ];
            }
            ''
              export PATH=${scripts}/bin:$PATH STATE_DIRECTORY=$TMPDIR/state FAKE_LOG=$TMPDIR/log
              export NTFY_URL=http://ntfy.invalid/homelab-watchdog NTFY_AUTH=/dev/null
              mkdir -p "$STATE_DIRECTORY"
              failed=0
              run() { : >"$FAKE_LOG"; rc=0; bash -euo pipefail ${scripts}/$1.sh >/dev/null 2>&1 || rc=$?; echo "$rc [$(paste -sd'|' "$FAKE_LOG")]"; }
              ok() { if [ "$1" = "$2" ]; then echo "PASS: $3 -> $1"; else echo "FAIL: $3 -> $1, want $2"; failed=1; fi; }
              ok "$(FAKE_DOWN=1 run check)" "1 []" "everything down: the check exits 1 and sends nothing"
              ok "$(grep -o '•' "$STATE_DIRECTORY/current" | wc -l)" 3 "it writes the three failures to current"
              ok "$(MONITOR_SERVICE_RESULT=exit-code MONITOR_EXIT_STATUS=1 run page)" "0 [SEND Homelab alerting degraded]" "the check's exit 1: the page sends its failures"
              ok "$(MONITOR_SERVICE_RESULT=exit-code MONITOR_EXIT_STATUS=1 run page)" "0 []" "the same failures again at once: deduped"
              echo "$(( $(date +%s) - 21601 ))" >"$STATE_DIRECTORY/paged-at"
              ok "$(MONITOR_SERVICE_RESULT=exit-code MONITOR_EXIT_STATUS=1 run page)" "0 [SEND Homelab alerting still degraded]" "unchanged after 6 h: still degraded"
              ok "$(MONITOR_SERVICE_RESULT=exit-code MONITOR_EXIT_STATUS=226 run page)" "0 [SEND Homelab alerting degraded (crash)]" "a setup failure (226/NAMESPACE) with the last run's list in current: the crash is paged, not the stale list"
              ok "$(MONITOR_SERVICE_RESULT=exit-code MONITOR_EXIT_STATUS=226 run page)" "0 []" "the same crash again at once: deduped"
              ok "$(run page)" "0 [SEND Homelab alerting degraded (crash)]" "the page unit started without MONITOR_* (by hand): the crash text, never the list"
              ok "$(run check)" "0 []" "healthy: the check exits 0 and sends nothing"
              ok "$(run ok)" "0 [SEND Homelab alerting recovered|SEND watchdog OK]" "the ok unit: recovered and the heartbeat"
              ok "$(run ok)" "0 [SEND watchdog OK]" "then the heartbeat alone"
              [ "$failed" = 0 ]
              touch $out
            '';
      };
    };
}
