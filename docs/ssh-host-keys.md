# SSH host keys: verified, pinned, fail closed

`modules/core/ssh-known-hosts.nix` (nixos-config#86) pins the Ed25519 host
public key of every managed machine and of github.com in
`/etc/ssh/ssh_known_hosts` on every host, and sets `StrictHostKeyChecking yes`
for all ssh clients and for every deploy-rs node. A known host connects
without a prompt; an unknown name or a changed key fails the connection.
Host keys only: user login keys (`authorized_keys`) live in `lib/users.nix`.

Each managed machine's pin is in its own directory, `hosts/<dir>/ssh_known_hosts`:
a `#` line with the evidence and the SHA256 fingerprint, then one line in
`known_hosts` format, `<name>[,<alias or address>…] ssh-ed25519 <key>`. The
module reads that file for every deploy node of `flake-modules/hosts.nix`,
appends the host's `sam.fleet` address and extra addresses
(`modules/core/fleet.nix`), and fails every host's build, naming the file,
while a deploy node has none or it does not hold exactly one such line. List
in the file only what `sam.fleet` does not give (msi's `msi` alias). github.com's pin stays in the module. The file is plain
`known_hosts`, so `ssh-keygen -lf hosts/<dir>/ssh_known_hosts` prints the
fingerprint to compare with its comment.
`scripts/test-ssh-known-hosts.py` (check `checks.x86_64-linux.ssh-known-hosts`, part of
`nixos:qa`) pins the fingerprints below; `scripts/ssh-known-hosts-verify.sh`
re-reads the keys live from their sources.

## Inventory (verified 2026-11-04)

The evidence for every fleet host is independent of any ssh connection: a
NixOS host here decrypts its sops secrets with `/etc/ssh/ssh_host_ed25519_key`,
and the recipient the owner wrote into `secrets/.sops.yaml` for that host at
onboarding is `ssh-to-age` of exactly that key. A pinned key whose age form is
the host's recipient is therefore the key that host has been decrypting with. The live read of
`/etc/ssh/ssh_host_ed25519_key.pub` over ssh is a consistency check on top.

The same test then requires every `config.sops.secrets.<name>.sopsFile` a host
declares to list that host's recipient in the file's own plaintext `sops:`
metadata (`.sops.yaml` rules apply only to newly encrypted files, so an old file
can lag them). It reads no ciphertext. A failure names the secret and file:
add the host with `sops updatekeys <file>` (an owner decision) or stop
declaring the secret on that host.

| Entry | Names and addresses | SHA256 (Ed25519) | Evidence |
|---|---|---|---|
| github | github.com | `+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU` | `api.github.com/meta` (`ssh_keys`, `ssh_key_fingerprints.SHA256_ED25519`) |
| lenovo-21CB001PMX | lenovo-21CB001PMX, 192.168.10.154 (+ localhost on itself) | `7DLYFLKZ4wrcrO0Bk7MnZ8yYHrVeu5pFsSwYWjvpNGs` | read on the machine; sops recipient `age13lj7p…gqc4y` |
| acer-swift | acer-swift, 192.168.10.110 | `5Ong1jvhk4Hgx82l2fYrKBjqlkVyG5rYvYfVPo7WdRY` | sops recipient `age1uu9y3…xlyuk`; live read equal |
| msi-ms7758 | msi-ms7758, msi, 192.168.10.235 | `JebDBAzSWRc/WHY8wQG7jVcidYFp4eFKyjuTzXl5Jwc` | sops recipient `age1g0k9v…mvcx4r`; live read equal |
| asus-b460m | asus-b460m, 192.168.10.113 | `SsemYL0zG8kEdMlejNVgNsVsI+DF/PVHs3olZqR8S84` | read on the console on 2026-11-16; sops recipient `age1ye0ma…h2ksl` |
| black-pi | black-pi, 192.168.10.137, 192.168.10.136 | `i78xzl+ImmEgGFp0QehlBaa3zuFgkpk2nU5ALIHZMjY` | sops recipient `age16l5rq…yx7tn`; live read equal on .137 |

The addresses are routing, not identity: a host's key is pinned for every
address it is reached by (black-pi's .136 comes from
the owner's `~/.ssh/config` aliases). Tailscale addresses and MagicDNS names
are not pinned: only lenovo (Tailscale SSH on, `tailscale set --ssh`) and the phone
are on the tailnet, so a NixOS client reaching lenovo off-LAN by its MagicDNS
name fails closed until that name is added to lenovo's entry. No Mac or CI
runner is managed by this repository. The owner's own `~/.ssh/config` keeps
a `StrictHostKeyChecking no` block for ephemeral workstation VMs
(192.168.10.20x, keys change on every boot); that file is outside this
repository and wins over the system file for the hosts it names.

Each host runs the same `ssh_known_hosts`; a host additionally pins
`localhost`, `127.0.0.1` and `::1` to its own key, which is what keeps
lenovo's loopback deploy-rs node working under the strict setting.

## Validate a fingerprint

On the machine, or over a connection already pinned:

```sh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

compare with the table and with the host's `hosts/<dir>/ssh_known_hosts`. From elsewhere, after the pin:

```sh
scripts/ssh-known-hosts-verify.sh            # all fleet hosts and github.com
scripts/ssh-known-hosts-verify.sh acer-swift # one host
```

It prints, per host, the sops-recipient check (offline), the live read
(over the pinned connection; a changed key shows as UNREACHABLE because the
connection itself fails) and any CONTRADICTION: ssh accepts a key found in
either the system pin file or `~/.ssh/known_hosts`, so a first-use entry of
yours for a pinned name or address that carries a different key would still
be trusted (acer held its own key under `lenovo-21cb001pmx`, which resolves
to 127.0.0.2 there). The script names such entries with the
`ssh-keygen -R <name> -f ~/.ssh/known_hosts` that removes them; run it once on
each client after the switch. Exit 1 means a mismatch or contradiction, 2
means something could not be checked; both deserve a look. Converting a key
yourself: `ssh-to-age < /etc/ssh/ssh_host_ed25519_key.pub`.

`ssh-keyscan` is never the verification: it shows what a server claims, not
who it is. It is fine as a cross-check once the fingerprint is known.

## Onboarding a fresh machine

1. Install it; the first boot generates `/etc/ssh/ssh_host_ed25519_key`.
2. On its console (or over a channel you already trust, such as the
   installer's serial console or a key read before the machine left your
   desk) run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` and note
   the SHA256 fingerprint. `cat` the `.pub` file for the key itself.
3. Write `hosts/<dir>/ssh_known_hosts`: a `#` line with how the key was read
   and its fingerprint, then `<name>[,<alias>…] ssh-ed25519 <key>` with every
   name and address the host is reached by that `sam.fleet` does not give; add
   the fingerprint to `EXPECTED` and, once the host has a sops recipient
   (`ssh-to-age` of the same key, the usual onboarding step), the recipient to
   `SOPS_RECIPIENTS` in `scripts/test-ssh-known-hosts.py`; add the row above.
   For an SD-image Pi the host key can be generated on this workstation and
   written into the image, which verifies it by construction.
4. `nix build .#checks.x86_64-linux.ssh-known-hosts` and `nix flake check --no-build`,
   then open the PR. After the switch, every host connects to the new one
   without a prompt; until then connections to it fail closed, which is the
   intended state for an unverified machine. There is no
   `StrictHostKeyChecking no` step and no unverified `ssh-keyscan` trust.

## Reinstallation and legitimate key rotation

A reinstall or `rm /etc/ssh/ssh_host_*` gives the machine a new key, and
every pinned client refuses it ("REMOTE HOST IDENTIFICATION HAS CHANGED" or
"Host key verification failed"); that refusal is the point. Verify the new
fingerprint on the console as in onboarding, update the host's
`hosts/<dir>/ssh_known_hosts`, the
test table and this table in one PR, and switch the clients. Until the switch
lands, reach the host only through a channel that does not depend on its ssh
key (console, BMC, serial).

## Recovery

- A pin is wrong (typo, stale key after an unrecorded reinstall): fix the
  entry as above. To reach the host meanwhile, read its key on the console
  (`cat /etc/ssh/ssh_host_ed25519_key.pub`), put that one line, prefixed with
  the host name, into a private temporary file, and connect with the global
  pin file switched off so the stale entry cannot interfere:

  ```sh
  kh=$(mktemp); printf '%s %s\n' host 'ssh-ed25519 AAAA…' > "$kh"
  ssh -o GlobalKnownHostsFile=/dev/null -o UserKnownHostsFile="$kh" -o StrictHostKeyChecking=yes host
  ```

  Still strict: the connection succeeds only if the server holds the key the
  console showed. Remove the file afterwards.
- A whole host must not enforce the pins for a while: add
  `programs.ssh.extraConfig = "Host *\n  StrictHostKeyChecking ask\n";` (default
  priority, no `mkForce`) to that host's configuration and switch. It lands
  ahead of the module's strict block, and ssh keeps the first value it reads,
  so unknown hosts prompt again while the pins stay. Do not empty
  `programs.ssh.knownHosts` or `mkForce` `programs.ssh.extraConfig`: the
  first fails lenovo's jump-host assertion, the second drops the worker and
  gpg-agent entries other modules add.
- deploy-rs refuses a node: its `sshOpts` carry
  `StrictHostKeyChecking=yes`, so the cause is a missing or changed pin for
  the node's hostname; fix the pin, never the option.

## Scope notes

The lenovo user-identity question (gpg-agent's SSH socket without
identities) is not a host-key matter and is not covered here; see #125 and
the "Git authentication from lenovo" section of `lenovo-git-auth.md`.
A host CA would replace this table at a larger fleet size; not needed now.

## Secret scopes

SOPS-nix with age-based encryption. Config in `secrets/.sops.yaml`. Secrets decrypt at activation (every switch and boot) to `/run/secrets/`; a host decrypts with its host key, so the pinned keys above are the recipients.

Each consumer declares the `sops.secrets` it reads, next to its unit; `modules/core/sops.nix` sets the host-key age identity on any host that has a secret, and declares the nix access token. The Claude Code OAuth token: `modules/programs/cli/claude-code/oauth-token.nix` (`devTools` hosts) and the workers' anthropic egress. The Pi gateway key: `modules/programs/cli/pi/key.nix` (`pi` hosts), the workers' gateway egress and alert-finding. The ntfy publish token and its header: `homelab/failure-pages.nix`, on every host. The Cloudflare API token and Tailscale authkey: `acme.nix` and `tailscale.nix`. The OTLP token: `native-otel-relay.nix` on `nativeOtel` hosts.

Secret scopes in `secrets/.sops.yaml`:

| Path pattern | Recipients | Purpose |
|--------------|-----------|---------|
| `homelab/nix-signing-key.yaml` | Personal + lenovo | deploy-rs closure-signing private key (workers trust the public half) |
| `homelab/wifi.yaml` | Personal + lenovo, acer-swift, black-pi, naked-pi (msi is wired) | Home Wi-Fi PSK |
| `homelab/llm-gateway.yaml` | Personal + acer-swift | llm-gateway's provider and project keys |
| `homelab/authentik.yaml` | Personal + acer-swift | Authentik's secret key, the Grafana OIDC pair and the Google sign-in client (`google_oauth_client_id`, `google_oauth_client_secret`, read by the `google` source blueprint; without both keys the blueprint is left out, docs/adr/0106-authentik-google-sign-in.md). Authentik stores the Grafana and Google client secrets in its database, so they are also in acer's nightly dumps and lenovo's off-host copy |
| `homelab/grafana.yaml` | Personal + black-pi | Grafana's admin, OIDC client and secret key |
| `homelab/cloudflare.yaml` | Personal + lenovo, acer-swift | ACME DNS token (lenovo, and acer's Caddy) |
| `homelab/tailscale.yaml` | Personal + lenovo | Tailscale authkey |
| `homelab/ntfy.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m, black-pi | ntfy's publish token for the fleet topics |
| `homelab/ntfy-publisher.yaml` | Personal + lenovo | the bcrypt hash of ntfy's fleet-publisher user |
| `homelab/ntfy-owner.yaml` | Personal + lenovo | the owner's ntfy login: password (read with the personal key), its hash and a personal access token |
| `homelab/assistant.yaml` | Personal + acer-swift | Open WebUI's OIDC client secret (Authentik's open-webui provider reads it) and session key, rendered into assistant.service's environment file by `modules/homelab/assistant-secrets.nix` |
| `homelab/brave-search.yaml` | Personal + acer-swift | the owner's Brave Search API key for the assistant's SearXNG braveapi engine (`modules/homelab/assistant-search.nix`), rendered into a root-only environment file searx-init substitutes into SearXNG's runtime settings; the owner creates it with `just rotate-secret brave-search`, and without it acer declares no braveapi engine and no secret |
| `homelab/*.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m, black-pi | GitHub access token |
| `claude/llm-cloud.yaml` | Personal | factum `dev/cloud-env.sh` cloud keys. Pi holds no provider key (llm-gateway), see `docs/pi.md` |
| `claude/oauth.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m | Claude OAuth token |
| `claude/native-otlp-auth.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m | OTLP auth |
| `claude/coordinator-login.yaml` | Personal | the coordinator agent's own Authentik login for checks; no host reads it |
| `github/bot.yaml` | Personal + lenovo, acer-swift | the GitHub bot token (#1524), encrypted ahead of its consumer: no host declares it yet |
| `github/egress.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m | the owner's GitHub token and its basic-auth form, which each slot host's proxy signs GitHub calls with (`sam.workers.ghTokenFile`, #2090), its only source: the owner creates the file, and a slot host fails its evaluation without it |
| `github/assistant-read.yaml` | Personal + acer-swift | the GitHub token for the assistant's GitHub tool server, today a copy of `github/egress.yaml`'s `token` (the owner's OAuth token, scopes gist, read:org, repo: a recorded shortcut, held to reads by the server's pinned `--read-only` arguments alone, and stale once that token is rotated), to be replaced by the owner's fine-grained read-only token (Contents, Issues, Pull requests, Metadata) (`modules/homelab/assistant-github.nix`), rendered into a root-only mcp-proxy config the unit loads as a credential; which the owner sets with `just rotate-secret github-assistant`; without the file acer declares no GitHub server |
| `claude/*.yaml` | Personal + lenovo, acer-swift | Pi's gateway key |

No user key is a recipient: acer's `lukas` key was dropped (#1514 O1), and `checks.x86_64-linux.ssh-known-hosts`
fails any recipient that is not the personal key, a fleet host key or naked-pi's (kept for its SD card). A fleet host is a recipient only of files it declares a secret from (`checks.x86_64-linux.ssh-known-hosts`); trimming a
recipient revokes nothing already in git history, only rotating the secret does.

The five login-bound values (Claude OAuth token, Cloudflare API token, the GitHub nix access token, Tailscale authkey,
Wi-Fi PSK), the assistant's read-only GitHub token (`github-assistant`) and its Brave Search API key (`brave-search`),
whose first run creates its file with `sops encrypt` under its creation rule, rotate from a phone with `ssh -t lenovo 'cd ~/nixos-config && just rotate-secret NAME'`
(`scripts/rotate-secret.py`): it prints and pages the login link to homelab-owner, reads the value hidden, sets it with
`sops set --value-file` and reads it back; then commit, deploy the file's hosts and revoke the old value. A Wi-Fi host
with no cable drops off the LAN from the router change until it reads the new PSK.

The `CLAUDE_CODE_OAUTH_TOKEN` is decrypted to `/run/secrets/claude_oauth_token` and exported in fish shell init via `modules/programs/cli/claude-code/mcp.nix`.
