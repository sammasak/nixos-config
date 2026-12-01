# 0011: rootInGuest guests are allowed nix users by both names

**Context.** The host's nix daemon sees a rootInGuest guest user as its mapped uid, which machined names
vu-<machine>-<uid>. While machined cannot resolve it (a guest booting, a host switch) the daemon compares the bare
uid.

**Decision.** Both the vu- name and the bare mapped uid are in allowed-users. Neither is trusted.

**Consequence.** The guest's home-manager unit, and so the deploy's container reload, does not fail with exit 4 during
a switch.
