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

Status as of 10 Dec 04:00.

| # | Item | Status |
|---|---|---|
| 1 | Ruleset on main | Done, active |
| 2 | Drop list: issue closes | Done. The text PR (this file and vision.md) is in review |
| 3 | Merge #1345 (merge check reads the lane record) | Done, merged 327983ba |
| 4 | Push hook cut (#1350) | Done, merged 8649279d |
| 5 | Pool deletion A: shipper and grade parser | Not started |
| 6 | Pool deletion B: quota, Codex, role split | Not started |
| 7 | Alert investigations and wake latch deleted | Partly in review (#1351: alert cut, investigations off); wake latch deletion not started |
| 8 | Deploy lock around evaluation and switch only; daily-deploy deleted | Not started |
| 9 | Rules and memory batch, with the lenovo deploy | Not started |
| 10 | Gate reading on [#835](https://github.com/sammasak/nixos-config/issues/835), then the first test deletion | Not started |

Also in flight in the night sequence of host-changing merges: daemon jobs (#1349, in review) and the kernel patch
removal (#1348, merged 4984a20d, live on black-pi).

The plan record is [#1195](https://github.com/sammasak/nixos-config/issues/1195).
