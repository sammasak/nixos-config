# 0076: A configuration that borrows a window host's name may turn its power units off

## Context

The VM tests borrow msi's name and must still build, and the power behaviours follow from the fleet fact for that
name.

## Decision

sam.powerSchedule.poweroff.enable and quiet.enable default from the fleet fact and may be set off. Turning poweroff
off for a host with a power window gives an evaluation warning, not an assertion, naming the VM-test case as the only
reason.

## Consequence

VM tests build without powering themselves off; a real host that does it is warned at every evaluation.
