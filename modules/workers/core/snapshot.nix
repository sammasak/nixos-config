{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  group = (config.users.users.${cfg.user} or { }).group or "users";
  gid = config.users.groups.${group}.gid;
  snapshots = "${cfg.stateDir}/snapshots";
  kept = "${snapshots}/kept";
  guestHome = "/home/${cfg.user}";
  cwdSlug = "${lib.replaceStrings [ "/" ] [ "-" ] guestHome}-work-%i-repo";
  systemctl = "${config.systemd.package}/bin/systemctl";
  textfiles = "/run/node-exporter-textfile";
  task = name: "${cfg.stateDir}/${name}/home/work/%i/repo/.git/HEAD";
  resetter = lib.getExe (pkgs.callPackage ../../../pkgs/worker-reset/package.nix { });
  lock = name: "${snapshots}/${name}.lock";
  tombstone = name: "${snapshots}/${name}.discarded";
  mapped = name: id: toString (config.containers.${name}.privateUsers + id);
  flock = name: "${lib.getExe' pkgs.util-linux "flock"} ${lock name}";
  home = name: "${cfg.stateDir}/${name}/home";
  container = name: "container@${name}.service";
  events =
    name:
    let
      parts = lib.splitString "-" (
        lib.removeSuffix ".slice" config.systemd.services."container@${name}".serviceConfig.Slice
      );
    in
    "/sys/fs/cgroup/${
      lib.concatMapStringsSep "/" (i: "${lib.concatStringsSep "-" (lib.take i parts)}.slice") (
        lib.range 1 (lib.length parts)
      )
    }/${container name}/cgroup.events";
  snapshot = name: {
    description = "Snapshot of task %i in worker slot ${name}, the slot frozen while worker-snapshot-tar-${name}@%i reads it, after an archive of a task a reset discarded is kept in ${kept}";
    unitConfig.AssertPathExists = task name;
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = [
        "-${resetter} --keep ${snapshots}/${name}.tar.zst ${kept} ${lock name}"
        "${systemctl} freeze ${container name}"
      ];
      ExecStart = lib.concatStringsSep " " [
        "${
          lib.getExe (pkgs.callPackage ../../../pkgs/prom-textfile/package.nix { })
        } -I ${../../../scripts/worker-snapshot.py}"
        systemctl
        name
        "%i"
        config.networking.hostName
        "${snapshots}/${name}.tar.zst"
        textfiles
      ];
      ExecStopPost = [
        "-${systemctl} stop worker-snapshot-tar-${name}@%i.service"
        "${flock name} ${systemctl} thaw ${container name}"
      ];
      SuccessExitStatus = "3";
      TimeoutStartSec = "6min";
    };
  };
  tar =
    name:
    let
      part = "${snapshots}/${name}.%i.tar.zst.part";
      home' = home name;
      sessions = "/tmp/sessions";
    in
    {
      description = "The tar of task %i in worker slot ${name}, started by worker-snapshot-${name}@%i, which freezes the slot first; it refuses a guest that is not frozen";
      unitConfig.AssertPathExists = task name;
      serviceConfig = {
        Type = "oneshot";
        WorkingDirectory = home';
        PrivateTmp = true;
        ExecStart = [
          (lib.concatStringsSep " " [
            "${pkgs.findutils}/bin/find . -mindepth 1 -maxdepth 4"
            "( -path ./.claude/projects/${cwdSlug} -o -path ./.pi/agent/sessions/-${cwdSlug}-- )"
            "-fprint0 ${sessions} -prune"
            "-o ( -path ./.claude -o -path ./.claude/projects -o -path ./.pi -o -path ./.pi/agent -o -path ./.pi/agent/sessions )"
            "-o -prune"
          ])
          (lib.concatStringsSep " " [
            (flock name)
            "${resetter} --frozen ${events name} ${home'}/work/%i ${part} ${snapshots}/${name}.tar.zst"
            "${pkgs.gnutar}/bin/tar"
            "--zstd"
            "--xattrs"
            "--numeric-owner"
            "--owner=${toString cfg.uid}"
            "--group=${toString gid}"
            "--exclude=target"
            "--exclude=.devenv"
            "--exclude=.direnv"
            "--exclude=node_modules"
            "-cf"
            part
            "-C"
            home'
            "work/%i"
            "--null"
            "-T"
            sessions
          ])
        ];
        ExecStopPost = "${pkgs.coreutils}/bin/rm -f ${part}";
        SuccessExitStatus = "3";
        TimeoutStartSec = "5min";
        Environment = "PATH=${lib.getBin pkgs.zstd}/bin";
        TemporaryFileSystem = "/";
        BindReadOnlyPaths = [
          "/nix/store"
          "/bin/sh"
          home'
          "-${cfg.paths.cgroup}"
        ];
        PrivateDevices = true;
        BindPaths = [ snapshots ];
        PrivateNetwork = true;
        NoNewPrivileges = true;
      };
    };
  reset = name: {
    description = "Fresh task scratch for worker slot ${name}: the slot frozen while worker-reset-checker@${name} discards its work dirs";
    before = [ (container name) ];
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = "-${systemctl} freeze ${container name}";
      ExecStart = "${systemctl} start worker-reset-checker@${name}.service";
      ExecStopPost = [
        "-${systemctl} stop worker-reset-checker@${name}.service"
        "-${flock name} ${systemctl} thaw ${container name}"
      ];
      TimeoutStartSec = "11min";
    };
  };
  checker =
    name:
    let
      base = config.containers.${name}.privateUsers;
      snapshot = "${snapshots}/${name}.tar.zst";
    in
    {
      description = "The check and discard of worker slot ${name}'s work dirs, started by worker-reset@${name}, which freezes the slot first; it refuses a guest that is not frozen";
      path = [ pkgs.git ];
      environment = {
        GIT_CONFIG_NOSYSTEM = "1";
        GIT_CONFIG_GLOBAL = "/dev/null";
        HOME = "/";
      };
      serviceConfig = {
        Type = "oneshot";
        User = toString (base + cfg.uid);
        Group = toString (base + gid);
        ExecStart = "${resetter} ${cfg.paths.home}/work ${snapshot} ${events name} ${lock name}";
        SuccessExitStatus = "3";
        TimeoutStartSec = "10min";
        TemporaryFileSystem = "/";
        BindReadOnlyPaths = [
          "/nix/store"
          "-${snapshot}"
          "-${lock name}"
          "-${cfg.paths.cgroup}"
        ];
        BindPaths = [
          "-${home name}:${cfg.paths.home}"
          (tombstone name)
        ];
        PrivateDevices = true;
        PrivateNetwork = true;
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        ProtectClock = true;
        ProtectHostname = true;
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        SystemCallFilter = [ "@system-service" ];
        RestrictAddressFamilies = [ "AF_UNIX" ];
        PrivateIPC = true;
        ProcSubset = "pid";
        ProtectProc = "invisible";
      };
    };
  keep = name: {
    description = "Rename worker slot ${name}'s snapshot of a task worker-reset@${name} discarded into ${kept}, so the slot's next snapshot can run; nothing prunes ${kept}";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${resetter} --keep ${snapshots}/${name}.tar.zst ${kept} ${lock name}";
      TimeoutStartSec = "1min";
      TemporaryFileSystem = "/";
      BindPaths = [ snapshots ];
      BindReadOnlyPaths = [
        "/nix/store"
        (tombstone name)
        (lock name)
      ];
      CapabilityBoundingSet = "CAP_DAC_READ_SEARCH";
      PrivateDevices = true;
      PrivateNetwork = true;
      NoNewPrivileges = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      ProtectClock = true;
      ProtectHostname = true;
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallFilter = [ "@system-service" ];
      RestrictAddressFamilies = "none";
      PrivateIPC = true;
      ProcSubset = "pid";
      ProtectProc = "invisible";
    };
  };
in
{
  config = lib.mkIf (cfg.instances != { }) {
    systemd.tmpfiles.rules = [
      "d ${snapshots} 0700 root root -"
      "d ${kept} 0700 root root -"
    ]
    ++ lib.concatLists (
      lib.mapAttrsToList (name: _: [
        "f ${lock name} 0644 root root -"
        "f ${tombstone name} 0600 ${mapped name cfg.uid} ${mapped name gid} -"
        "h ${tombstone name} - - - - +a"
      ]) cfg.instances
    );
    systemd.services = lib.concatMapAttrs (name: _: {
      "worker-snapshot-${name}@" = snapshot name;
      "worker-snapshot-tar-${name}@" = tar name;
      "worker-reset@${name}" = reset name;
      "worker-reset-checker@${name}" = checker name;
      "worker-reset-keep@${name}" = keep name;
    }) cfg.instances;
    assertions = [
      {
        assertion =
          config.services.prometheus.exporters.node.enable
          && lib.elem "--collector.textfile.directory=${textfiles}" config.services.prometheus.exporters.node.extraFlags;
        message = "worker-snapshot-<slot>@ writes its metrics to ${textfiles}; a host with worker slots needs node-exporter reading it (modules/homelab/monitoring/node-exporter.nix).";
      }
    ];
  };
}
