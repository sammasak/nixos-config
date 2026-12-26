{ lib, pkgs }:
let
  envNames = [
    "ARTEX_INTENT_BUDGET_TOKENS"
    "ARTEX_INTENT_BUDGET_TURNS"
    "ARTEX_JWT_KEY_DIR"
    "ARTEX_LLM_BASE_URL"
    "ARTEX_LLM_MODEL"
    "ARTEX_LLM_PROVIDER"
    "ARTEX_PG_DSN"
    "ARTEX_TASK_BUDGET_TOKENS"
    "ARTEX_TASK_BUDGET_TURNS"
    "LOCALE_ARCHIVE"
    "NORMA_DISABLE_RIPGREP"
    "PATH"
    "TZDIR"
  ];
  managerNames = [
    "LOCALE_ARCHIVE"
    "PATH"
    "TZDIR"
  ];
  dropIns = [
    "console-getty.service.d"
    "container-getty@.service.d"
    "dbus-broker.service.d"
    "dbus.service.d"
    "fstrim.timer.d"
    "getty@.service.d"
    "getty.target.d"
    "kmod-static-nodes.service.d"
    "lastlog2-import.service.d"
    "local-fs.target.d"
    "modprobe@.service.d"
    "multi-user.target.d"
    "network.target.d"
    "remote-fs.target.d"
    "serial-getty@.service.d"
    "systemd-backlight@.service.d"
    "systemd-bless-boot.service.d"
    "systemd-boot-random-seed.service.d"
    "systemd-coredumpd.service.d"
    "systemd-fsck@.service.d"
    "systemd-hostnamed.service.d"
    "systemd-importd.service.d"
    "systemd-journal-flush.service.d"
    "systemd-journald-audit.socket.d"
    "systemd-journald.service.d"
    "systemd-journald@.service.d"
    "systemd-localed.service.d"
    "systemd-logind.service.d"
    "systemd-makefs@.service.d"
    "systemd-mkswap@.service.d"
    "systemd-nspawn@.service.d"
    "systemd-oomd.service.d"
    "systemd-pcrextend.socket.d"
    "systemd-pcrlogin@.service.d"
    "systemd-pstore.service.d"
    "systemd-random-seed.service.d"
    "systemd-remount-fs.service.d"
    "systemd-sysctl.service.d"
    "systemd-timedated.service.d"
    "systemd-update-utmp.service.d"
    "systemd-user-sessions.service.d"
    "user-runtime-dir@.service.d"
    "user.slice.d"
    "user@.service.d"
  ];
  extraFlags = [
    "--inaccessible=/nix/var/nix/daemon-socket"
    "--inaccessible=/nix/var/nix/db"
    "--private-users-ownership=chown"
  ];
  execStart = "${lib.getExe pkgs.artex} -addr 10.234.0.2:8787 -data /var/lib/artex/data -proxy= -exec-uid -1";
  sorted = name: list: pkgs.writeText name (lib.concatLines (lib.sort lib.lessThan list));
  golden = {
    env = sorted "artex-env" envNames;
    manager = sorted "artex-manager" managerNames;
    dropIns = sorted "artex-drop-ins" dropIns;
    flags = sorted "artex-flags" extraFlags;
  };
in
rec {
  args =
    c:
    let
      container = c.containers.artex;
    in
    toString [
      container.config.system.build.etc
      (sorted "artex-bind-mounts" (
        lib.mapAttrsToList (
          n: m: "${n} ${toString m.hostPath} ${lib.boolToString m.isReadOnly}"
        ) container.bindMounts
      ))
      (sorted "artex-extra-flags" container.extraFlags)
    ];
  script = ''
    rendered() {
      s=$1/etc/systemd
      u=$s/system/artex.service
      bad=0
      grep '^Environment=' "$u" | sed -E 's/^Environment="?([A-Za-z_][A-Za-z0-9_]*)=.*/\1/' | sort > names
      diff -u ${golden.env} names || { echo "rendered: Environment names"; bad=1; }
      if grep -qE '^(EnvironmentFile|PassEnvironment)=' "$u"; then echo "rendered: EnvironmentFile or PassEnvironment"; bad=1; fi
      if [ "$(grep '^ExecStart=' "$u")" != ${lib.escapeShellArg "ExecStart=${execStart}"} ]; then echo "rendered: ExecStart"; bad=1; fi
      find -L "$s/system" -mindepth 1 -maxdepth 1 -name '*.d' -printf '%f\n' | LC_ALL=C sort > drop-ins
      LC_ALL=C sort ${golden.dropIns} | diff -u - drop-ins || { echo "rendered: drop-in directories"; bad=1; }
      if cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | grep -q '^DefaultEnvironment='; then echo "rendered: DefaultEnvironment"; bad=1; fi
      cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | sed -n 's/^ManagerEnvironment=//p' | tr ' ' '\n' | sed '/^$/d; s/=.*//' | sort > manager
      diff -u ${golden.manager} manager || { echo "rendered: ManagerEnvironment names"; bad=1; }
      if [ "$(ls "$s"/system-environment-generators)" != env-generator ]; then echo "rendered: environment generators"; bad=1; fi
      [ -s "$2" ] && { cat "$2"; echo "rendered: bind mounts"; bad=1; }
      diff -u ${golden.flags} "$3" || { echo "rendered: extra flags"; bad=1; }
      return $bad
    }
  '';
  check =
    c:
    pkgs.runCommandLocal "artex-rendered" { } ''
      ${script}
      rendered ${args c}
      touch $out
    '';
}
