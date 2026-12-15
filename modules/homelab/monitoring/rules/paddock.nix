{ lib, fleet }:
let
  homelab = import ./homelab.nix {
    inherit lib;
    inherit (fleet) hosts;
  };
  node = fleet.listeners.paddock-asus.host;
  power = fleet.hosts.${node}.power;
  two = n: if n < 10 then "0${toString n}" else toString n;
  hhmm = t: "${two t.h}:${two t.m}";
  arms = import ../../paddock-arms.nix;
  stable = arms.stem arms.stable;
  rendered = lib.replaceStrings [ "@STABLE_ARM@" "@OUTSIDE_WINDOW@" ] [ stable homelab.outside ] (
    builtins.readFile ./paddock.yaml
  );
in
assert lib.assertMsg (homelab.windowed != { } && power != null)
  "rules/paddock.nix: PaddockDecodeSlow is gated by homelab.nix's power window; ${node} or the fleet has none";
assert lib.assertMsg
  (
    power.wake == "Mon-Fri ${hhmm homelab.window.wake}"
    && lib.hasSuffix " ${hhmm homelab.window.off}" power.off
  )
  "rules/paddock.nix: ${node}'s power window (${power.wake}, off ${power.off}) is not homelab.nix's (${hhmm homelab.window.wake} to ${hhmm homelab.window.off}), so its night gate would be wrong";
assert lib.assertMsg (!lib.hasInfix "@" rendered)
  "rules/paddock.nix: the rendered rules still hold a placeholder (@...@); the stable arm is '${stable}'";
{
  inherit stable node;
  file = builtins.toFile "paddock.yaml" rendered;
}
