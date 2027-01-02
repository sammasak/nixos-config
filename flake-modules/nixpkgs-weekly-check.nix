{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  acer = hosts.acer-swift.config;
  msi = hosts.msi-ms7758.config;
  pullUnit = acer.systemd.services."nixpkgs-weekly-pull@";
  rendered = cfg: name: lib.splitString "\n" cfg.systemd.units.${name}.text;
  has = lines: wanted: lib.all (l: lib.elem l lines) wanted;
  from = h: acer.sam.fleet.listeners."store-cache-${h}".from;
  expect = name: ok: lib.assertMsg ok "nixpkgs-weekly: ${name}";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixpkgs-weekly =
          assert expect "a deploy never stops or starts a running weekly build or pull (#2424)" (
            !msi.systemd.services."nixpkgs-weekly@".restartIfChanged && !pullUnit.restartIfChanged
          );
          assert expect "acer pulls only while msi's window is open (Requisite nix-builder-window.service)" (
            pullUnit.requisite == [ "nix-builder-window.service" ]
            && lib.hasInfix " pull --from ${acer.sam.fleet.listeners.store-cache-msi-ms7758.url} %i " pullUnit.serviceConfig.ExecStart
          );
          assert expect "acer trusts msi's store-cache key" (
            lib.elem acer.sam.fleet.hosts.msi-ms7758.storeCacheKey acer.nix.settings.trusted-public-keys
          );
          assert expect "msi's cache admits acer only, asus's none" (
            from "msi-ms7758" == [ "acer-swift" ] && from "asus-b460m" == [ ]
          );
          assert expect "msi's build unit renders capped, in heavy.slice, refusing outside its power window" (
            has (rendered msi "nixpkgs-weekly@.service") [
              "MemoryMax=7G"
              "MemorySwapMax=0"
              "Slice=heavy.slice"
              "OOMScoreAdjust=600"
              "TimeoutStartSec=8h"
            ]
            && lib.any (
              l:
              lib.hasPrefix "ExecCondition=/nix/store/" l
              && lib.hasSuffix " window 'Mon-Fri 08:30' 'Sat,Sun 11:00' '*-*-* 21:00'" l
            ) (rendered msi "nixpkgs-weekly@.service")
            &&
              lib.hasInfix " build %i --state /var/lib/nixpkgs-weekly "
                msi.systemd.services."nixpkgs-weekly@".serviceConfig.ExecStart
          );
          assert expect
            "the build and pull evaluate with import-from-derivation allowed (stylix's base16, as deploy-rs and the gate): no option in the script, the units or msi's and acer's nix.conf turns it off"
            (
              !lib.hasInfix "import-from-derivation" (builtins.readFile ../pkgs/nixpkgs-weekly/nixpkgs_weekly.py)
              && !lib.any (lib.hasInfix "import-from-derivation") (
                rendered msi "nixpkgs-weekly@.service" ++ rendered acer "nixpkgs-weekly-pull@.service"
              )
              && (msi.nix.settings.allow-import-from-derivation or true) != false
              && (acer.nix.settings.allow-import-from-derivation or true) != false
            );
          assert expect "acer's pull unit renders capped in heavy.slice, with no window condition of its own"
            (
              has (rendered acer "nixpkgs-weekly-pull@.service") [
                "MemoryMax=7G"
                "MemorySwapMax=0"
                "Slice=heavy.slice"
                "OOMScoreAdjust=600"
                "TimeoutStartSec=2h"
              ]
              && !(pullUnit.serviceConfig ? ExecCondition)
            );
          assert expect "msi builds with no pull unit, acer pulls with no build unit" (
            hosts.msi-ms7758.config.systemd.services ? "nixpkgs-weekly@"
            && !(hosts.msi-ms7758.config.systemd.services ? "nixpkgs-weekly-pull@")
            && !(acer.systemd.services ? "nixpkgs-weekly@")
          );
          pkgs.runCommand "nixpkgs-weekly" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-nixpkgs-weekly.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/nixpkgs-weekly/package.nix { })
            } ${../scripts/fixtures/nixpkgs-weekly-toplevel/eval.json}
            touch $out
          '';
      };
    };
}
