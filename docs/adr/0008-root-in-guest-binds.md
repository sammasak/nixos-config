# 0008: rootInGuest writes as its id block, never a host user

**Context.** Under rootInGuest an agent is root in its guest, and writable binds are not id-mapped.

**Decision.** Writable binds belong on disk to the guest user's mapped ids, so guest root writes as the block's base
id. sudo is root of the namespace only; subordinate ids fit the guest's 65536, or rootless podman fails. Where
nixpkgs' container module id-maps a writable bind (per-container profiles and roots), guest root writes as host root,
so those dirs and the state dir allow no setuid or device, whether or not the instance runs: what one planted would
turn live once it is paused. Directories a guest's tree is renamed into are root's at every level, so the guest cannot
swap them.

**Consequence.** Retiring an instance deletes its per-container dirs; a paused one keeps them inert.
