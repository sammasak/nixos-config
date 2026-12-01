# modules/core/fleet.nix alone, its data patched: each wrong value must fail evaluation, by its type or its assertion.
{ lib, ... }:
let
  fleetModule = ../modules/core/fleet.nix;
  eval =
    patch:
    (lib.evalModules {
      modules = [
        { options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; }; }
        (
          args:
          let
            m = import fleetModule args;
          in
          m // { config = lib.recursiveUpdate m.config { sam.fleet = patch; }; }
        )
      ];
    }).config;
  failing = patch: map (a: a.message) (lib.filter (a: !a.assertion) (eval patch).assertions);
  rejected = patch: !(builtins.tryEval (builtins.deepSeq (eval patch).sam.fleet true)).success;
  expect = name: ok: lib.assertMsg ok "fleet-check: ${name}";
in
{
  x86Checks.fleet-types =
    { pkgs, ... }:
    pkgs.writeText "fleet-types" (
      assert expect "the fleet as written fails ${toString (failing { })}" (failing { } == [ ]);
      assert expect "the fleet as written does not evaluate" (!rejected { });
      assert expect "a deployer that is no fleet host passes" (rejected {
        deployer = "lenovo";
      });
      assert expect "an edge that is no fleet host passes" (rejected {
        edge = "acer";
      });
      assert expect "octet 256 passes" (rejected {
        gateway = "192.168.10.256";
      });
      assert expect "a lanCidr without a prefix passes" (rejected {
        lanCidr = "192.168.10.0";
      });
      assert expect "a /0 lanCidr passes" (rejected {
        lanCidr = "0.0.0.0/0";
      });
      assert expect "an address outside lanCidr passes" (
        lib.any (lib.hasInfix "outside lanCidr 192.168.10.0/24: 192.168.11.5") (failing {
          hosts.black-pi.extraAddresses = [ "192.168.11.5" ];
        })
      );
      assert expect "a gateway outside lanCidr passes" (
        lib.any (lib.hasInfix "outside lanCidr 192.168.10.0/24: 192.168.11.1;") (failing {
          gateway = "192.168.11.1";
        })
      );
      assert expect "a lanCidr with host bits set passes" (
        lib.any (lib.hasInfix "192.168.10.5/24 has host bits set") (failing {
          lanCidr = "192.168.10.5/24";
        })
      );
      assert expect "an address two hosts share passes" (
        lib.any (lib.hasInfix "192.168.10.110 listed more than once") (failing {
          hosts.black-pi.extraAddresses = [ "192.168.10.110" ];
        })
      );
      assert expect "a host on the gateway's address passes" (
        lib.any (lib.hasInfix "192.168.10.110 listed more than once") (failing {
          gateway = "192.168.10.110";
        })
      );
      "ok"
    );
}
