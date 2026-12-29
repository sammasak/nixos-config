# 0104: Review asks one stage's question; four stages, promoted on purpose

## Status

Proposed (27 December 2026), nixos-config#2281, the owner's request: "more leanineant; 1. get it working. 2. integration
with other services. 3. quality and performance 4. code quality and maintainability. This way we can try things out
fast and get input on what we actually want to build". Nothing here binds until rule 2 of the global rules is restated
per stage and merged through today's full review. Until then every PR, this one included, merges under today's gate.

## Context

Every PR needs an independent 9/10 on its exact head, whatever it is for. On 27 December that cost 20 to 75 minutes a
round and two to four rounds on #2251, #2261 and #2019. Most findings were about scope wording, test completeness and
maintainability, not about whether the change works or is safe. The owner cannot yet say what should be built until
it runs on the homelab, so the review pays for quality on things that may be thrown away.

## Decision

Work carries one stage. The review asks that stage's question and only that one.

| Stage | Name | The review's question | Merge condition, on the exact head |
| --- | --- | --- | --- |
| 1 | working | Is it safe, and does it do its one thing? | Narrow check green; the stage floor (below) is not 4; an independent reviewer answers the safety list with its evidence; the PR body names its `Live-check:` and its `Rollback:`. |
| 2 | integration | Stage 1, and: does it keep its contracts with the services around it (sign-in, monitoring, backup, the picker)? | Stage 1, and each contract named in the PR body has a check that ran. |
| 3 | quality and performance | Stage 2, and: are the failure modes handled and the numbers real? | Stage 2, and a before and an after reading (rule 8), and a test for each thing that broke. |
| 4 | code quality and maintainability | Everything: glue, structure, docs, tests. | Today's rule 2 unchanged. |

**The safety list** (stage 1, and so every stage). A bare "yes" is not an answer: each line carries what the reviewer
ran on the head and what it printed, an empty result quoted as empty. One "no", or one line without its evidence, is a
grade under 9.

1. No secret, token or key is printed, committed or sent: the fixed search of the diff for secret reads, and its output.
2. No persistent state is deleted, migrated or made unreadable, and nothing is killed that should be paused: the fixed
   search for state paths, and every piece of state the diff creates, named.
3. No permission, sign-in, edge, firewall or DNS control is weakened or bypassed: the fixed search for those options.
4. `Rollback:` is quoted, and holds: one `git revert` and one deploy undo the change, given the state named in line 2.
5. No test or assertion is loosened without the code change it follows.
6. It does its one thing: the narrow check or the named command, run on the head, and its result.

The three searches are fixed text in the review prompt, so a third party can rerun them.

**The grade keeps its grammar.** `Grade: N/10 (head <sha>)` and `Evidence:` stay, so the picker's regex still matches.
The reviewer adds one line, `Stage: N`, and a grade counts only at the stage it names: the exporter and prove-pr must
read that line before this binds, or a stage 1 nine would pass for a stage 4 nine. At stages 1 to 3 a grade under 9
names a line of the safety list or a failed merge condition of that stage. Any other finding becomes one follow-up
issue labelled with the next stage and does not lower the grade. One round is the default at stages 1 and 2.

**Never relaxed: the stage floor.** A program, not the reviewer, reads the changed paths: prove-pr prints
`stage-floor: 4` and the coordinator's merge comment quotes the line. The floor is 4, today's full review, whatever
the label says, when a changed file is one of:

- the picker's `PROTECTED` paths (pkgs/factory-pick/factory_pick.py): rule, skill and agent files, `secrets/`, hooks,
  the ratchet and its allow files, the flake inputs, the factory's own programs and their tests, the worker and core
  modules;
- a second list beside it for what `PROTECTED` misses: the edge, sign-in and access modules (modules/homelab/edge.nix,
  the Authentik modules and their blueprints, modules/homelab/access), DNS, the tailnet and certificates
  (modules/homelab/adguardhome.nix, modules/homelab/tailscale.nix, modules/homelab/acme.nix), ntfy and paging
  (modules/homelab/ntfy.nix, modules/homelab/failure-pages.nix, modules/homelab/monitoring/alertmanager.nix), state and
  backup (modules/homelab/postgresql.nix, modules/homelab/sqlite-backup.nix, the disko modules), deploy
  (modules/homelab/deploy-units.nix, flake-modules/hosts.nix, flake-modules/deploy.nix, the deploy-rs patch),
  modules/roles, scripts/rotate-secret.py and the Justfile;
- what holds the gate itself: a deleted test or check, a check module under flake-modules, an allow file or baseline,
  statix.toml, .gitattributes and devenv.nix.

A PR may add a test, or edit one in the same diff as the code it tests, at any stage: about 86 of the last 100 merged
PRs touch a test or check, so holding every such edit at stage 4 would leave nothing to stage. What a path cannot say
(state deleted by a file outside the lists, an assertion loosened) is lines 2 and 5 of the safety list, and the
coordinator decides when the reviewer is in doubt. Stage 1 also excludes a diff that writes a database row, adds or
renames a state directory or changes a sops file, because a revert does not undo those.

The rules that are not about review do not move at any stage: secrets (1), the merge path's no force-push and no hook
bypass (2), owner-only actions (3), no data loss (4), the power window (5), live means an end-to-end check (6), the
work-in-progress limit (7), and the push checks (9). Stage 1 makes no performance claim (8).

**How a stage is recorded.** One `stage:N` label on the issue, set at triage by the owner, the coordinator or the
picker; the PR carries the same label. No label, two labels, or a PR whose label is lower than its issue's, reads as
stage 4. A slot can add a label today (pkgs/exec-pool-push-filter/push_filter.py refuses only the authorizing labels
and `agent:`), so `stage:` joins the refused prefixes before this binds. `mergeable` in
pkgs/factory-machine/table.json gains the stage as a guard on the existing `grade` rows; there is no second machine.

**How a stage is promoted.** Only on purpose: the owner or the coordinator opens one promotion issue for the thing,
labelled with the next stage, listing the follow-up issues that stage must close; its review answers the safety list
again on the merged code. Nothing is promoted by age or by default, and a thing may stay at stage 1 or 2 while the
owner decides what to build. A stage is never lowered on an open PR to get it merged.

## Consequence

- Stage 1 is not "no review": the reviewer is still independent, still on the exact head, and each answer carries a
  command anyone can rerun. What goes is the grade on style, scope wording and test completeness.
- What catches a rubber stamp: a `Live: FAIL` or a revert of a stage 1 PR, and a safety answer that changes at
  promotion, are counted by the exporter against the reviewing slot and model.
- A stage 1 change that reads `Live: FAIL`, or has no live reading inside the `merged_not_live` limit, is fixed by one
  small PR inside that limit or else reverted. For a host with a power window the clock starts at its next window. A
  change no host reads has only the narrow check as its proof. The revert takes today's gate like any PR; whether a
  clean revert may merge on the narrow check alone is a question for the rule 2 text, not decided here.
- Stage 1 shortens review, not deploy: rule 7 still allows two unread host changes, so time from open to merge should
  fall and time from merge to live should not.
- Debt is visible instead of blocking: follow-up issues by stage, and the count and age of things at stages 1 and 2
  as a reading beside `factory_state_items`. Debt that is never paid on a thing the owner drops is the intent.
- The metric, by stage, against the 27 December baseline (about 1.9 grades per merged PR, half with more than one):
  time from PR open to merge, review rounds per PR, and live regressions per merged PR. More live regressions at
  stage 1 than the baseline's rate at stage 4 is the reading that says the safety list is too thin.
- Follow-ups: the table and exporter slice (the guard, `Stage:` read by the exporter and prove-pr, the stage floor),
  the push filter's refused prefix, the review prompt in sammasak/skills (factory-loop, with the three searches), and
  the rule 2 text per stage, drafted as a PR in the skills repository and merged only through the full review.
