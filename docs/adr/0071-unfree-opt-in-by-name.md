# 0071: Unfree packages are opted in by name

## Context

`allowUnfree = true` made the predicate decorative and let any transitive unfree dependency in unannounced.

## Decision

`allowUnfree` is false and allowUnfreePredicate lists every unfree package by name, and the list is complete for every
host: antigravity-cli (a desktop agent CLI), claude-code (all hosts), open-webui (custom licence, acer), unrar
(unfreeRedistributable, core/packages.nix), nvidia-x11 (asus's RTX 3070), the CUDA runtime pkgs.ollama-cuda builds and
runs with (asus, CUDA EULA), and steam (the gaming specialisation on msi and asus,
modules/specialisations/gaming.nix). Redistributable firmware goes through nixpkgs' separate
allowUnfreeRedistributableFirmware knob, so no allowlistedLicenses escape is needed.

## Consequence

An unexpected unfree package fails evaluation, by name, at review time.
