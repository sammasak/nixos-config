{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  expect = name: ok: lib.assertMsg ok "worker-assign: ${name}";
  assigners = lib.filter (p: (p.pname or "") == "worker-assign") acer.environment.systemPackages;
  rendered = builtins.fromJSON acer.environment.etc."worker-assign.json".text;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      assigner = pkgs.callPackage ../pkgs/worker-assign/package.nix { };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-assign =
          assert expect
            "acer, a host with slots, puts worker-assign on PATH for `ssh deploy@acer-swift sudo -n worker-assign <slot>`"
            (workers.instances != { } && lib.length assigners == 1);
          assert expect
            "its config maps every slot acer declares to its headless agents, with the slots' state dir and a root lock dir under /run"
            (
              rendered == {
                inherit (workers) stateDir;
                slots = lib.mapAttrs (_: i: i.headlessAgents) workers.instances;
                lockDir = "/run/worker-assign";
              }
            );
          assert expect "acer's pi1 takes only pi tasks and its dev1 only claude ones" (
            lib.getAttrs [ "dev1" "pi1" ] rendered.slots == {
              dev1 = [ "claude" ];
              pi1 = [ "pi" ];
            }
          );
          pkgs.runCommand "worker-assign"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.util-linux
              ];
            }
            ''
              python3 ${../scripts/test-worker-assign.py} ${lib.getExe assigner}
              unshare --map-root-user python3 ${../scripts/test-worker-assign.py} ${lib.getExe assigner} > root.log || rc=$?
              cat root.log
              [ "''${rc:-0}" = 0 ]
              grep -qx "PASS: as root a slot home owned by root is refused.*" root.log
              echo "worker-assign: scripts/test-worker-assign.py passed on ${lib.getExe assigner}" > $out
            '';
      };
    };
}
