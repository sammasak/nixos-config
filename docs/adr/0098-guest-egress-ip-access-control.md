# 0098: The guests' egress policy as IP access control on their container@ units

## Status

Rejected (2026-12-15, fable-driver under coordinator delegation; nixos-config#1514 step 7, PR #1538 closed unmerged).

## Context

0067 keeps a guest off `blockedNetworks` and off its host with the nft table `inet dev-environments`, loaded by its own
unit that every `container@` requires. #1514 step 7 proposed replacing the table, its unit, its heredoc and the
`networking.nftables.flushRuleset` assertion with systemd IP access control on each instance's
`container@<name>.service`:

- `IPAddressDeny=` `blockedNetworks` and `::/0`;
- `IPAddressAllow=` `localhost`, `services.devEnvironments.nameservers` and the host of each `http://<address>:<port>`
  substituter.

PR #1538 built it. On acer this evaluated to `IPAddressAllow=localhost 192.168.10.154`, because lenovo is both the
guests' nameserver and the LAN store cache.

| | nft table (0067) | IPAddressDeny/Allow |
|---|---|---|
| DNS | port 53 only | the nameserver host, every port |
| LAN cache | the cache port only | the cache host, every port |
| lenovo sshd from a guest | refused | open |
| coverage | every `ve-*` veth | declared instances only |
| ordering | `container@` requires the unit, fails closed | none; no cgroup BPF means a warning and no filter |
| host to guest | allowed | refused (both directions are filtered) |

## Decision

The nft table stays, as 0067 describes it. Port scoping on the host that serves DNS and the cache is the safety
invariant: a guest reaches lenovo on 53 and the cache port, never its sshd or anything else it listens on.
`IPAddressAllow=` cannot express a port. The per-port alternative in systemd is a custom BPF program
(`IPEgressFilterPath=`), a new platform piece that rule 11 rules out.

## Consequence

0067 and 0024 are unchanged. Revisit only if the nameserver and the cache move off every host with other listeners,
or systemd gains port-scoped IP access control.
