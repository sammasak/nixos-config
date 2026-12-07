# 0085: A store cache admits its callers, not the fleet

## Context

Every `store-cache-<host>` listener admitted every other fleet host to port 5000. Only some of them call it. The awake
caches (lenovo, acer) are substituters for the other cache hosts, and black-pi's blackbox probes their inside names.
No host substitutes from a sleeping cache (msi, asus): only the store-upload receiver pulls their builds from it.

## Decision

`modules/core/fleet.nix` derives each cache's `from` from the fleet facts. An awake cache admits the other hosts with a
`storeCacheKey`, plus the Prometheus listener's host for its probe. A sleeping cache admits `sam.fleet.storeUploadReceiver`
alone. The receiver is a typed fleet fact, read by `modules/core/store-upload.nix`. fleet.nix asserts that it serves a
cache and does not sleep.

## Consequence

lenovo, acer, msi and asus each render narrower port 5000 rules, so all four move. A host that gains a
`storeCacheKey` becomes a caller of the awake caches. A host without one, such as black-pi apart from its probe,
naked-pi or a new host, reaches no cache. black-pi trusts msi's key only for the closure `just prebuild black-pi` copies
to it over ssh (#1220), not as a substituter. A guest reaches a cache through its host's NAT, so it is admitted as its host.
