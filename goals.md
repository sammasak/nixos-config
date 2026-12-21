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

Status as of 18 Dec 12:55, from the
[#1195 checkpoints](https://github.com/sammasak/nixos-config/issues/1195#issuecomment-7838931250) of that day and the
[17 Dec retro](https://github.com/sammasak/nixos-config/issues/1195#issuecomment-7822864395).

Live outcomes. All five hosts run main b706138a or later on nixpkgs 2026-12-15 (kernel 7.3.9, systemd 262) with 0
failed units, and the backlog is read on each, so the retro's two work-in-progress rows are clear. msi and asus woke
by timer at 08:30 (#1587). acer's 08:50 unit run was ok in 89 s with heavy_builds=0 (#1651, #1648). lenovo deploys
through its own unit and writes a deploy record (#1657), so HostBehindMain cleared. #1659 to #1662 are live. Root
disk reads lenovo 37 %, acer 22 %, black-pi 62 %, msi 72 % and asus 76 %. The weekly nixpkgs flow has slices 1, 2,
3, 5, 6 and 7a merged, but slice 1 has not yet passed a live run. The Paddock stack L0 to L6 is done at 9c24a89e.

The queue, in order. First, main's gate is red at dc5c9dd8 (`build-bounds-lenovo`, `grafana-dashboards`); dev1's
fix on pool/fix-gate-red-1218 blocks the Paddock deploy. Second, the weekly flow in its current shape: dev2's bounded
eval, the flake-archive step and heavy_builds=unknown, accepted live in msi's window. Fable's one-evaluator shape
([design](https://github.com/sammasak/nixos-config/issues/1195#issuecomment-7838865399)) stays a follow-up option.
Third, Paddock D on asus once main is green: reconcile the pack (k7kcx0pa against the tested 1y5n1di8) on
paddock/pin-9c24a89, then a window with mix.py, the asus OOM history and a baseline compare. Fourth, herman#15
criterion 2, the organizer warning, pushed before msi's 20:45. Fifth, #807: the Pi ticket's fix merged as #1665;
its provider, model and tokens go on #807. Then #1316's in-window prebuild for asus and black-pi (the 03:20 gate spent 5.5 h building asus's CUDA
closure on acer), an issue for the unwired kv_pages gauges, #1658, #1638's push-eval comparison and the paddock PR
from pool/prefix-80k-miss.

Held for the owner: the two stale Cloudflare _acme-challenge TXT records, the GDN upstream submission, the
factory-loop proposal, #1524 and the GPU 130 W cap. Passive readings: acer's 21:00 close unit ending clean, slice
6's idle-only reboot units, the first unattended weekly lane run on Monday 21 Dec 11:00, and the nightly retro.

The plan record is [#1195](https://github.com/sammasak/nixos-config/issues/1195).
