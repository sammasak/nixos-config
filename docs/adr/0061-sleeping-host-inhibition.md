# 0061: A sleeping host's planned power-off pages nothing

## Context

Hosts with a power window turn off on schedule (homelab-gitops#188), and HostExpectedOff fires for them meanwhile
(modules/homelab/monitoring/rules/homelab.nix).

## Decision

While HostExpectedOff fires for a host, anything labelled with that host is inhibited. TargetDown carries no node, so
it leaves the host's targets out itself (modules/homelab/monitoring/rules/upstream/general.yaml). A host that does not
sleep never fires HostExpectedOff.

## Consequence

A planned power-off is silent; an unplanned outage of the same host still pages.
