# AGENTS.md

A short digest of CLAUDE.md for agents with a small context window (Pi on the local model reads this file instead of
CLAUDE.md). CLAUDE.md is the full text: grep it for a command, host or rule before guessing.

## What this is

NixOS + Home Manager for the homelab, one flake built with flake-parts. `flake.nix` imports every file under
`flake-modules/`; `modules/roles/*.nix` and `modules/home/*.nix` register themselves; a host is
`hosts/<name>/` plus its entry in `flake-modules/hosts.nix`. Host data goes through the typed `sam.profile` options,
never `specialArgs`. Layout and the profile fields: `docs/architecture.md`.

Hosts (flake attributes): `lenovo` (hostname lenovo-21CB001PMX, the control plane and deployer), `acer-swift` (the
general worker, runs the checks), `msi-ms7758` and `asus-b460m` (only in their power window, Mon-Fri ~08:30-21:00 and Sat-Sun 11:00-21:00, never
woken), `black-pi` (aarch64).

## Writing Nix

- Read `docs/nix-modules.md` before adding, enabling or simplifying a module: it is the house style.
- `homelab.*` is a homelab service capability; `sam.*` is host identity and personal-machine concern.
- A port one host serves another is a `sam.fleet.listeners` entry in `modules/core/fleet.nix`; the serving module
  reads its port from there. Firewall rules outside that fail evaluation.
- Unfree packages are opt-in by name in `allowUnfreePredicate` (`modules/core/system.nix`).
- Secrets are SOPS (`secrets/.sops.yaml`), decrypted to `/run/secrets/`. Never print one.
- No comments in new code: `comment-ban-baseline.json` caps each file's comment lines and a new file holds zero.
  The why goes in the commit message, a decision in `docs/adr/`.
- No new shell scripts; Nix units, devenv tasks or typed Python.

## Checking and shipping

- Never evaluate or build Nix on lenovo: checks run on acer. For a pushed commit:
  `just check-commit <40-hex sha> <check>...` builds `checks.x86_64-linux.<check>` there.
- `nix fmt` formats; the pre-commit and pre-push hooks run the lints, the format check and secrets-verify.
- Commits: subject up to 72 characters, a body needs a `Why:` line. Never force-push, never `--no-verify`, never `SKIP=`.
- Work on a branch from origin/main and open a PR; main moves only by a reviewed merge.
- Deploys: `just deploy HOST` from lenovo (deploy-rs). Merged is not deployed, and deployed is not live until checked
  as a user would hit it.

## More

`docs/shipping.md` (gates and shipping metrics), `docs/gate-and-deploy.md` (hooks, gates, deploys and timers), `docs/pi.md` (Pi and the llm-gateway), `docs/new-host.md`,
`docs/nspawn-workers.md`.
