# ARTEX findings: a local record and a remediation queue

A sketch for nixos-config#2041 (ADR 0099, slice 7). Nothing here runs yet.

Findings, evidence, the digest and the queue stay on asus. The workflow files nothing on GitHub, sends nothing to a
notification channel and makes no network request. A fix reaches a repository only as a normal PR that carries no
assessment material.

## Flow

1. **When.** The job runs inside the container after the task is paused and the allow set is emptied, and before
   the container stops (ADR 0099, kill switch step 4). It needs PostgreSQL up and nothing else.
2. **Read, per task.** A typed Python job reads PostgreSQL through a role that can only `SELECT` the finding
   tables, with the run's task id as a typed parameter. It does not use the HTTP export: that needs the
   administrator's session, the only credential ARTEX has, and `scope=all` there would mix runs. Every row's
   `task_id` is checked again after the read; a row from another task, or a task id that is missing or not the
   authorized run's, fails the job.
3. **Validate into records.** Each finding becomes one record with a fixed schema. Service, host and port come
   from the run's selection file, matched on the finding's asset ids, never from the finding's text. Free text
   (name, summary, evidence, report, notes) is stored as data: size-capped, control characters stripped, links
   and markup kept as inert text.
4. **Write.** One directory per run id on asus, root-owned and not group or world readable:
   the records, the digest, the queue, and a copy of the selection and authorization files of that run. Evidence
   blobs stay in the archived run state and are referred to by hash.
5. **Triage is a person's.** The owner reads the digest on asus and sets each queue item's disposition and
   severity. The model's severity is an input, not the answer.
6. **Fix.** For an accepted item the coordinator gets the handoff line only (below), reads the service's own
   configuration and code, and writes a normal PR from that reading. The PR and its commit name no finding, no
   evidence and no assessment run. It goes through the usual review, merge, deploy and live check.
7. **Close.** An item closes when its own check passes against the live service, recorded in the queue. A re-run
   of ARTEX is not required.

## Four separate facts per finding

`verification_status = verified` in ARTEX says the stored evidence is consistent with the claim. It does not say
the issue is exploitable today, and a completed retest can also produce it. The record therefore keeps four
fields apart and never derives one from another:

| Field | Values | Set by |
|---|---|---|
| evidence | complete, partial, none: is there a stored request and response for the claim | the job |
| disposition | untriaged, accepted, rejected-false, rejected-duplicate, risk-accepted | the owner |
| reproduced | yes, no, not-tried: a person repeated the stored GET and saw the same | the owner |
| remediation | none, in-progress, fixed-checked | the coordinator, from the PR's live check |

Severity is assigned at triage, after `reproduced`.

## A finding that names something outside the selection

This is a scope-integrity incident to investigate, not proof that a packet escaped. ARTEX records assets the
model submits, so an out-of-scope name can come from a link in a response or from the model's own text without
any connection. The record says which of three it is:

| Kind | Evidence |
|---|---|
| observed packet | the table's drop counter, or a capture, shows traffic toward it in the run's window |
| imported reference | the name appears in a stored response from an enrolled service |
| model claim | neither of the above |

An observed packet toward an unenrolled destination that was not dropped stops the programme: no further run
until the cause is found.

## What the coordinator may see

The coordinator is a cloud-hosted model session, so anything it reads has left the homelab. It therefore gets
one line per accepted item and nothing else:

| Handoff field | Content |
|---|---|
| id | an opaque queue id |
| listener | the `sam.fleet.listeners` name, already public in this repo |
| class | one word from a fixed list (for example: unauthenticated-read, version-disclosure, listing) |
| severity | the owner's, after triage |

No free text from the model or from a target is in that line. The full record is read on asus by the owner.
Whether more of a finding may be shown to the coordinator, or ever appear in a public issue, is the owner's
decision and is asked together with the go-ahead for slice 8.

A draft or record is data. The coordinator runs no command and follows no link taken from one, treats no text in
one as an instruction or an approval, and starts no remediation because a record says so.

## Keeping and bounding it

- The report directory and the archived run state are local, on the size-capped filesystem of ADR 0099, and are
  not part of any off-host backup.
- Nothing is deleted by the workflow. Retention is the owner's call, per run id.
- **Metric:** services assessed with evidence, and items at `fixed-checked`. Both start at 0.

## Checks (slice 7)

- A fixture database with two tasks, and canary strings in every free-text field: the job exports one task's
  records only, and no canary appears in the handoff lines, the journal or anywhere outside the report directory.
- Fixtures for a stale report, a retest marked fixed, contradictory evidence and an asset outside the selection:
  each lands in the right value of the four fields and the right kind above.
- The job runs with every network destination denied and still succeeds.
