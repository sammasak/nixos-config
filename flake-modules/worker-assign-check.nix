{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  expect = name: ok: lib.assertMsg ok "worker-assign: ${name}";
  assigners = lib.filter (p: (p.pname or "") == "worker-assign") acer.environment.systemPackages;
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
            "its config names every slot acer declares, the slots' state dir and a root lock dir under /run"
            (
              builtins.fromJSON acer.environment.etc."worker-assign.json".text == {
                inherit (workers) stateDir;
                slots = lib.attrNames workers.instances;
                lockDir = "/run/worker-assign";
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
