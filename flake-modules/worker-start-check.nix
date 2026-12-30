{
  config,
  lib,
  inputs,
  ...
}:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  slots = lib.attrNames acer.services.devEnvironments.instances;
  starters =
    slot:
    lib.filter (
      p: (p.pname or "") == "worker-start"
    ) acer.containers.${slot}.config.environment.systemPackages;
  expect = name: ok: lib.assertMsg ok "worker-start: ${name}";
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      prompts = "${inputs.skills}/skills/factory-loop/prompts";
      starter = pkgs.callPackage ../pkgs/worker-start/package.nix { inherit prompts; };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-start =
          assert expect "acer declares the slots dev1, dev2, dev3, pi1 and pi2 (${toString slots})" (
            lib.all (s: lib.elem s slots) [
              "dev1"
              "dev2"
              "dev3"
              "pi1"
              "pi2"
            ]
          );
          assert expect "every acer slot guest puts this worker-start on PATH, once" (
            lib.all (s: map (p: p.outPath) (starters s) == [ starter.outPath ]) slots
          );
          pkgs.runCommand "worker-start"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
                pkgs.fish
              ];
            }
            ''
              python3 ${../scripts/test-worker-start.py} ${lib.getExe starter} ${../docs/nspawn-workers.md} ${pkgs.writeText "dev1-gitconfig" acer.containers.dev1.config.environment.etc.gitconfig.text} ${prompts}
              echo "worker-start: scripts/test-worker-start.py passed on ${lib.getExe starter}" > $out
            '';
      };
    };
}
