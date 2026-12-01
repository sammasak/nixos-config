# 0049: Inside listeners are probed from black-pi

## Context

Fleet listeners serve other hosts on the LAN, and adguardhome.nix answers the inside names.

## Decision

Black-pi probes every inside name it may reach, ntfy's included. It leaves out UDP ports, hosts that sleep
(HostExpectedOff covers them) and listeners whose firewall admits other hosts only.

## Consequence

A probe never fails by design; a listener black-pi cannot reach goes unprobed.
