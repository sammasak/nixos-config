# 0018: The host re-roots guests' devenv roots

**Context.** The host's daemon registers an environment's devenv roots under the guest's path, which dangles on the
host, so the host's collection would delete every environment's built shells.

**Decision.** A timer re-roots them, and parked or docked sessions' roots, on the host before each collection and
between scheduled runs, as the daemon also collects on its own when min-free is set.

**Consequence.** Built shells survive garbage collection; a manual collection between timer runs can still take new
ones.
