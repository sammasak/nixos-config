# The heavy-work and light-work lock lanes of this physical host. modules/workers/default.nix has core.nix bind the directory read-only
# into every guest, so `flock -o /run/work-locks/<lane>.lock` on the host and in its guests takes one inode. The files
# exist beforehand because a guest cannot create one on its read-only bind; root-owned in a 0755 directory, no session
# can replace a lock's inode with its own.
{ config, lib, ... }:
let
  inherit (config.sam.workLocks) heavyLanes;
  file = {
    mode = "0644";
    user = "root";
    group = "root";
  };
  laneMemory = 5 * 1073741824;
  daemonMax = toString (config.systemd.services.nix-daemon.serviceConfig.MemoryMax or "");
  daemonBytes =
    let
      m = builtins.match "([0-9]+)([MG])" daemonMax;
    in
    if m == null then
      0
    else
      lib.toInt (builtins.elemAt m 0) * (if builtins.elemAt m 1 == "G" then 1073741824 else 1048576);
  lane = i: "/run/work-locks/heavy-work-${toString i}.lock";
in
{
  options.sam.workLocks.heavyLanes = lib.mkOption {
    type = lib.types.ints.between 1 4;
    default = 1;
    description = "How many heavy jobs (builds, evaluations, flake checks) this host and its guests run at once: heavy-work.lock and heavy-work-2.lock up to heavy-work-N.lock under /run/work-locks, each one lane, and the guests' nix wrapper (heavy-lane, modules/workers/heavy-lock-wrappers.nix) takes whichever is free first, so callers do not choose a file. Sized from the host's RAM: each lane is budgeted 5G (one heavy job took 3.6G on msi, 27 Dec, #2226), and more than one lane needs nix-daemon's MemoryMax to hold them all.";
  };

  config = {
    assertions = [
      {
        assertion =
          heavyLanes == 1 && config.networking.hostName != config.sam.fleet.builderHelper
          || daemonBytes >= heavyLanes * laneMemory;
        message = "sam.workLocks.heavyLanes = ${toString heavyLanes}: each lane is budgeted 5G, so nix-daemon's MemoryMax (${daemonMax}) must be at least ${toString (heavyLanes * 5)}G; on sam.fleet.builderHelper, whose builds for the builder take a lane (modules/core/remote-builds.nix), with one lane too.";
      }
    ];

    systemd.tmpfiles.settings.work-locks = {
      "/run/work-locks".d = {
        mode = "0755";
        user = "root";
        group = "root";
      };
      "/run/work-locks/heavy-work.lock".f = file;
      "/run/work-locks/light-work.lock".f = file;
      "/run/work-locks/prove-pr.lock".f = file;
      # no gate holds it since #1514 step 19, slice 4; kept until its readers drop it
      "/run/work-locks/scheduled-gate.lock".f = file;
    }
    // lib.genAttrs' (lib.range 2 4) (
      i: lib.nameValuePair (lane i) (if i <= heavyLanes then { f = file; } else { r = { }; })
    );
  };
}
