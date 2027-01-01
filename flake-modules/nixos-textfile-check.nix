# scripts/test-nixos-textfile.py: the generation writer held to the shell version's captured output
# (scripts/fixtures/nixos-textfile-parity.json), and its explicit failures where the shell went quiet.
{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixos-textfile =
          pkgs.runCommand "nixos-textfile-test"
            {
              nativeBuildInputs = [ (pkgs.callPackage ../pkgs/prom-textfile/package.nix { }) ];
            }
            ''
              python3 -I ${../scripts/test-nixos-textfile.py} ${
                lib.getExe (pkgs.callPackage ../pkgs/nixos-textfile/package.nix { })
              } ${../scripts/fixtures/nixos-textfile-parity.json}
              touch $out
            '';
      };
    };
}
