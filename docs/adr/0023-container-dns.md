# 0023: Containers wait for a nameserver

**Context.** Without declared nameservers the stock pre-start's copy of the host's resolv.conf is the guest's only
DNS, and at boot or while a switch restarts NetworkManager it can hold no nameserver yet.

**Decision.** With no nameservers declared, the container's start waits up to 30 s for a nameserver line in the host's
resolv.conf, then starts anyway.

**Consequence.** A guest started at boot or during a switch gets DNS unless the host has none for 30 s.
