# 0045: A lan port is opened by its module's list, rendered by network.nix

## Context

A `lan` entry of `sam.fleet.public` says what a host may admit from `sam.fleet.lanCidr`. ntfy.nix, adguardhome.nix
and specialisations/gaming.nix each rendered that rule by hand with `mkDualBackendFirewall`. Rendering every `lan`
entry in network.nix instead would open asus's Sunshine ports in its default boot, and ntfy's and AdGuard's ports on a
host where the service is off, since the fleet facts are the same on every host and in every boot entry.

## Decision

`sam.firewall.lanPorts` (modules/core/network.nix) lists the lan ports a host opens. The serving module sets it when
it runs; network.nix renders every entry with the same rule it audits against, and fails evaluation when an entry is
no `lan` public entry for the host.

## Consequence

One renderer and one audit for every LAN-scoped port. A module names a port twice: once as a fleet fact (may open)
and once in `lanPorts` (does open), and the assertion ties the two.
