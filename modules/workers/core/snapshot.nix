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
  snapshot =
    name:
    let
      part = "${snapshots}/${name}.tar.zst.part";
      home = "${cfg.stateDir}/${name}/home";
    in
    {
      description = "Snapshot of task %i in worker slot ${name}, frozen while tar reads it";
      unitConfig.AssertPathExists = "${home}/work/%i/task.json";
      serviceConfig = {
        Type = "oneshot";
        ExecStartPre = "+${systemctl} freeze container@${name}.service";
        ExecStart = [
          (lib.concatStringsSep " " [
            "${pkgs.gnutar}/bin/tar"
            "--zstd"
            "--ignore-failed-read"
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
            ".claude/projects/${cwdSlug}"
            ".pi/agent/sessions/-${cwdSlug}--"
          ])
          "${pkgs.coreutils}/bin/mv -f ${part} ${snapshots}/${name}.tar.zst"
        ];
        ExecStopPost = "+${systemctl} thaw container@${name}.service";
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
    systemd.services = lib.mapAttrs' (
      name: _: lib.nameValuePair "worker-snapshot-${name}@" (snapshot name)
    ) cfg.instances;
  };
}
