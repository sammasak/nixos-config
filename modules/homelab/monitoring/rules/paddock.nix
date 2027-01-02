{ lib, fleet }:
let
  homelab = import ./homelab.nix {
    inherit lib;
    inherit (fleet) hosts;
  };
  node = fleet.listeners.paddock-asus.host;
  power = fleet.hosts.${node}.power;
  arms = import ../../paddock-arms.nix;
  stable = arms.stem arms.stable;
  rendered =
    lib.replaceStrings [ "@STABLE_ARM@" "@OUTSIDE_WINDOW@" ] [ stable (homelab.outsideOf node power) ]
      (builtins.readFile ./paddock.yaml);
in
assert lib.assertMsg (
  power != null
) "rules/paddock.nix: PaddockDecodeSlow is gated by ${node}'s power window; it has none";
assert lib.assertMsg (!lib.hasInfix "@" rendered)
  "rules/paddock.nix: the rendered rules still hold a placeholder (@...@); the stable arm is '${stable}'";
{
  inherit stable node;
  file = builtins.toFile "paddock.yaml" rendered;
}
