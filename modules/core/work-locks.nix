# The heavy-work and light-work lock lanes of this physical host. modules/workers/core.nix binds the directory read-only
# into every guest, so `flock -o /run/work-locks/<lane>.lock` on the host and in its guests takes one inode. The files
# exist beforehand because a guest cannot create one on its read-only bind; root-owned in a 0755 directory, no session
# can replace a lock's inode with its own.
{ config, lib, ... }:
let
  file = {
    mode = "0644";
    user = "root";
    group = "root";
  };
  lane = config.sam.workLocks.evalLane;
in
{
  options.sam.workLocks.evalLane = {
    enable = lib.mkEnableOption "the counted evaluation lane: drv-parity's evaluations take one of its places instead of the exclusive heavy-work and light-work lanes (pkgs/heavy-lock/eval_lane.py)";
    holders = lib.mkOption {
      type = lib.types.ints.positive;
      default = 2;
      description = "How many evaluations run at once on this physical host, its guests included: one /run/work-locks/eval-lane-<i>.lock per place, an N+1th waits for a free one, and a dead holder's place is freed with its flock. Places beyond it, left in /run by a larger value until a reboot, are not taken.";
    };
    memoryMax = lib.mkOption {
      type = lib.types.strMatching "[1-9][0-9]*[KMG]";
      default = "5G";
      description = "MemoryMax (MemorySwapMax=0) of the transient systemd scope each evaluation in the lane runs in, written after holders to /run/work-locks/eval-lane: an evaluation over it is killed alone. One host's toplevel evaluation peaks at about 4.3 GB.";
    };
    totalMemoryMax = lib.mkOption {
      type = lib.types.strMatching "[1-9][0-9]*[KMG]";
      default = lane.memoryMax;
      defaultText = lib.literalExpression "config.sam.workLocks.evalLane.memoryMax";
      description = "MemoryMax (MemorySwapMax=0) of eval-lane.slice in every user manager of this host, which holds the scopes of the lane's evaluations run on the host itself: together they never use more than this, as much as the one evaluation the heavy lane admitted. A guest's evaluations are bounded by its pool slice instead, and every evaluation runs at oom_score_adj 1000, so an OOM kill takes one before a build, a guest or the runner.";
    };
  };

  config.systemd.user.slices = lib.mkIf lane.enable {
    eval-lane.sliceConfig = {
      MemoryMax = lane.totalMemoryMax;
      MemorySwapMax = "0";
    };
  };

  config.systemd.tmpfiles.settings.work-locks = {
    "/run/work-locks".d = {
      mode = "0755";
      user = "root";
      group = "root";
    };
    "/run/work-locks/heavy-work.lock".f = file;
    "/run/work-locks/light-work.lock".f = file;
    # held by the scheduled gate beside heavy-work.lock (pkgs/heavy-lock): the pool runner tells it from other holders
    "/run/work-locks/scheduled-gate.lock".f = file;
  }
  // lib.optionalAttrs lane.enable (
    lib.listToAttrs (
      lib.genList (
        i: lib.nameValuePair "/run/work-locks/eval-lane-${toString i}.lock" { f = file; }
      ) lane.holders
    )
    // {
      "/run/work-locks/eval-lane".F = file // {
        argument = "${toString lane.holders} ${lane.memoryMax}";
      };
    }
  );
}
