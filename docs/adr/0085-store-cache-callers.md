# 0085: A store cache admits its callers, not the fleet

## Context

Every `store-cache-<host>` listener admitted every other fleet host to port 5000. Only some of them call it. The awake
caches (lenovo, acer) are substituters for the other cache hosts and for black-pi, a client-only host (`storeCacheCaller`,
no cache of its own); black-pi's blackbox also probes their inside names.
No host substitutes from a sleeping cache (msi, asus): only the store-upload receiver pulls their builds from it.

## Decision

`modules/core/fleet.nix` derives each cache's `from` from the fleet facts. An awake cache admits the other hosts with a
`storeCacheKey`, every host with `storeCacheCaller`, and the Prometheus listener's host for its probe. A host sets at
most one of the two; fleet.nix asserts it. A sleeping cache admits `sam.fleet.storeUploadReceiver`
alone. The receiver is a typed fleet fact, read by store-upload.nix (deleted). fleet.nix asserts that it serves a
cache and does not sleep.

## Consequence

lenovo, acer, msi and asus each render narrower port 5000 rules, so all four move. A host that gains a `storeCacheKey` becomes a caller of the awake caches. A host without one but with `storeCacheCaller`
(black-pi) also substitutes from them without serving one. A host with neither, apart from a probe, naked-pi or a new
host, reaches no cache. A guest reaches a cache through its host's NAT, so it is admitted as its host.

## Trust

black-pi now trusts paths signed by acer-swift-store-1 and lenovo-21CB001PMX-store-1: any path either host holds,
including what msi and asus uploaded and what a guest built there. Its nix.conf gains two plain-HTTP substituters, so
the transport adds no integrity beyond those signatures. Every client-only host added later takes the same trust.
With `just prebuild` (sam.fleet `prebuilt`, #1316), black-pi's system closure is by design code that msi builds and
acer re-signs, so a compromised msi reaches black-pi's root through acer's signature, as it did through the unsigned
copy that prebuild replaced.

## Amendment (2026-12-16, #1514 step 18)

store-upload and `just prebuild` are deleted: black-pi deploys with `remoteBuild = false`, and lenovo's nix-daemon
sends its aarch64 build to `sam.fleet.builder` (msi) inside msi's window. `sam.fleet.storeUploadReceiver`,
`aarch64Builder` and `prebuilt` are gone; a sleeping cache now admits no host on its store-cache listener, and what
msi and asus build no longer survives their power-off on acer.

What store-upload left behind has no owner after this: its GC roots (`/nix/var/nix/gcroots/store-upload`, 10,765 on
acer on 16 Dec) and its state `/var/lib/store-upload` on acer, msi and asus. Two tmpfiles `R` rules in
`modules/roles/runtime-host.nix` remove them at the next switch (systemd-tmpfiles-resetup) or boot. They are temporary:
delete them once a live reading on acer, msi and asus shows both paths gone.
