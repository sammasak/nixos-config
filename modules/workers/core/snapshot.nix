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
  guestHome = "/home/${cfg.user}";
  cwdSlug = "${lib.replaceStrings [ "/" ] [ "-" ] guestHome}-work-%i-repo";
  systemctl = "${config.systemd.package}/bin/systemctl";
  textfiles = "/run/node-exporter-textfile";
  task = name: "${cfg.stateDir}/${name}/home/work/%i/repo/.git/HEAD";
  snapshot = name: {
    description = "Snapshot of task %i in worker slot ${name}, the slot frozen while worker-snapshot-tar-${name}@%i reads it";
    unitConfig.AssertPathExists = task name;
    serviceConfig = {
      Type = "oneshot";
      ExecStartPre = "${systemctl} freeze container@${name}.service";
      ExecStart = lib.concatStringsSep " " [
        "${pkgs.python3}/bin/python3 -I ${../../../scripts/worker-snapshot.py}"
        systemctl
        name
        "%i"
        config.networking.hostName
        "${snapshots}/${name}.tar.zst"
        textfiles
      ];
      ExecStopPost = [
        "-${systemctl} stop worker-snapshot-tar-${name}@%i.service"
        "${systemctl} thaw container@${name}.service"
      ];
      TimeoutStartSec = "6min";
    };
  };
  tar =
    name:
    let
      part = "${snapshots}/${name}.tar.zst.part";
      home = "${cfg.stateDir}/${name}/home";
      sessions = "/tmp/sessions";
    in
    {
      description = "The tar of task %i in worker slot ${name}, started only by worker-snapshot-${name}@%i, which freezes the slot first";
      unitConfig.AssertPathExists = task name;
      serviceConfig = {
        Type = "oneshot";
        WorkingDirectory = home;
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
            "${pkgs.gnutar}/bin/tar"
            "--zstd"
            "--numeric-owner"
            "--owner=${toString cfg.uid}"
            "--group=${toString gid}"
            "--exclude=target"
            "--exclude=.devenv"
            "--exclude=.direnv"
            "--exclude=node_modules"
            "--exclude=result*"
            "-cf"
            part
            "-C"
            home
            "work/%i"
            "--null"
            "-T"
            sessions
          ])
          "${pkgs.coreutils}/bin/mv -f ${part} ${snapshots}/${name}.tar.zst"
        ];
        ExecStopPost = "${pkgs.coreutils}/bin/rm -f ${part}";
        TimeoutStartSec = "5min";
        Environment = "PATH=${lib.getBin pkgs.zstd}/bin";
        TemporaryFileSystem = "/";
        BindReadOnlyPaths = [
          "/nix/store"
          "/bin/sh"
          home
        ];
        PrivateDevices = true;
        BindPaths = [ snapshots ];
        PrivateNetwork = true;
        NoNewPrivileges = true;
      };
    };
in
{
  config = lib.mkIf (cfg.instances != { }) {
    systemd.tmpfiles.rules = [ "d ${snapshots} 0700 root root -" ];
    systemd.services = lib.concatMapAttrs (name: _: {
      "worker-snapshot-${name}@" = snapshot name;
      "worker-snapshot-tar-${name}@" = tar name;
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
