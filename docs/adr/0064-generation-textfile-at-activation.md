# 0064: The generation textfile is written at activation

## Context

Dashboards show each host's running NixOS generation, and a unit reruns only when its own file changes.

## Decision

The activation writes the generation's .prom file at every activation, boot included, with `|| true`: a failed write
must not fail the activation and so a deploy. The writer reports its own failure as homelab_nixos_textfile_failed.

## Consequence

The generation metric follows every switch; a failed write shows as a metric, not as a failed deploy.
