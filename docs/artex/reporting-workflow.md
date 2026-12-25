# ARTEX findings to tickets

A sketch for nixos-config#2041 (ADR 0099, slice 7). Nothing here runs yet.

## Flow

1. **Export.** After a run, on asus, the reporting job (typed Python, a systemd oneshot) calls
   `GET /api/exploration/findings/export?scope=all&format=json` on loopback, logged in with the UI password
   from a sops-nix secret. The answer is a JSON array; the job stores it unchanged under the unit's state
   directory, one directory per run date, beside the scope file and the task id of that run. Nothing leaves asus
   in this step.
2. **Classify.** Each finding gets one of four outcomes, from fields ARTEX already sets:

   | Outcome | Rule |
   |---|---|
   | actionable | an enrolled asset, `verification_status` `verified`, at least one bound request and response |
   | needs a look | an enrolled asset, not verified or no bound traffic |
   | false | `verification_status` `false_positive`, or the captured request does not reproduce the claim |
   | out of scope | no asset of the finding is in the scope file of that run |

   Out of scope should be empty: one entry there means the egress table or the gate let something through, and
   that is itself a ticket in nixos-config.
3. **Digest.** One Markdown file per run: the run's window, scope, budgets used, the counts per outcome and
   severity, then one line per finding (id, severity, service, host, name, outcome). It leads with what is
   actionable.
4. **Drafts.** For each actionable finding the job writes an issue draft; it does not file it. The coordinator
   reads the draft, checks the evidence for a secret of ours, and files it with `gh` in the `owner_repo` of the
   asset (asus has no GitHub login, and a draft is evidence, not authority).
5. **Fix.** The ticket runs the normal path: dedupe, implementation, independent review, merge, deploy, live
   acceptance. It closes when its own check passes against the live service: the captured request no longer
   produces the captured response. A re-run of ARTEX is not required to close it.
6. **Close the rest.** A false or out-of-scope finding is marked so in ARTEX and listed in the digest with the
   reason. No ticket is opened for it.

## Field mapping

| Ticket | From the export |
|---|---|
| title | `[artex] <severity>: <name> on <service>` |
| severity | `severity` (critical, high, medium, low), unchanged |
| service, host | the scope entry matched by `assets[].label` |
| evidence | `evidence`, plus each `traffic_bindings` entry with role `proof`: method, URL, status, body hashes |
| what was claimed | `summary`, and `confidence_rationale` when present |
| proposed fix | written by the coordinator, not taken from the model |
| check | the one command that shows the issue gone |
| provenance | run date, ARTEX task id, finding id, the fork's rev, the model id |

## Rules

- **Dedupe key:** service, `vulnclass` and the normalized URL of the proof request. A finding whose key matches
  an open ticket adds a comment to it; one that matches a closed ticket reopens it as a regression.
- **Secrets:** the export blanks snapshot headers and does not blank bodies. A draft with a cookie, token or key
  of ours is redacted before filing, and the secret is rotated as its own ticket. Evidence goes to private
  repositories only.
- **Nothing is trusted because the model said it.** Severity may be lowered or raised at triage, with the
  reason on the ticket.
- **Metric:** services assessed with evidence, and findings closed by a passing check. Both start at 0.
