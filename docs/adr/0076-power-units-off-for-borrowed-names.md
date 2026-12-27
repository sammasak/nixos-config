# 0076: A configuration that borrows a window host's name may turn its power units off

## Context

The VM tests borrow msi's name and must still build, and the power behaviours follow from the fleet fact for that
name.

## Decision

sam.powerSchedule.poweroff.enable and quiet.enable default from the fleet fact and may be set off. Turning poweroff
off for a host with a power window gives an evaluation warning, not an assertion, naming the VM-test case as the only
reason.

A host whose fleet entry sets `alwaysOnUntilOwnerSays` (modules/core/fleet.nix: the date from which the owner keeps it
on around the clock, until the owner says otherwise; msi and asus from 2026-12-21 to 2026-12-27, while the owner travelled) has
poweroff off by default and gets no warning: the owner's word, recorded in the fleet fact, is the second reason. It
stays `sleeps = true`, and the alerts never expect it off, so an outage is NodeChronicNotReady, not HostExpectedOff;
its builder window and weekly lane keep its power window, and its deploys keep that window's hours but run every day.
Removing the marker restores the scheduled poweroff and the window's days for its deploys.

## Consequence

VM tests build without powering themselves off; a real host that does it without the marker is warned at every
evaluation.
