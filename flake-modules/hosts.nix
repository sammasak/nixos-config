# The hosts table: one entry per nixosConfigurations output and deploy-rs node (hosts-option.nix).
{
  configurations.nixos = {
    # deploy-rs is only ever invoked from lenovo itself, so lenovo's own deploy is a loopback self-push, used to
    # prove the sudo/magic-rollback path before it is ever trusted against acer-swift, which has no BMC.
    lenovo = { hostDir = "lenovo-21CB001PMX"; roles = [ "base" "laptop" "homelab-server" "runtime-host" ]; deploy = { hostname = "localhost"; remoteBuild = false; }; };

    # remoteBuild: lenovo, memory-constrained, has crashed building these closures; acer's
    # build I/O mid-deploy is the lesser risk to its services.
    acer-swift = { roles = [ "base" "laptop" "homelab-agent" "runtime-host" ]; deploy = { remoteBuild = true; activationTimeout = 1200; }; };

    # remoteBuild for the same reason; only reachable in its power window (Mon-Fri ~08:30-21:00, Sat-Sun 11:00-21:00).
    msi-ms7758 = { roles = [ "base" "homelab-agent" "runtime-host" ]; deploy.remoteBuild = true; };

    # remoteBuild as msi; a Windows dual-boot worker.
    asus-b460m = { roles = [ "base" "homelab-agent" "runtime-host" ]; deploy = { remoteBuild = true; activationTimeout = 600; }; };

    # No remoteBuild: lenovo's nix-daemon sends the aarch64 build to sam.fleet.builder (msi, binfmt),
    # inside msi's window only (modules/core/remote-builds.nix); its deploy unit skips it while msi is down (needs).
    black-pi = { roles = [ "base" "homelab-agent" ]; deploy.remoteBuild = false; };
  };
}
