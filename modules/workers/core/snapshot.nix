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
      flock = "${lib.getExe' pkgs.util-linux "flock"} ${snapshots}/${name}.lock";
      home = "${cfg.stateDir}/${name}/home";
      sessions = "/tmp/sessions";
    in
    {
      description = "Snapshot of task %i in worker slot ${name}, frozen while tar reads it";
      unitConfig.AssertPathExists = "${home}/work/%i/task.json";
      serviceConfig = {
        Type = "oneshot";
        ExecStartPre = "+${systemctl} freeze container@${name}.service";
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
            flock
            "${pkgs.gnutar}/bin/tar"
            "--zstd"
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
            home
            "work/%i"
            "--null"
            "-T"
            sessions
          ])
          "${pkgs.coreutils}/bin/mv -f ${part} ${snapshots}/${name}.tar.zst"
        ];
        ExecStopPost = [
          "+${flock} ${systemctl} thaw container@${name}.service"
          "${pkgs.coreutils}/bin/rm -f ${part}"
        ];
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
    systemd.tmpfiles.rules = [
      "d ${snapshots} 0700 root root -"
    ]
    ++ lib.mapAttrsToList (name: _: "f ${snapshots}/${name}.lock 0644 root root -") cfg.instances;
    systemd.services = lib.mapAttrs' (
      name: _: lib.nameValuePair "worker-snapshot-${name}@" (snapshot name)
    ) cfg.instances;
  };
}
