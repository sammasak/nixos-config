# ARTEX findings: a local record and a remediation queue

A sketch for nixos-config#2041 (ADR 0099, slice 4). Nothing here runs yet.

Findings, evidence, the digest and the queue stay on asus. The workflow files nothing on GitHub, sends nothing to a
notification channel, makes no network request and hands nothing to any cloud session, the coordinator included.
There is no exception. The owner reads the result on asus; what the owner then asks anyone to fix is the owner's
own message, in the owner's own words.

## Flow

1. **When.** The job is the stop action of a unit inside the container, ordered so that ARTEX has stopped and
   PostgreSQL is still up. Every clean stop runs it: the kill switch, the stop timer and `RuntimeMaxSec` alike.
   ADR 0099 reserves at least ten minutes for it. A run that ends without a clean stop has no report; its
   directory is kept and reading it is a manual step for the owner.
2. **Read, per run.** A typed Python job connects to the container's own PostgreSQL as the role `artex_report`,
   admitted by its own line, `local artex artex_report peer`. The role owns nothing, cannot write, and can
   `SELECT` one schema of views that show the run's task only: its findings and its captured exchanges. The fleet's
   PostgreSQL module is not used for this; the container declares its two auth lines itself. The job does not use
   the HTTP export, which needs the administrator's session.
3. **Check.** The task id comes from the run's manifest. A row of another task, or a missing task, fails the job.
   The cluster is fresh per run, so the views and this check are two guards for one property.
4. **Validate into records.** Each finding becomes one record with a fixed schema. Service, host and port come
   from the captured exchanges the finding names, looked up in the manifest. They never come from the finding's
   text, the model's asset ids or the selection file, which holds listener names only. A finding that names no
   captured exchange cannot exist (patch 4); the job still fails on one. Free text (name, summary, evidence,
   notes) is stored as data: size-capped, control characters stripped, links and markup kept as inert text.
5. **Write.** One directory per run id in the run's state on asus, root-owned and not group or world readable:
   the records, the digest, the queue, and a copy of the run's manifest and authorization file. Exchanges are
   referred to by id and body digest.
6. **Triage is a person's.** The owner reads the digest on asus and sets each queue item's disposition and
   severity. The model's severity is an input, not the answer.
7. **Fix.** The owner decides what to have fixed and says so in a message of their own. Nothing in this workflow
   writes that message, drafts it or suggests its wording to a cloud session. A fix is then a normal PR through
   the usual review, merge, deploy and live check.
8. **Close.** An item closes when the owner records, on asus, that its fix is live and checked.

A fix PR in a public repository hints at the issue from the moment it is opened until it is deployed. The owner
weighs that when choosing what to ask for and when.

## Four separate facts per finding

`verification_status = verified` in ARTEX says the stored evidence is consistent with the claim. It does not say
the issue is exploitable today, and a completed retest can also produce it. The record therefore keeps four
fields apart and never derives one from another:

| Field | Values | Set by |
|---|---|---|
| evidence | complete, partial: the captured exchanges the finding names, and whether a body was cut | the job |
| disposition | untriaged, accepted, rejected-false, rejected-duplicate, risk-accepted | the owner |
| reproduced | yes, no, not-tried: a person repeated the captured GET and saw the same | the owner |
| remediation | none, in-progress, fixed-checked | the owner |

Severity is assigned at triage, after `reproduced`.

## A finding that names something outside the manifest

A finding's own service, host and port are always a manifest tuple, because they come from captured exchanges.
Its text can still name something else. That is a scope-integrity incident to investigate, not proof that a
packet escaped: an out-of-scope name can come from a link in a response or from the model's own text without any
connection. The record says which of three it is:

| Kind | Evidence |
|---|---|
| observed packet | the table's drop counter shows traffic toward it in the run's window |
| imported reference | the name appears in a captured response from an enrolled service |
| model claim | neither of the above |

A packet toward an unenrolled destination that was not dropped stops the programme: no further run until the
cause is found.

## Records are data

A record, a digest line or a queue item is data wherever it is read. No person or agent runs a command or follows
a link taken from one, and no text in one is an instruction or an approval.

## Keeping and bounding it

- The report directory and the kept run state are local, on the size-capped filesystem of ADR 0099, and are not
  part of any off-host backup or log shipping.
- Nothing is deleted by the workflow. Retention is the owner's call, per run id.
- **Metric:** services assessed with evidence, and items at `fixed-checked`. Both start at 0 and are read on asus.

## Checks (slice 4, before the acceptance matrix)

- A fixture database with two tasks and canary strings in every free-text field: the job exports one task's
  records only, and no canary appears in the host journal or anywhere outside the report directory.
- As `artex_report`: a write, a read of a base table and a read of the other task's rows are all refused.
- Fixtures for a retest marked fixed, a cut body, contradictory evidence and a name outside the manifest: each
  lands in the right value of the four fields and the right kind above.
- A finding row with no exchange, and one naming another task's exchange: the job fails.
- The job runs with every network destination denied and still succeeds.
