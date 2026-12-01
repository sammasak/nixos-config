# 0016: Guest nix takes the host's settings

**Context.** A guest's nix is a client of the host's daemon, which takes a client's substituters it trusts, max-jobs
and cores over its own. The guests' defaults skipped the fleet's store caches and lifted the host's build bounds.

**Decision.** The guest forces the host's substituters and keys (mkForce, or its defaults would list them again),
max-jobs, cores and dead-cache answers (store-cache.nix), an empty flake registry (the global one was fetched on every
cold cache), and no channels, with NIX_PATH and the registry on its nixpkgs (the default names root's channels and
every nix command warned). Substituters at a LAN address stay reachable, as a guest's nix also asks them itself
(devenv does).

**Consequence.** Guests build within the host's bounds from the fleet's caches.
