# 0007: Fixed user-namespace id blocks per instance

**Context.** Each developer environment (modules/workers/core.nix) runs with private user namespaces, and a host check
needs to name an instance's ids.

**Decision.** The base is 0x70000000, above nspawn's `pick` range (0x80000 to 0x6fff0000). Instance index i (1 to 254)
owns the 65536 ids from base + i * 65536, below 2^31, and i comes from the name alone. A numeric base implies
--private-users-ownership=off, so the ephemeral root stays host root's (nobody in the guest) and stage 2 can write
neither /etc nor /bin; `auto` would need idmapped tmpfs (Linux 6.3 and later) or chown the root. Only read-only binds
are id-mapped, as identity: host 1000 is guest 1000.

**Consequence.** Declaring or removing another instance never renumbers, and so never restarts, this one.
