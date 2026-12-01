# 0069: `sam.desktop.enable` is the one desktop signal

## Context

Probing a compositor's own flag (`programs.hyprland.enable`) ties every desktop gate to that compositor, and another
one (niri) then evaluates as headless.

## Decision

Every GUI gate reads `sam.desktop.enable` alone.

## Consequence

A new compositor needs no gate changes; a module that probes a compositor flag instead is a bug.
