# 0067: The guests' firewall is an nft table in its own unit

## Status

Superseded 2026-12-15 by 0098 (nixos-config#1514 step 7): the table and its unit are gone, the policy is IPAddressDeny/Allow on each `container@`.

## Context

`services.devEnvironments.blockedNetworks` keeps a guest off the LAN and off its host. Its rules were iptables chains
(`dev-env-forward`, `dev-env-input`) jumped to from FORWARD and INPUT for `ve-+`, written into
`networking.firewall.extraCommands` and `extraStopCommands`. The reload script of upstream's iptables
firewall module runs the new stop commands first, which removed the jumps,
and adds a drop guard to INPUT only. FORWARD's policy is ACCEPT, so the guests reached the blocked networks for the
length of every reload. If the start script failed, the stop script ran and left the guests unfiltered until the next
successful start.

## Decision

- **Own table and unit.** The rules are the nft table `inet dev-environments`. `dev-environments-firewall.service`
  loads it with one `nft -f` file: `add table`, `delete table`, then the full table. The kernel applies the file as
  one transaction. Nothing of the host firewall's scripts names the table, so a firewall reload, start or stop never
  touches it.
- **Reloaded, not restarted.** The unit is `reloadIfChanged`, and its reload loads the same file, so a switch replaces
  the rules without a stop. Its stop destroys the table, which also succeeds when the table is absent.
- **Fails closed.**
  - A file that fails to load is rejected whole, and the previous table stays in force. The reload fails visibly
    (the switch reports it).
  - Every running instance's `container@` requires the unit and is ordered after it, so a guest cannot start on a
    boot where the table never loaded.
- **Deny by pattern.** Both chains guard every `ve-*` interface (nspawn's host-side veth prefix), not a list of the
  current instances.
  - Any nspawn guest on a host with the unit is held to the same rules: one whose `paused` flag disagrees with the
    running state, one added by a switch, one not declared by this module.
  - The ruleset names no instance, so adding one changes nothing to reload: its veth is guarded before its container
    starts.
- **The unit exists only where there is something to guard:** `blockedNetworks` set and at least one running
  instance.
- **nftables setting refused.** `networking.nftables.flushRuleset` is refused by an assertion: its flush would drop the
  table. Without it, `networking.nftables` and iptables (legacy or nft) coexist with the table, because each table's
  drop is final and an accept ends only its own chain.

## Consequence

- **Restart vs reload.** Restarting or stopping the unit stops the running guests through `Requires=` (their homes are
  bind mounts, so nothing is lost). Emptying `blockedNetworks` while guests run removes the unit, and the switch's stop
  of it stops them the same way; start them after that switch if it did not. Change the rules with a reload.
- **Old chains, the one-time deploy step.** The old iptables chains and their `ve-+` jumps are not removed by the new
  configuration: the new firewall scripts no longer name them. There is no migration code. On acer and msi, once
  after the first switch to this configuration, as root:

  ```
  iptables -D FORWARD -i ve-+ -j dev-env-forward; iptables -D INPUT -i ve-+ -j dev-env-input
  iptables -F dev-env-forward; iptables -X dev-env-forward; iptables -F dev-env-input; iptables -X dev-env-input
  ip6tables -D FORWARD -i ve-+ -j DROP; ip6tables -D INPUT -i ve-+ -j dev-env-input
  ip6tables -F dev-env-input; ip6tables -X dev-env-input
  ```

  A reboot does the same.
  - Until then they only drop, so the guests are never less guarded.
  - They do keep the old policy alive: a `blockedNetworks` entry removed later still drops until they are gone.
- **The packet-level proof is the deploy check.** No VM test sets `blockedNetworks`. The evaluation test
  (`nixos:workers-eval-test`, `check_blocked`) covers the unit, the dependency, the rule order and `nft --check` of
  the rendered file. On acer then msi, the deploy check is:
  - `iptables-save` and `nft list table inet dev-environments`, before and after;
  - from a slot: the LAN and the host's sshd refused, while DNS, the LAN store cache and the internet answer;
  - one `systemctl reload firewall` while probing.
