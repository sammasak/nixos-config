# 0024: Guest egress through NAT, host addresses blocked

## Status

Amended 2026-12-15 by 0098: blockedNetworks and IPv6 are denied by IPAddressDeny on each `container@`, not in FORWARD and INPUT.

## Context

Guests get addresses in 10.233.0.0/16 behind veths.

## Decision

The /16 is NATed out, with an unreachable route so an address with no running instance fails at once, not on a
timeout. blockedNetworks are dropped in FORWARD and INPUT, as a guest's connection to the host's own addresses is
never forwarded. IPv6 is link-local only, but the host's fe80 address answers from the guest, so the same chain drops
new connections there, keeping ICMPv6 for neighbour discovery.

## Consequence

A guest reaches the host only through the services bound for it.
