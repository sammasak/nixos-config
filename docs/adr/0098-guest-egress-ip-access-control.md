# 0098: The guests' egress policy is IP access control on their container@ units

## Context

0067 kept a guest off `blockedNetworks` and off its host with the nft table `inet dev-environments`, loaded by its own
unit that every `container@` required. That was a table, a unit, a heredoc script and an assertion against
`networking.nftables.flushRuleset`, for a policy systemd expresses on the unit that runs the guest (#1514 step 7).

## Decision

Each instance's `container@<name>.service` sets:

- `IPAddressDeny=` `blockedNetworks` and `::/0`. The host's veth address (`10.233.<i>.1`), its LAN address and the other
  guests fall in the private ranges the runtime-host role sets.
- `IPAddressAllow=` `localhost`, `services.devEnvironments.nameservers` and the host of each `http://<address>:<port>`
  substituter. An allow wins over a deny.

The rule runs as cgroup BPF on every socket of the unit's processes, the guest's own netns included. The nft table, `dev-environments-firewall.service` and the `flushRuleset`
assertion are deleted; the egress proxy is unix sockets and needs no address.

## Consequence

- **Ports.** `IPAddressAllow=` has no port: the DNS hosts and the cache hosts are open on every port, where the table
  allowed only 53 and the cache port. DNS is the fleet's resolvers only, no longer port 53 anywhere.
- **Declared instances only.** The policy is per unit, not per `ve-*` veth: an nspawn guest this module does not
  declare is not covered.
- **Both directions.** A connection from the host to a guest's address is refused too (nothing uses one: shells
  enter by `machinectl`).
- **Fails open on a kernel without cgroup BPF.** systemd then logs a warning and starts the unit unfiltered; acer's
  kernel has it, and the deploy check is the proof.
- **Running guests.** Whether a switch's daemon-reload reapplies a changed list to a running guest is unverified; the
  deploy check restarts one first.
- **The deploy check:** from a guest, a LAN host and the host's sshd refused; DNS, the LAN store cache and
  `https://github.com` answer.
