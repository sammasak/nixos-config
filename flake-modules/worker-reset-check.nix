{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  slots = lib.attrNames workers.instances;
  unit = slot: acer.systemd.services."worker-reset@${slot}" or null;
  sc = slot: (unit slot).serviceConfig;
  expect = name: ok: lib.assertMsg ok "worker-reset: ${name}";
  every = f: slots != [ ] && lib.all f slots;
  systemctl = "${acer.systemd.package}/bin/systemctl";
  container = s: "container@${s}.service";
  work = s: "${workers.stateDir}/${s}/home/work";
  snapshot = s: "${workers.stateDir}/snapshots/${s}.tar.zst";
  snapshotTar = lib.elemAt (lib.toList
    acer.systemd.services."worker-snapshot-${lib.head slots}@".serviceConfig.ExecStart
  ) 1;
  excludes = lib.sort lib.lessThan (
    lib.filter (lib.hasPrefix "--exclude=") (lib.splitString " " snapshotTar)
  );
  buildDirs = lib.filter (x: builtins.match "[^ ,()]+" x != null) (
    lib.splitString "\"" (
      lib.findFirst (lib.hasPrefix "BUILD_DIRS = ") "" (
        lib.splitString "\n" (builtins.readFile ../pkgs/worker-reset/worker_reset.py)
      )
    )
  );
  hardened = [
    "ProtectKernelTunables"
    "ProtectKernelModules"
    "ProtectKernelLogs"
    "ProtectControlGroups"
    "ProtectClock"
    "ProtectHostname"
    "RestrictNamespaces"
    "RestrictRealtime"
    "RestrictSUIDSGID"
    "LockPersonality"
    "PrivateIPC"
  ];
  slice = s: acer.systemd.services."container@${s}".serviceConfig.Slice;
  events =
    s:
    {
      "environments.slice" = "/sys/fs/cgroup/environments.slice/${container s}/cgroup.events";
      "environments-agents.slice" =
        "/sys/fs/cgroup/environments.slice/environments-agents.slice/${container s}/cgroup.events";
    }
    .${slice s} or null;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      resetter = pkgs.callPackage ../pkgs/worker-reset/package.nix { };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-reset =
          assert expect "every slot on acer (${toString slots}) has a worker-reset@<slot> unit" (
            every (s: unit s != null)
          );
          assert expect
            "a oneshot with no script, running the checker on the slot's work, snapshot and cgroup.events"
            (
              every (
                s:
                (sc s).Type == "oneshot"
                && (unit s).script or "" == ""
                && events s != null
                && (sc s).ExecStart == "${lib.getExe resetter} ${work s} ${snapshot s} ${events s}"
              )
            );
          assert expect
            "the agent slots' containers run in environments-agents.slice, nested under environments.slice, so their cgroup.events is two levels down"
            (lib.any (s: slice s == "environments-agents.slice") slots);
          assert expect
            "runs as the slot's mapped guest user, never root: git reads a repo the guest wrote, whose config can run commands"
            (
              every (
                s:
                let
                  base = acer.containers.${s}.privateUsers;
                in
                (sc s).User == toString (base + workers.uid)
                && (sc s).Group == toString (base + acer.users.groups.users.gid)
                && base > 65535
              )
            );
          assert expect
            "the freeze and thaw run privileged and may fail on a stopped guest; the checker reads the freeze itself"
            (
              every (
                s:
                lib.toList (sc s).ExecStartPre == [ "+-${systemctl} freeze ${container s}" ]
                && lib.toList (sc s).ExecStopPost == [ "+-${systemctl} thaw ${container s}" ]
              )
            );
          assert expect
            "sandboxed: an empty root with the store, the slot's work dir, its snapshot and the slice's cgroups"
            (
              every (
                s:
                (sc s).TemporaryFileSystem == "/"
                && (sc s).BindPaths == [ "-${work s}" ]
                &&
                  (sc s).BindReadOnlyPaths == [
                    "/nix/store"
                    "-${snapshot s}"
                    "-${workers.paths.cgroup}"
                  ]
                && (sc s).PrivateNetwork
                && (sc s).NoNewPrivileges
                && (sc s).CapabilityBoundingSet == ""
              )
            );
          assert expect
            "hardened like the egress proxy, since the guest's repo config runs commands in it: no new namespaces, host IPC, sockets beyond AF_UNIX or kernel knobs"
            (
              every (
                s:
                lib.all (o: (sc s).${o} or false == true) hardened
                && (sc s).SystemCallFilter == [ "@system-service" ]
                && (sc s).RestrictAddressFamilies == [ "AF_UNIX" ]
                && (sc s).ProcSubset == "pid"
                && (sc s).ProtectProc == "invisible"
                && (sc s).MemoryMax == "1G"
                && (sc s).TimeoutStartSec == "10min"
              )
            );
          assert expect
            "the guest's cgroup.events lies under the bound environments cgroup, so a missing file means a stopped guest, never an unbound path"
            (every (s: lib.hasPrefix "${workers.paths.cgroup}/" (events s)));
          assert expect
            "the snapshot leaves out exactly the build dirs worker-reset lets go (${toString buildDirs})"
            (buildDirs != [ ] && excludes == lib.sort lib.lessThan (map (d: "--exclude=${d}") buildDirs));
          pkgs.runCommand "worker-reset"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
                pkgs.gnutar
                pkgs.zstd
              ];
            }
            ''
              python3 ${../scripts/test-worker-reset.py} ${lib.getExe resetter} ${lib.escapeShellArg snapshotTar} | tee $out
            '';
      };
    };
}
