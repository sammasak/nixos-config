# 0020: Guest builds are killed before sessions

**Context.** At the pool limit the kernel kills the largest process in the slice: a gate's builds run as many
mid-sized processes, an agent as one big one.

**Decision.** The guest's nix-daemon has OOMScoreAdjust 500, inherited by every build, so builds go before a session
(0) unless the session outgrows them by half the pool. Not 1000: a runaway in a session would then take every
neighbour's builds first.

**Consequence.** An agent survives a memory squeeze its builds caused.
