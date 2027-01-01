# Factory: working state and shortcuts

The owner's goal (26 Dec 2026): a dark factory in a working state, with its shortcuts written down, optimised as far
as it goes. This page says what "working" means in numbers and lists every shortcut the factory runs on, so a shortcut
is a known choice and not a surprise. Add a row when you take one; delete the row when it is gone.

## Working state

The factory works when all of these hold for 24 hours. Read them from `/var/lib/factory-outcomes/factory.prom` on
lenovo or the **Dark factory** dashboard.

| Number | Working | Reading on 26 Dec, 23:10 CET |
| --- | --- | --- |
| Slots the picker serves | every dev slot on acer and msi (4) | 2, acer only |
| Oldest ready issue | under 2 h | 6.9 h |
| Oldest PR waiting for review | under 2 h | 7.6 h |
| Oldest mergeable PR | under 1 h | 8.2 h |
| Merged but not live | 0 to 2 | 0 |
| PRs verified live per 24 h | 40 or more | 35 |
| nixos-config merges with no coordinator | most of them | 0 |
| Scheduled gate on main | green | red (2 checks) |
| Picker tick | under 60 s, none past its 150 s deadline | every tick past the deadline, 22:58 to 23:13 |
| Kernel OOM kills per host per 24 h | 0 | acer 17 |

## Shortcuts in use

| Shortcut | Why | What it costs | Ends when |
| --- | --- | --- | --- |
| The host user on msi and asus has a hand-made `gh` login, the same token as lenovo and `secrets/github/egress.yaml`. | Owner decision, 26 Dec: every owned host has working GitHub access. | ADR 0001 says the host user holds no gh config; that line no longer describes the hosts. One token is shared, so `gh auth logout` on any host revokes it everywhere (it happened once, #2192). | Stays. Never run `gh auth logout`; delete `~/.config/gh` to drop a login. |
| A PR graded 9/10 on its exact head merges while behind main, when the commits main gained touch none of its files. The merge comment names the `git diff --stat` that shows it. | Every merge moves main, so "head contains main" made each merge un-merge the others (mergeable PRs waited 8 h). | Two red mains on 26 Dec (#2112, #2109) from merges where the files did overlap in effect. | #2210 (the picker merges on a 9 and a PR-plus-main proof) is live. |
| Push and merge run the path-selected narrow check only. | The full gate takes about 55 minutes. | Four real check failures reached main on 26 Dec and showed only in the scheduled gate (#2212). | Stays; the scheduled gate is the backstop. Fix a red gate before other work. |
| The picker serves acer's dev slots, msi's inside its window and asus's dev1 alone inside its window. | asus carries Paddock: its dev2 stays off the picker so one slot shares the 4 GiB `environments.slice` (#2208), its dev1 takes `light-review` alone under its 2G cap (#2624), and no dev guest holds a GPU device. | 5 of 6 slots, 3 of them only by day. | Stays while Paddock pins asus's RAM. |
| Driver panes (review wave, conflicts, fixers) run on lenovo. | lenovo has the coordinator's login and no power window. | A pane that runs tests on lenovo starves the picker and the exporter (load 26 on 26 Dec, #2216). | Stays, with the rule: lenovo is for git, gh and editing; tests and builds go to msi or acer. #2216 gives the picker priority. |
| The coordinator posts `Live: PASS` markers by hand after reading a deploy. | Deploy records say `live=none`: PRs carry no live-check line. | A merge counts as live only when the coordinator remembers the marker. | PRs carry a live check the deploy runs. |
| Scheduled deploys run Monday to Friday. | Written before the owner travelled. | A weekend merge waits for a hand deploy. | The daily-timer PR from the 26 Dec fix workflow merges. |
| The scheduled gate runs on acer next to the slots and the edge. | acer is always on. | One heavy check was killed at its memory cap while slots built (#2212). | Slot containers get their own memory cap (26 Dec fix workflow), or the gate moves to msi. |

## How to use this page

- Taking a shortcut: do it, add the row, link the issue that removes it if one is planned.
- A shortcut with "Stays" is a decision, not a debt. Do not open work to remove it.
- When a number in the first table changes by a fix, put the new reading in the PR that made it.
