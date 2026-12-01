# 0034: A run whose runner died goes to review

## Context

The runner holds a lease on its claimed attempt while the helper runs.

## Decision

The runner renews the lease every 10 s, and it lasts 300 s, so a run may outlast it. A runner that dies sends its
running attempt to review that long after its last renewal. A run's output stays on the host for 30 days for that
review; nothing else reads it once the attempt is settled.

## Consequence

No attempt runs twice unseen; one whose runner died waits for a person.
