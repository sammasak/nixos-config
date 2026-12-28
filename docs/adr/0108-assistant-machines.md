# 0108: The assistant's Machines menu reaches a sandboxed Open Terminal on each host over SSH with acer's own key

## Status

Proposed (27 December 2026), epic #2150. Applied by modules/homelab/open-terminal.nix (each machine) and
modules/homelab/assistant-machines.nix (acer, the assistant's host). Enforced by
checks.x86_64-linux.assistant-machines-vm and its two seeds. Slice 1 wires no host: the targets (lenovo-21CB001PMX
and black-pi) and the pinned key follow. Live reading owed after those deploys.

## Context

The owner ordered the feature by name, twice: "this means machines with my nixos-config machines". The coordinator
relayed it as: "an Open Terminal server per host from Nix for lenovo, acer-swift and black-pi (msi and asus inside
their power window only), running as a dedicated unprivileged user with no sudo, bound to the LAN listener table
(sam.fleet.listeners), reachable only from acer's assistant, key or token from sops generated on the host, never a
personal key. Keep #2314's read-only tool as well. State in the PR exactly what that user can read and write. This
is new remote access the owner has ordered; make it the narrowest thing that is still a real shell."

In Open WebUI 0.14.3, and in the fork acer builds (sammasak/open-webui, homelab, 84eee025, the same machines code), a Machine is an Open Terminal server, declared by `MACHINE_CONNECTIONS` (falling back to
`TERMINAL_SERVER_CONNECTIONS`; `open_webui.config`). Each entry has `id`, `name`, `url`, `key` and `auth_type`
(`bearer` sends `key`), and `config`. Open WebUI proxies `/api/v1/machines/<id>/<path>` to it over HTTP and
WebSocket (`open_webui.routers.machines`). A connection whose `config` has no `access_grants` is admin-only
(`open_webui.utils.access_control`, `has_connection_access`). Without `config.open_webui_access` Open WebUI opens no
tunnel that would let programs on the machine call Open WebUI as the user (`open_webui.utils.machines.tunnel`).
nixpkgs at the pinned rev packages `open-terminal` 0.19.1 (MIT). It always needs a bearer key, serves on a Unix
socket it chmods 0600 with `--ipc`, and ships `open-terminal bridge <socket>`, which relays stdin and stdout to that
socket for clients that reach the machine over SSH. Besides `/execute` and terminals it carries a browser, a
desktop, coding agents, notebooks and a port proxy, each with an off switch except the port proxy, which Open WebUI
blocks (`BLOCKED_PATHS`).

## Decision

- Transport: SSH, option (b) of the brief. On each machine, user `open-terminal` holds one key, the public half of
  acer's `assistant-machines` key, with `restrict`, `from=` acer's addresses and
  `command=` the bridge to `/run/open-terminal/ot.sock`. On acer, `assistant-machines-key.service` generates that
  ed25519 key once (`/var/lib/assistant-machines/id_ed25519`, 0600 root, directory 0711 so the public half can be
  read and pinned in hosts/acer-swift/assistant-machines.pub). Until that file exists no machine serves a terminal.
  Each host gets a socket on acer's loopback (8100 up) whose every connection starts one `ssh` as a DynamicUser that
  loads the key as a credential and may reach only that host's address. Only root and the assistant user open those
  ports (`homelab.assistant.backendPorts`, `modules/homelab/assistant-port.nix`). No new port opens on any
  host, so there is no `sam.fleet.listeners` entry: the path is sshd on its existing `sam.fleet.public` LAN entry.
  No sops secret and no owner step exist. It is not acer's host key: ADR 0107 asked for a separate key before a
  wider shell.
- Open Terminal's bearer key is a fixed string in the store (`homelab.openTerminal.apiKey`), no credential: the
  boundary is the 0600 socket, sshd's forced command with `from=`, and acer's port rule.
- `MACHINE_CONNECTIONS` lists one entry per wired host with `config = {}`: admin-only, no tunnel, no grants. A
  non-admin account lists no machine and its proxied request is refused (checked).
- `open-terminal.service` runs `open-terminal run --isolated --ipc` as `open-terminal`, with browser, desktop,
  agents and notebooks off, four terminal sessions at most, and this sandbox, pinned by an assertion:
  `PrivateNetwork`, `RestrictAddressFamilies=AF_UNIX`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`,
  `PrivateDevices`, `PrivateUsers`, `PrivateIPC`, `ProtectProc=invisible`, `NoNewPrivileges`, an empty capability
  set, `RestrictSUIDSGID`, `RestrictNamespaces`, `@system-service` minus `@privileged`, its own `system-openterminal.slice` with `MemoryMax=256M` and `OOMScoreAdjust=500`,
  `TasksMax=64`, a read-only empty `/var/lib` with only its own state bound in, a private `/dev/shm`, and
  `/run/secrets`, `/run/secrets.d`, `/run/keys`, `/run/credentials`, `/var/backup`, `/var/cache`, `/srv`,
  `/dev/mqueue` and the nix daemon socket inaccessible.
- The user's passwd home is `/var/empty`: the SSH session that runs the bridge is outside the sandbox, so nothing
  the shell writes (its home is the state directory) is read by sshd or by bash there (`~/.ssh`, `~/.bashrc`).
- No `systemd-journal` group: a unit's journal can carry a token. No wheel, no sudo rule, not a trusted Nix user.

### What `open-terminal` can read and write

- Reads: what any unprivileged user can read outside the hidden paths: the Nix store, `/etc` (not `/etc/shadow` or
  the host keys, which are root-only), `/run/current-system`, `/proc` entries of its own processes, the system's
  load, memory and mounts, and systemd's unit state over D-Bus (`systemctl status`, `systemctl --failed`; changes
  are refused by polkit). The journal only as far as an unprivileged user may (its own user journal, nothing of
  system units). Not: `/run/secrets` and the sops store, another service's `/var/lib`, `/var/cache`, `/var/backup`,
  `/home`, `/root`, `/run/user`, other users' processes, the nix daemon.
- Writes: `/var/lib/open-terminal` (its home and Open Terminal's logs), `/run/open-terminal` (the socket), and its
  private `/tmp`, `/var/tmp` and `/dev/shm`, which vanish when the unit stops. Nothing else
  (checks.x86_64-linux.assistant-machines-vm lists every writable path).
- Network: none. It cannot open a TCP connection, reach the LAN, the nix daemon (whose fixed-output fetches would be
  a way out) or another host.

## Consequences

- Residual risk, plainly: a prompt injection in anything the model reads (a web page the owner pastes, a file, a
  command's output) can drive a shell on every wired host as `open-terminal`, as often as the owner's chat lets the
  model call tools. It can read everything listed above, including the whole store and `/etc`, put it in a reply,
  fill its 256M and 64 tasks, and write its own state. It cannot leave that user, reach the network, read a secret
  file or change the system.
- What leaves the LAN: the command output the model reads goes to the model provider through the llm-gateway, as
  every chat does. Nothing else: the shell has no network.
- Only the owner's admin account uses it. If the owner shares a chat in `continue` mode, the person it is shared
  with can drive the owner's machine session through that chat (`can_use_session_machine`); sharing is the owner's
  own act.
- Each request is one SSH handshake: on black-pi a request also starts the Python bridge. Slower, not unsafe.
- Targets are only the always-on hosts other than acer: lenovo-21CB001PMX and black-pi (both modules assert it).
  acer's expendable memory is spent, so on acer only the forwards run, in a 48M slice, at most six connections per
  host. msi-ms7758 and asus-b460m are never targets: Open WebUI fetches each machine's spec at every start, so a
  sleeping host would be contacted outside its power window.
- The model reaches it without built-in tools: a chat with a machine selected gets that machine's Open Terminal
  tools (`get_machine_tools`, gated by the model's `capabilities.terminal`, default on, and `ENABLE_TOOL_SERVERS`),
  not through `builtin_tools`, which stays off. The admin also has the terminal tab and file browser directly.
- `#2314`'s read-only `fleet_status` tool stays as it is (docs/adr/0107-assistant-fleet-status.md).
