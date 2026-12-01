# 0063: node-exporter listens on the fleet address

## Context

black-pi's Prometheus scrapes every host in sam.fleet.hosts through each host's node-exporter listener.

## Decision

node-exporter binds the host's fleet address, reachable through the trusted interfaces too, whatever the listener rule
admits. A host off the fleet has no address or listener, and an assertion says so instead of an attribute error. As
DHCP can bring the address after the unit, it waits for the network and retries below the start limit.

## Consequence

Every fleet host is scraped by name; a host without a fleet entry fails evaluation.
