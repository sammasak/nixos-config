# 0091: The DNS host admits its own guests' queries

## Context

A fleet guest's resolver is the fleet's DNS host's LAN address (`services.devEnvironments.nameservers`,
modules/workers/default.nix), not its host's resolv.conf. On acer, msi and asus the query is forwarded and
masqueraded, so AdGuard sees a LAN source and the `lan` entry for udp 53 admits it. lenovo is the DNS host: its own
pool slots (ADR 0088) send the query to lenovo itself, so it arrives on INPUT from `10.233.<i>.2` on the slot's
veth, unmasqueraded and outside `sam.fleet.lanCidr`. The guests' guard (ADR 0067) lets port 53 through; the host
firewall had no rule for it and dropped it. Every lookup in a lenovo slot timed out (#1257): no push, no devenv.

## Decision

The host that is its own guests' resolver opens udp 53 on `ve-+`, nspawn's host-side veth prefix, while it runs a
guest, any instance and not only a pool slot (`networking.firewall.interfaces`, modules/workers/default.nix). The
DNS host is the host of the `lan` port-53 entry of `sam.fleet.public`; the module takes interface, port and protocol
from that host's interface entry for the same port, and modules/core/fleet.nix gives both entries one host. No other
host opens it.

- **By interface, not by source.** The guard already holds every `ve-*` veth by pattern (ADR 0067), and a public
  entry scopes by interface (modules/core/network.nix). A source rule for `10.233.0.0/16` would be a rule the
  contract does not read.
- **udp alone**, as the LAN gets: AdGuard serves the LAN udp 53 and DoT, and the guests' resolv.conf names no port
  but 53. A truncated answer's retry over tcp fails for a guest as it does for a LAN client.
- **iptables only.** `ve-+` is iptables' wildcard; the nftables backend reads it as one interface's name and would
  open nothing, so the module fails evaluation there instead.

## Consequence

A guest on lenovo reaches one more thing on its host: AdGuard's udp 53, the resolver it was already given, with the
filtering and query log every LAN client gets. Its other ports, ping and the LAN stay dropped. The packet-level proof
is the deploy check: from a lenovo slot, `getent hosts github.com` answers and `nc -z -w 3 192.168.10.154 22` times
out.
