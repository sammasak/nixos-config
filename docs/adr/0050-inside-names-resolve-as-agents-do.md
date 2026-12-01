# 0050: Inside names resolve as agents do, and not outside

## Context

Agents resolve inside names through the host's resolver, lenovo's AdGuard, and inside names must not be findable from
outside the LAN.

## Decision

The inside TCP probes name their targets and resolve them through the host's resolver, as an agent asks for the name.
A DNS probe asks 1.1.1.1 for an inside name with query type A (the default ANY is refused, NOTIMP) and expects
NXDOMAIN.

## Consequence

A broken inside resolver fails the inside probes, and an inside name published to the public DNS alerts.
