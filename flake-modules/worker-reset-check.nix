{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  slots = lib.attrNames workers.instances;
  outer = slot: acer.systemd.services."worker-reset@${slot}" or null;
  unit = slot: acer.systemd.services."worker-reset-checker@${slot}" or null;
  sc = slot: (unit slot).serviceConfig;
  oc = slot: (outer slot).serviceConfig;
  expect = name: ok: lib.assertMsg ok "worker-reset: ${name}";
  every = f: slots != [ ] && lib.all f slots;
  systemctl = "${acer.systemd.package}/bin/systemctl";
  container = s: "container@${s}.service";
  home = s: "${workers.stateDir}/${s}/home";
  snapshot = s: "${workers.stateDir}/snapshots/${s}.tar.zst";
  lock = s: "${workers.stateDir}/snapshots/${s}.lock";
  tombstone = s: "${workers.stateDir}/snapshots/${s}.discarded";
  locked =
    s: prefix: line:
    builtins.match "${lib.escapeRegex prefix}/nix/store/[^ ]+/bin/flock ${lib.escapeRegex (lock s)} (.*)" line;
  keeper = s: acer.systemd.services."worker-reset-keep@${s}" or null;
  kc = s: (keeper s).serviceConfig;
  snapshots = "${workers.stateDir}/snapshots";
  snapshotSc = s: acer.systemd.services."worker-snapshot-${s}@".serviceConfig;
  tarSc = s: acer.systemd.services."worker-snapshot-tar-${s}@".serviceConfig;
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
    "PrivateDevices"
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
      gated =
        s:
        let
          m = locked s "" (lib.elemAt (lib.toList (tarSc s).ExecStart) 1);
          gate = "${lib.getExe resetter} --frozen ${events s} ${home s}/work/%i ${workers.stateDir}/snapshots/${s}.%i.tar.zst.part ${snapshot s} ";
        in
        if m != null && lib.hasPrefix gate (lib.head m) then lib.removePrefix gate (lib.head m) else "";
      snapshotTar = gated (lib.head slots);
      excludes = lib.sort lib.lessThan (
        lib.filter (lib.hasPrefix "--exclude=") (lib.splitString " " snapshotTar)
      );
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-reset =
          assert expect
            "every slot on acer (${toString slots}) has a worker-reset@<slot> unit and its worker-reset-checker@<slot>"
            (every (s: outer s != null && unit s != null));
          assert expect
            "a refusal (worker-reset's exit 3, which scripts/test-worker-reset.py pins) ends the checker clean, so worker-reset@ succeeds too and the host does not go degraded (#1875); a crash or any other exit still fails both"
            (every (s: (sc s).SuccessExitStatus or null == "3"));
          assert expect
            "both oneshots with no script, the checker running worker-reset on the slot's work, snapshot, cgroup.events and lock"
            (
              every (
                s:
                (sc s).Type == "oneshot"
                && (oc s).Type == "oneshot"
                && (unit s).script or "" == ""
                && (outer s).script or "" == ""
                && events s != null
                &&
                  (sc s).ExecStart
                  == "${lib.getExe resetter} ${workers.paths.home}/work ${snapshot s} ${events s} ${lock s}"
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
            "the unsandboxed worker-reset@<slot> freezes the slot (systemctl in the checker's empty root would ignore it, as #1773 found for the snapshot), starts the checker, and in ExecStopPost stops the checker and then thaws under the slot's lock; both may fail on a stopped guest, and the checker reads the freeze itself (worker-snapshot-vm proves the freeze and the locked thaw)"
            (
              every (
                s:
                lib.toList (oc s).ExecStartPre == [ "-${systemctl} freeze ${container s}" ]
                && (oc s).ExecStart == "${systemctl} start worker-reset-checker@${s}.service"
                && lib.length (lib.toList (oc s).ExecStopPost) == 2
                &&
                  lib.head (lib.toList (oc s).ExecStopPost) == "-${systemctl} stop worker-reset-checker@${s}.service"
                &&
                  locked s "-" (lib.last (lib.toList (oc s).ExecStopPost)) == [ "${systemctl} thaw ${container s}" ]
                && lib.all (k: !((oc s) ? ${k})) (
                  lib.subtractLists [ "Type" "ExecStart" "TimeoutStartSec" ] (lib.attrNames (sc s))
                )
                && !((sc s) ? ExecStartPre)
                && !((sc s) ? ExecStopPost)
              )
            );
          assert expect
            "the reset and the slot's snapshot exclude each other on the slot's lock: the checker holds it, and each thaw and the snapshot's tar wait for it; under the lock the tar unit runs tar only through the checker's --frozen gate on the reset's cgroup.events, the task dir, its .part and the slot's snapshot, so a thaw that won the lock first, a repo/.git/HEAD gone (the reset unlinks it first) or a snapshot of a discarded task fails the snapshot instead of archiving a running guest, a remnant or over the only copy, and the .part replaces the snapshot inside the lock; a container start waits for the reset"
            (
              every (
                s:
                gated s != ""
                &&
                  locked s "" (lib.last (lib.toList (snapshotSc s).ExecStopPost)) == [
                    "${systemctl} thaw ${container s}"
                  ]
                && lib.elem "f ${lock s} 0644 root root -" acer.systemd.tmpfiles.rules
                && lib.elem (container s) (outer s).before
              )
            );
          assert expect
            "sandboxed: an empty root with the store, the slot's home at the guest's own home path (so the guest's absolute symlinks resolve as in the guest), its snapshot and lock and the slice's cgroups; the home's parent is root's, so the guest cannot swap the bind source, and the checker refuses a symlinked ~/work; the one other writable path is snapshots/<slot>.discarded, a file tmpfiles makes append-only for the checker's uid in the root-only snapshots dir the guest never sees, bound without a leading -, so a missing one fails the start instead of the checker recording a discard on its empty root"
            (
              every (
                s:
                let
                  base = acer.containers.${s}.privateUsers;
                in
                (sc s).TemporaryFileSystem == "/"
                &&
                  (sc s).BindPaths == [
                    "-${home s}:${workers.paths.home}"
                    (tombstone s)
                  ]
                && lib.elem "d ${workers.stateDir}/snapshots 0700 root root -" acer.systemd.tmpfiles.rules
                && lib.elem "f ${tombstone s} 0600 ${toString (base + workers.uid)} ${toString (base + acer.users.groups.users.gid)} -" acer.systemd.tmpfiles.rules
                && lib.elem "h ${tombstone s} - - - - +a" acer.systemd.tmpfiles.rules
                && lib.elem "d ${workers.stateDir}/${s} 0700 root root -" acer.systemd.tmpfiles.rules
                &&
                  (sc s).BindReadOnlyPaths == [
                    "/nix/store"
                    "-${snapshot s}"
                    "-${lock s}"
                    "-${workers.paths.cgroup}"
                  ]
                && (sc s).PrivateNetwork
                && (sc s).NoNewPrivileges
                && (sc s).CapabilityBoundingSet == ""
              )
            );
          assert expect
            "hardened like the egress proxy, since it reads a repo the guest wrote: no devices, new namespaces, host IPC, sockets beyond AF_UNIX or kernel knobs"
            (
              every (
                s:
                lib.all (o: (sc s).${o} or false == true) hardened
                && (sc s).SystemCallFilter == [ "@system-service" ]
                && (sc s).RestrictAddressFamilies == [ "AF_UNIX" ]
                && (sc s).ProcSubset == "pid"
                && (sc s).ProtectProc == "invisible"
              )
            );
          assert expect
            "worker-reset-keep@<slot>, the picker's step after the reset, runs worker-reset --keep on the slot's snapshot, ${snapshots}/kept and the slot's lock with no script, so the rename and its checks (the archive's sha256 listed in <slot>.discarded, under the lock) are the ones scripts/test-worker-reset.py pins; a refusal exits 1 and fails the unit (no SuccessExitStatus), so the picker's chain stops there"
            (
              every (
                s:
                keeper s != null
                && (kc s).Type == "oneshot"
                && (keeper s).script or "" == ""
                && (kc s).ExecStart == "${lib.getExe resetter} --keep ${snapshot s} ${snapshots}/kept ${lock s}"
                && !((kc s) ? SuccessExitStatus)
              )
            );
          assert expect
            "the keep runs as root, the snapshots dir's owner, with no capability but CAP_DAC_READ_SEARCH (to read the checker's 0600 <slot>.discarded), in an empty root holding the store and the snapshots dir as one bind, so the rename into kept/ stays on one mount, with <slot>.discarded and the lock read-only; tmpfiles makes kept/ root-only, and nothing deletes in it"
            (
              every (
                s:
                !((kc s) ? User)
                && (kc s).TemporaryFileSystem == "/"
                && (kc s).BindPaths == [ snapshots ]
                &&
                  (kc s).BindReadOnlyPaths == [
                    "/nix/store"
                    (tombstone s)
                    (lock s)
                  ]
                && (kc s).CapabilityBoundingSet == "CAP_DAC_READ_SEARCH"
                && (kc s).PrivateNetwork
                && (kc s).NoNewPrivileges
                && lib.all (o: (kc s).${o} or false == true) hardened
                && (kc s).SystemCallFilter == [ "@system-service" ]
                && (kc s).RestrictAddressFamilies == "none"
                && (kc s).ProcSubset == "pid"
                && (kc s).ProtectProc == "invisible"
                && lib.elem "d ${snapshots}/kept 0700 root root -" acer.systemd.tmpfiles.rules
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
                pkgs.util-linux
                pkgs.strace
              ];
            }
            ''
              python3 ${../scripts/test-worker-reset.py} ${lib.getExe resetter} ${lib.escapeShellArg snapshotTar}
              touch $out
            '';
      };
    };
}
