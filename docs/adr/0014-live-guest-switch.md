# 0014: Guests switch live; the container unit holds no store path

**Context.** A restart of `container@<name>` kills the agent's ssh session.

**Decision.** A changed guest switches live through the stock ExecReload, and memory and CPU properties apply at
daemon-reload. The container unit holds only what a running container cannot take live and no store path, which every
nixpkgs bump would move, as a change restarts it and, through PartOf, the agent. Three starts in 10 minutes end a
crash loop: with Restart=on-failure each cycle costs a TimeoutStartSec, so the default limit never trips and the loop
holds the switch open for good.

**Consequence.** Most deploys reach a guest without restarting its agent; a guest that never gets ready stays failed
until started by hand.
