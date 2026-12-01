# 0010: One SSH host key per instance, trusted on first use

**Context.** Environments' keys are generated on their host, so the flake cannot pin them.

**Decision.** Each instance gets its own host key, generated at activation under the state dir and bound read-only,
never the host's sshd key. The host trusts each name's key on first use, over a jump through the pinned host, in a
file apart from known_hosts: one entry per name, as a rootInGuest instance has a key the host cannot know of.

**Consequence.** No instance can pose as another or as its host over ssh.
