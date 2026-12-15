# Goals

Three goals, set 10 Dec 2026 (decision record in
[#1195](https://github.com/sammasak/nixos-config/issues/1195)). The homelab is for services the owner uses, plus
Paddock. The platform is the means. Status is read live from gh and the hosts; the dated tables below are snapshots, and live readings are recorded on
[#1195](https://github.com/sammasak/nixos-config/issues/1195). [vision.md](vision.md)
holds the direction.

## The three goals

| Goal | Met when (live reading) | Reading today |
|---|---|---|
| 1. A boring, current fleet | Every host on main within a day, a fresh nixpkgs pin, services up, DNS never down, one proven restore. | Not yet read. |
| 2. Paddock | Real use on asus, plus one change ready to file upstream. The filing itself stays held. | Not yet read. |
| 3. A fast, small delivery path, as clean Nix | Merge to live on acer under 30 minutes, push under 1 minute, a credential-free sandbox for unattended sessions. | Push: 37 s from lenovo on 10 Dec (commit-message check, full QA hook, no-force guard; no evaluation of hosts). Merge to live: not yet read. |

Goal 3 is reached by deleting. It is the one place platform work gets time.

## Operating model

- Work in progress is the count of merged host-changing PRs with no live reading on their host. Limit 2 by day, 1 at
  night. Text-only PRs count zero.
- After each host-changing merge, deploy acer alone and read it live. Other hosts follow one at a time.
- A performance change names its live before-reading first.
- No new pool or platform features. Delete, or use standard Nix pieces.
- A review is by a non-author on the exact head: Fable grade 8.5 or more, then an Evidence line with one command run
  on that head and its result. At most two rounds; after that, findings not about secrets, exposure, permissions or
  data become follow-up issues.

## Next 24 hours, in order

Status as of 15 Dec 15:22, from the
[#1195 checkpoints](https://github.com/sammasak/nixos-config/issues/1195#issuecomment-7738124498) of that day.

Live outcomes. The daily deploy runs once a day and ran at 08:50 (#1476). The Paddock A/B retained the stable arm
(#1483): the Nail-Qwen4 B arm took 808 s against 794 s on the five-rung ladder at 5/5 and MemAvailable fell to 5.86
GiB, under the 6 GiB floor, and its rollback (#1503) is live. The paddock stack (paddock#44, #59, #66) is 9/10 on
each exact head; paddock#66's GPU gate passed in a four-minute Paddock window and Paddock is back with healthz 200.
herman#14 is at its decision boundary after herman#96, #97 and #98 merged. The triage sweep closed or re-scoped
issues across the repos, from 84 open issues to 70.

The queue, in order. First, herman#99: its one-string fix after the 8/10 review, then a re-review. Second, the
paddock ptxas runs and the refreshed paddock#32 and #33 tables, which complete the paddock#65 evidence for the
owner. Third, the #1483 follow-ups: a cross-arm mode for `perf:compare` and a MemAvailable window in
`docs/paddock-ab.md`. Fourth, #879, where Loki refuses pushes from the records and usage units on acer. Fifth, #1316
and #1220, the shared cache substitution for black-pi that has never been read live. Then llm-gateway#69, a review
of skills PR #211, skills#202, herman#85 and herman#21, and the readings that close devenv-platform#155 and #129.
herman#15 slice 1 is in progress on msi.

Held for the owner: the paddock upstream submission (paddock#65), skills#228, herman#3, the herman v0.2.0 smoke and
tag, and #474 (naked-pi). The styrka, utkik, bitnet-rs and karta pins stay held. Passive readings: the next
scheduled gate run for #825, #601 after uptime, PaddockDecodeSlow arming after 24 stable windows, and the 23:00
retro.

The plan record is [#1195](https://github.com/sammasak/nixos-config/issues/1195).
