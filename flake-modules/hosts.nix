# The hosts table: one entry per nixosConfigurations output and deploy-rs node (hosts-option.nix).
{
  configurations.nixos = {
    # deploy-rs is only ever invoked from lenovo itself, so lenovo's own deploy is a loopback self-push, used to
    # prove the sudo/magic-rollback path before it is ever trusted against acer-swift, which has no BMC.
    lenovo = { hostDir = "lenovo-21CB001PMX"; roles = [ "base" "laptop" "homelab-server" ]; deploy = { hostname = "localhost"; remoteBuild = false; }; };

    # remoteBuild: lenovo, memory-constrained, has crashed building these closures; acer's
    # build I/O mid-deploy is the lesser risk to its services.
    acer-swift = { roles = [ "base" "laptop" "homelab-agent" "runtime-host" ]; deploy.remoteBuild = true; };

    # remoteBuild for the same reason; only reachable in its Mon-Fri ~08:30-21:00 power window.
    msi-ms7758 = { roles = [ "base" "homelab-agent" "runtime-host" ]; deploy.remoteBuild = true; };

    # remoteBuild as msi; a Windows dual-boot worker.
    asus-b460m = { roles = [ "base" "homelab-agent" "runtime-host" ]; deploy = { remoteBuild = true; activationTimeout = 600; }; };

    # remoteBuild, unlike acer: lenovo has no aarch64 builder, so the Pi builds its
    # own closure (untrusted lukas is enough: .drv and sources are CA paths).
    black-pi = { roles = [ "base" "homelab-agent" ]; deploy.remoteBuild = true; };
  };
}
