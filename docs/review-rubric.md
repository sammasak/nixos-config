# Review rubric

The rubric a pull request's independent reviewer grades a diff on: the pool's review-only task
(`pkgs/exec-pool/src/ship/grade.rs` writes its prompt and parses its reply) and any reviewer a brief hands it to.
Its caps are the ones the reviews of 30 Nov 2026 applied; grading the diff only is the owner's instrument fix of
30 Nov, 15:45 CET (`docs/modernization.md`, "Unit to done").

## What is graded

The diff against its base, not the whole units it touches: `git diff origin/<base>...HEAD`. A reviewer reads around a
hunk only to judge it. A unit's own grade comes only from a whole-unit regrade on main.

## Scale

Each criterion, and the overall grade, is an integer from 0 to 10. 9 or more means approve unchanged, 8 sound with
findings worth a follow-up, 7 or less a defect the diff should not ship with or an anchor below that caps it there.

A pull request passes at an overall 9 or more with every criterion at 8 or more, on the exact head graded. The
overall is the reviewer's own and is never above what the findings justify.

## The five criteria

1. **correctness**: the change does what its task says, on every input it accepts, and fails safely on the rest:
   error, rollback and retry paths, privilege, PATH and secrets, every sibling call site.
2. **readability**: names, structure and docs say what the code does now; no essay, history or ticket comments.
3. **simplicity**: the least code and the fewest moving parts that do the job; no duplicated block, no layer or
   option the change does not need.
4. **reusability**: values another module owns are read from it, not repeated; a capability is behind an option.
5. **maintainability**: a check fails when the behaviour breaks; no hand-kept copy that must match another file;
   docs, trackers and inventory rows that name the change are current.

## Anchors

A listed defect caps its criterion: a reviewer may grade lower, never higher. Each score below 9 names the anchor
or finding that set it.

| defect | criterion | cap |
|---|---|---|
| a secret exposed past its consumer | correctness | 5 |
| a path that deletes good state (a backup rotated away, an unowned `rm -rf`) | correctness | 6 |
| essay, history or ticket-number comments | readability | 7, one lower for a wrong comment |
| a duplicated block | simplicity | 7 |
| a port or host name another module owns, as a literal | reusability | 7 |
| no enable option: on by import | reusability | 7 |
| regex scraping, or a hand-kept list that must match another file | maintainability | 6 |
| no check fails when the unit's behaviour breaks | maintainability | 7 |
| a stale or missing inventory row | maintainability | 8 |

## Findings

Every finding goes in the round that could see it; a later round does not raise one an earlier round could have.
Each is BLOCKING (unsafe, wrong, or does not do what the task says) or NON-BLOCKING, with its `file:line` and the
criterion and anchor it applies. From round 2 on, the previous round's findings are checked first: fixed, answered,
or still open.

## Docs-only diffs

An accuracy review, still on the five criteria: each fact the diff states (paths, names, commands, numbers) holds in
the tree at the head, the text agrees with itself and with the documents it touches, and it has no em dash.

## Reply

```
Grade: N/10 (head <40 hex>)
correctness: N
readability: N
simplicity: N
reusability: N
maintainability: N
BLOCKING:
- ...
NON-BLOCKING:
- ...
-- pool reviewer
```

At most 12 KiB, `- none` under an empty list. A reply without the last line, with two Grade lines, a head other than
the one asked for, a criterion missing, repeated or outside 0 to 10, or without a `BLOCKING:` line followed by a
`NON-BLOCKING:` line is void: the shipper takes no verdict from it.
