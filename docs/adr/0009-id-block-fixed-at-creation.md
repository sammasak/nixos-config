# 0009: An instance's id block is fixed when its dirs are made

**Context.** Toggling rootInGuest moves an instance to another id block, and its home was made in the old one.

**Decision.** The block an instance's dirs were made in (0: the host's ids) is written once, with them, and nothing is
chowned. A named instance whose block changed does not start. A docked slot's home holds nothing past a turn, so one
made in the other block is reset instead. A reset between the activation that moved the block and the container's
restart trashes caches the new uid cannot write.

**Consequence.** Toggling a pool's privateUsers takes one deploy; a named instance needs a retire or reset by hand.
