# 0017: Fetcher caches shared per host, the evaluation cache never

**Context.** A fresh home re-downloads and re-unpacks every flake input the store holds (31 s against 7 s for the
first devenv shell on acer).

**Decision.** Nix's fetcher and tarball caches are one per host. The evaluation cache is not shared: its rows are
unsigned, so a neighbour could plant the derivation another environment builds; workers-eval-test fails if Nix renames
it. ownNixCache gives an instance its own cache, so it plants nothing a neighbour reads. Work-lock files are made on
the host (modules/core/work-locks.nix), as the guest's bind is read-only.

**Consequence.** Cold shells are fast, and no guest can poison another's evaluation.
