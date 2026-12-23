{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    let
      assigner = lib.getExe (pkgs.callPackage ../pkgs/worker-assign/package.nix { });
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-assign-root = pkgs.testers.runNixOSTest {
          name = "worker-assign-root";
          nodes.machine = {
            environment.systemPackages = [ pkgs.python3 ];
          };
          testScript = ''
            start_all()
            out = machine.succeed("python3 ${../scripts/test-worker-assign.py} ${assigner} 2>&1")
            print(out)
            for case in [
                "as root it writes as the slot home's owner, never as root",
                "as root a work/<id> symlink into a root-only dir writes nothing there",
                "as root a slot home owned by root is refused",
            ]:
                assert f"PASS: {case}" in out, case
          '';
        };
      };
    };
}
