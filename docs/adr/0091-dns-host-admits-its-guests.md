# 0091: The DNS host admits its own guests' queries

## Status

Withdrawn on 10 December 2026 by [#1403](https://github.com/sammasak/nixos-config/pull/1403) (follow-up on #1382).
lenovo, the DNS host, declares no guests any more, so the rule was never rendered: the `sam.fleet.public` entry for
`ve-+`, the module code that opened it and the fleet-contract row that expected it were deleted. Context, Decision,
Consequence and Verification below are the decision as it was taken, kept as history; none of it is in the config.

## Current state

No host opens udp 53 on `ve-+`, nor any port but the egress listeners' tcp ports (4100, 4102, 4108, 4110; ADR 0067). The only guests are on hosts that are not the DNS host (acer's
`agent<n>`, `dev<n>` and `pi<n>`), so their queries to lenovo's AdGuard are forwarded and masqueraded and arrive as
LAN sources under the `lan` udp 53 entry. Each host's `fleet-contract-<host>` check (`flake-modules/fleet-contract-check.nix`) asserts that no host, lenovo
included, opens more than those egress ports to its guests' veths, or trusts one.

Open question: a host that is both the DNS host and a worker host would again drop its own guests' lookups, and today
nothing opens that path or fails evaluation on that combination.

## Context

A fleet guest's resolver is the fleet's DNS host's LAN address (`services.devEnvironments.nameservers`,
modules/workers/default.nix), not its host's resolv.conf. On acer, msi and asus the query is forwarded and
masqueraded, so AdGuard sees a LAN source and the `lan` entry for udp 53 admits it. lenovo is the DNS host: its own
pool slots (ADR 0088) send the query to lenovo itself, so it arrives on INPUT from `10.233.<i>.2` on the slot's
veth, unmasqueraded and outside `sam.fleet.lanCidr`. The guests' guard (ADR 0067) lets port 53 through; the host
firewall had no rule for it and dropped it. Every lookup in a lenovo slot timed out (#1257), so a slot could
not resolve github.com to push, and devenv could not fetch its inputs.

## Decision

The host that is its own guests' resolver opens udp 53 on `ve-+`, nspawn's host-side veth prefix, while it runs a
guest, any instance and not only a pool slot (`networking.firewall.interfaces`, modules/workers/default.nix), under
a `sam.fleet.public` entry naming that interface. No other host opens it. The DNS host is the host of the `lan`
port-53 entry of `sam.fleet.public`; the module takes interface, port and protocol from that host's interface entry
for the same port and protocol. At the time that host was lenovo, and modules/core/fleet.nix gave both entries one
host through its `dns` binding, so moving the DNS host moves the interface entry with it: neither the old host keeps
an entry with no rule, nor does the new host render a rule with no entry, which modules/core/network.nix's assertion
(`strayLines`: an accept line that no listener or public entry for that host derives) would fail.

- **By interface, not by source.** The guard already holds every `ve-*` veth by pattern (ADR 0067), and a public
  entry scopes by interface (modules/core/network.nix). "The contract" is that module's check: it reads every accept
  line of the rendered firewall and fails one that no listener or public entry derives, so a source rule for
  `10.233.0.0/16` would have to be an entry too. It would also admit a LAN packet carrying a spoofed `10.233` source
  address, which the match on the veth cannot.
- **udp alone**, by parity with the LAN entry, which is udp 53 plus DoT (853) and no tcp 53. The cost is below.
- **iptables only.** `ve-+` is iptables' wildcard; the nftables backend reads it as one interface's name and would
  open nothing, so the module fails evaluation there instead.

## Alternatives

- **NAT on lenovo, as on the other hosts.** The query would leave the slot's veth, be masqueraded and come back as a
  LAN source. That sends a packet to the host's own address through the forward path and the NAT table for no gain
  over one input rule, and it changes the source AdGuard logs from the slot to lenovo.
- **Trust `ve-+` outright.** Every port of the host would open to every guest, undoing the guard of ADR 0067, which
  exists to keep a guest off its host.

## Consequence (as decided, withdrawn by #1403)

A guest on lenovo would have reached one more thing on its host: AdGuard's udp 53, the resolver it was already
given, with the filtering and query log every LAN client gets. Its other ports, ping and the LAN stay dropped. The
rule covers every nspawn guest on the DNS host, not only pool slots and not only inside the claim window (ADR 0088),
for as long as `services.devEnvironments.running` is non-empty.

A truncated answer is retried over tcp, which the host firewall does not open on `ve-+`: in a guest on lenovo a
lookup whose answer does not fit in udp fails. The LAN entry is udp alone too, which is the parity this keeps.

## Verification (as decided; the rule and this procedure are gone)

The dns half was covered: `exec-pool-slot-probe` runs a `dns` check (github.com resolves from inside the slot, every
5 minutes; execution-pool-contract.md). Only the isolation half, the `nc` line, is manual. Run both in a
lenovo slot:

```
getent hosts github.com
nc -z -w 3 192.168.10.154 22
```

The address is lenovo's own LAN address (its `sam.fleet.hosts` entry in modules/core/fleet.nix; substitute it if it
changes), so the second command tries the host's sshd from a guest.

- `getent` times out: the udp 53 rule is missing (the entry, or no guest is running so the rule is not rendered).
- `nc` connects: the guard of ADR 0067 leaks and the guest reaches its host. It must time out.

Record the result in the issue or pull request that changed the rule. Running it automatically is the slot probe of
#1230, not a new check here.
