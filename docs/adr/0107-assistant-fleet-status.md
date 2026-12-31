# 0107: The assistant reads fleet status through fixed SSH forced commands, not Open WebUI's Machines

## Status

Accepted (27 December 2026), nixos-config#2302, epic #2150.

## Context

The owner asked for "machines with my nixos-config machines". In the installed Open WebUI 0.14.3 on acer, a Machine
is an Open Terminal server (`open_webui.routers.machines` lines 1 to 9; `MACHINE_CONNECTIONS` in
`open_webui.config` lines 379 to 383). Open WebUI reaches it over HTTP with a bearer key, or installs it itself
over SSH with `curl | sh` and `uv tool install` (the `bootstrap.sh` of `open_webui.utils.machines`, lines 25 to 35). The model
then gets Open Terminal's tools: `run_command`, file reads and writes, terminals (`open_webui.utils.tools` lines
1968 to 1985). nixpkgs at the pinned rev carries `open-terminal` 0.19.1. That is a shell, not status. The menu stays
off in the declared environment (`MACHINE_CONNECTIONS=[]`); as with every setting under the #2301 rule, an admin
could still add a Machine in the running process through the admin-only endpoints (`open_webui.routers.machines`,
`get_admin_user`), and it is gone at the next restart. The model cannot reach those endpoints.

A tool server can be declared whole in the environment: `TOOL_SERVER_CONNECTIONS` (`open_webui.config` lines 366
to 375) with `spec_type` `json` carries its OpenAPI spec inline (`open_webui.utils.tools` lines 2222 to 2249), path
parameters are substituted URL-quoted (lines 2389 to 2390), a `text/plain` answer reaches the model as text (lines
2430 to 2434), and a connection with no `access_grants` is admin-only, checked on every call
(`open_webui.utils.access_control` lines 165 to 173, `open_webui.utils.tools` line 661).

## Decision

One OpenAPI tool, `fleet_status(host, check)`, served by nixpkgs' `webhook` on acer's loopback. `host` is one of the
fleet's hosts that never sleep (`sam.fleet.hosts`, `sleeps = false`): lenovo-21CB001PMX, acer-swift, black-pi; or
one with a power window (`power`): msi-ms7758, asus-b460m (#2570, below).
`check` is `uptime`, `failed` (`systemctl --failed`), `generation` (`readlink /run/current-system`) or `factory` (a fixed `grep` of the factory's state, slot, WIP, awaiting-live, merge and picker lines from lenovo's textfile metrics; empty on hosts without them). Each hook only
copies a Unix socket to its answer with `socat`; no part of the request reaches a process. Each socket starts one
`ssh` as a DynamicUser that alone loads acer's host key (LoadCredential), may only reach that host's address, and runs
in `assistant-fleet.slice` (96M, OOMScoreAdjust 500), an expendable slice outside acer's counted budget (`sam.memory.expendable`), so the kernel and systemd-oomd kill there first and the assistant's cap is untouched. On each target a system user
`fleet-status-<check>` holds one key: acer's host key, already pinned in `hosts/acer-swift/ssh_known_hosts`, with
`restrict`, `from=` acer's address and `command=` the fixed command. That is the pattern of `nix-builder` and
`backup-pull` (`modules/core/remote-builds.nix`, `modules/homelab/authentik.nix`): no new key, no secret, no owner step.
One user per check instead of a dispatcher script: sshd ignores the client's command line, so there is nothing to
parse. Only root and the assistant user open the tool port (nftables, the pattern of
`modules/homelab/assistant-port.nix`).

A power-window host is never contacted outside its window. Each of its checks has two sockets on one path that
conflict: the SSH one, wanted by `fleet-status-<host>-on.target`, and one whose service only prints `off` with no
network (`IPAddressDeny=any`), wanted by `fleet-status-<host>-off.target`. Two timers start those targets at the
host's `power.wake` and `power.off` times. At boot a oneshot (`fleet-status-<host>-boot`, not rerun on a switch)
starts the off side, so an acer boot inside the window answers `off` until the next wake: conservative, never a
contact. Nothing a switch restarts (`sockets.target`, `multi-user.target`) wants either side, so a deploy keeps the
side the clock chose. Inside the window an owner who powered asus off by hand gets the SSH timeout. A host with
`alwaysOnUntilOwnerSays` is wired as always on.

Left out: journal tails (a unit can log a token), unit status, and lenovo's deploy records.

## Consequences

- What a prompt injection can do with it: read the four checks on five hosts (two of them only inside their power window), as often as it likes, and put the
  text in a reply. They reveal uptime, load and the count of logged-in sessions, the names of failed units, and the
  running system's store path (host name, NixOS version and nixpkgs rev). It cannot run another command, open a pty,
  forward a port, write a file or reach another host, and a friend account (role user or pending) gets no tool.
- `systemctl --failed` prints each unit's description, and for device and mount units part of it comes from outside
  (a USB product string, a filesystem label). That is a bounded injection path into a read-only tool: the model's
  only tool is this one, built-in tools are off, and what is left is a link or image in the owner's own chat.
- A host's sshd answers acer's host key for these users: whoever holds that key (root on acer) can already reach
  `nix-builder` on msi, which is more.
- Before a wider shell: its own PR and ADR, a key that is not acer's host key, a per-command allow-list with its
  argument grammar proven by a test, the journal's exposure decided unit by unit, and the owner's yes.
