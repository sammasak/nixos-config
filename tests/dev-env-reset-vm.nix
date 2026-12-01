# dev-env-reset@<name> in QEMU: refuses on a dirty clone or a running agent, else a fresh home (the old in .trash, nix
# and eval caches kept) and the container running again; the container reloads after its user manager is killed.
# The runtime-host role's closure plus a guest: `nix build .#checks.x86_64-linux.dev-env-reset-vm` on msi only.
{
  pkgs,
  roleModules,
  fleetModules,
  roles,
}:
pkgs.testers.runNixOSTest {
  name = "dev-env-reset";
  # The fleet's modules set nixpkgs.overlays, which read-only pkgs refuses.
  node.pkgsReadOnly = false;

  nodes.machine =
    { lib, ... }:
    {
      imports = roleModules ++ fleetModules;
      # a name outside sam.fleet, so no fleet host's facts (listeners, power window) apply to the VM
      sam.profile = {
        username = "lukas";
        hostname = "vm-runtime-host";
        inherit roles;
        nativeOtel = false;
      };
      sam.hostSecrets.enable = lib.mkForce false;
      # a store cache serves the fleet (store-cache.nix asserts its sam.fleet listener): none in a VM off the fleet
      sam.storeCache.enable = lib.mkForce false;
      # no 21:00 poweroff and no Wake-on-LAN unit in the VM
      sam.powerSchedule.poweroff.enable = false;
      systemd.services.systemd-time-wait-sync.wantedBy = lib.mkForce [ ];
      services.devEnvironments.instances.t = {
        agent = "none";
        ownNixCache = true;
      };
      services.devEnvironments.pool.memory = "3G";
      virtualisation.memorySize = 4096;
      # a VM has no client key for the guest to bind (the hosts have lukas's own)
      systemd.services.stub-client-key = {
        before = [ "container@t.service" ];
        requiredBy = [ "container@t.service" ];
        serviceConfig.Type = "oneshot";
        script = ''
          install -d -m 0700 -o lukas -g users /home/lukas/.ssh
          [ -e /home/lukas/.ssh/id_ed25519 ] || ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" -f /home/lukas/.ssh/id_ed25519
          chown lukas:users /home/lukas/.ssh/id_ed25519 /home/lukas/.ssh/id_ed25519.pub
        '';
      };
    };

  testScript = ''
    home = "/var/lib/workers/t/home"
    guest = "nixos-container run t -- runuser -u lukas -- "

    machine.wait_for_unit("multi-user.target")
    machine.wait_for_unit("container@t.service")

    def user_manager(prop):
        return f"systemctl -M t show -P {prop} user@1000.service"
    left_failed_without_restart = f"test \"$({user_manager('SubState')})\" = failed"
    running_after_one_restart = f"test \"$({user_manager('SubState')}) $({user_manager('NRestarts')})\" = 'running 1'"
    surface_whose_ssh_login_would_restart_it = "worker-herdr-t.service"

    machine.wait_until_succeeds(f"test \"$({user_manager('ActiveState')})\" = active")
    machine.succeed(f"systemctl stop {surface_whose_ssh_login_would_restart_it}")
    machine.succeed("systemctl -M t kill --kill-whom=main --signal=KILL user@1000.service")
    machine.wait_until_succeeds(f"{left_failed_without_restart} || {running_after_one_restart}")
    rc, out = machine.execute("systemctl reload container@t.service 2>&1")
    jl = machine.succeed("journalctl -u container@t.service -o cat --no-pager | tail -n 40")
    assert rc == 0, f"the container reload failed after its user manager was killed: {out}\n{jl}"
    assert machine.succeed(user_manager("ActiveState")).strip() == "active", "the killed user manager did not restart"

    machine.succeed(f"touch {home}/marker")

    machine.succeed(guest + "bash -c '${pkgs.git}/bin/git init -q ~/r && touch ~/r/x'")
    rc, out = machine.execute("systemctl start dev-env-reset@t.service")
    jl = machine.succeed("journalctl -u dev-env-reset@t.service -o cat --no-pager")
    print(jl)
    assert rc != 0 and "uncommitted changes" in jl, "a dirty clone did not stop the reset"
    machine.succeed(f"test -e {home}/marker")
    machine.succeed(guest + "rm -rf /home/lukas/r")

    machine.succeed(guest + "bash -c 'cd ~ && ${pkgs.git}/bin/git init -q -b main d && cd d && ${pkgs.git}/bin/git -c user.name=t -c user.email=t@t commit -q --allow-empty -m a && ${pkgs.git}/bin/git checkout -q --detach && ${pkgs.git}/bin/git -c user.name=t -c user.email=t@t commit -q --allow-empty -m b && ${pkgs.git}/bin/git branch -q -D main'")
    rc, out = machine.execute("systemctl start dev-env-reset@t.service")
    jl = machine.succeed("journalctl -u dev-env-reset@t.service -o cat --no-pager")
    assert rc != 0 and "commits on no remote" in jl, "a commit on a detached HEAD did not stop the reset"
    machine.succeed(guest + "rm -rf /home/lukas/d")

    # as an agent runs: started by the guest's systemd, so in the container unit's cgroup (nixos-container run is not).
    # The unit is active before the process is named claude, as a real agent is mid-start: the 2 s keeps that window
    # open on any machine, so only waiting for the claude process itself (not the unit) makes the refusal certain.
    machine.succeed("systemd-run -M t --uid=lukas --unit=fake-agent -- ${pkgs.bash}/bin/bash -c '${pkgs.coreutils}/bin/sleep 2; exec -a claude ${pkgs.bash}/bin/bash -c \"${pkgs.coreutils}/bin/sleep 600; true\"'")
    machine.wait_until_succeeds("systemctl -M t is-active fake-agent.service")
    machine.wait_until_succeeds("${pkgs.procps}/bin/pgrep -f '^claude -c '")
    rc, out = machine.execute("systemctl start dev-env-reset@t.service")
    jl = machine.succeed("journalctl -u dev-env-reset@t.service -o cat --no-pager")
    st = [machine.succeed("cat /run/dev-env-reset/t.status").strip(), machine.succeed("systemctl show -p ActiveState --value dev-env-reset@t.service").strip()]
    assert rc == 0 and st == ["75", "inactive"] and "an agent is running" in jl, f"a running agent did not stop the reset, or failed it ({rc}, {st})"
    machine.succeed(f"test -e {home}/marker")
    machine.succeed("systemctl -M t stop fake-agent.service")

    machine.succeed(guest + "touch /home/lukas/.cache/nix/kept /home/lukas/.cache/nix/eval-cache-v6/kept")
    machine.succeed("systemctl start dev-env-reset@t.service")
    assert machine.succeed("cat /run/dev-env-reset/t.status").strip() == "0", "a completed reset did not record exit status 0"
    machine.succeed(f"test ! -e {home}/marker && test -d {home}")
    machine.succeed(guest + "test -O /home/lukas/.cache/nix/kept -a -O /home/lukas/.cache/nix/eval-cache-v6/kept")
    machine.succeed("ls /var/lib/workers/.trash | grep -q '^t-'")
    machine.succeed("test -e $(ls -d /var/lib/workers/.trash/t-* | head -n 1)/home/marker")
    machine.succeed("systemctl is-active container@t.service")
  '';
}
