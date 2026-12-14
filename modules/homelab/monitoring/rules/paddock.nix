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
  served =
    lib.filter (m: m.provider == "asus-paddock")
      (lib.importTOML ../../llm-gateway-asus.toml).models;
  stable = (lib.head served).id;
  src = builtins.readFile ./paddock.yaml;
in
assert lib.assertMsg (homelab.windowed != { } && power != null)
  "rules/paddock.nix: PaddockDecodeSlow is gated by homelab.nix's power window; ${node} or the fleet has none";
assert lib.assertMsg
  (
    power.wake == "Mon-Fri ${hhmm homelab.window.wake}"
    && lib.hasSuffix " ${hhmm homelab.window.off}" power.off
  )
  "rules/paddock.nix: ${node}'s power window (${power.wake}, off ${power.off}) is not homelab.nix's (${hhmm homelab.window.wake} to ${hhmm homelab.window.off}), so its night gate would be wrong";
assert lib.assertMsg (lib.length served == 1)
  "rules/paddock.nix: llm-gateway-asus.toml must hold exactly one asus-paddock model, the stable arm";
{
  inherit stable node;
  file = builtins.toFile "paddock.yaml" (
    lib.replaceStrings [ "@STABLE_ARM@" "@OUTSIDE_WINDOW@" ] [ stable homelab.outside ] src
  );
}
