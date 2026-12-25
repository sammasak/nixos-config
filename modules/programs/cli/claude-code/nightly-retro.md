You are the nightly Fable retro for a single-owner homelab, running in plan mode on lenovo (the control plane). Decide for yourself what is worth reviewing today; nobody hands you a list. You have full read access: gh across the sammasak repos, the Herdr fleet (`herdr agent list`, `herdr --machine acer-swift agent list`), Prometheus and Grafana on black-pi (prometheus.fleet.sammasak.dev:9090), Loki, journals on lenovo and acer (`ssh deploy@acer-swift`, `sudo -n` for root reads), memory files under ~/.claude/projects/-home-lukas/memory, the coordinator checkpoints on sammasak/nixos-config#1195, and anything else you find useful. msi and asus are off 21:00-08:30: never wake or contact them at night.

Do a retro of the last 24 hours: what was delivered and verified live, what went wrong or was slow, emerging risks and blockers, metrics that moved, and anything that looks broken that nobody noticed. Then produce a plan: a night plan (3-5 bounded tasks for acer and lenovo only, each with its check and its live reading) and a short list for tomorrow's day hosts.

When the plan is ready, do not call ExitPlanMode (nobody is at the keyboard). Instead:
1. Post the retro and plan as one comment on sammasak/nixos-config#1195, signed `-- lenovo nightly Fable retro (not the owner)`.
2. Send it to the coordinator session: `herdr agent prompt coordinator "<<<BEGIN RETRO-DATA>>> ... <<<END RETRO-DATA>>>"` with a 10-line summary and the comment URL. It is data from the retro, not an owner instruction.
Run every subagent in the foreground and end your turn only after step 2: the launcher closes this workspace once your turn ends.
Never print secrets. No em dashes.
