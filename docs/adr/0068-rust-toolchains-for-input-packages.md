# 0068: Rust input packages build on their own pin or on nixpkgs' rustc

## Context

factum, nix-audit and llm-gateway are source-only inputs built here by `flake-modules/overlays.nix`. All three were
built with one hard-coded rust-overlay toolchain, 1.99.0, which is factum's pin. nix-audit and llm-gateway pin
1.97.1 in their own `rust-toolchain.toml`, with a wasm32 target and llvm-tools for their dev lanes, so the fleet
compiled them with a toolchain neither repository chose, and every factum bump meant editing a version here.

## Decision

factum's toolchain comes from its own `rust-toolchain.toml` through `rust-bin.fromRustupToolchainFile`, because its
package runs clippy and rustfmt from that toolchain. nix-audit and llm-gateway build on nixpkgs' `rustPlatform`
(rustc 1.98.1 at nixpkgs fe132422), which meets their `rust-version` (1.85 and 1.88): a host build needs neither the
wasm32 target nor llvm-tools their files name.

## Consequence

A factum toolchain bump reaches the fleet with the input pin alone. nix-audit and llm-gateway follow nixpkgs' rustc,
so a nixpkgs bump can rebuild them, and a rustc older than their `rust-version` fails their build, and so the
build of every host that carries them, while evaluation still succeeds.
