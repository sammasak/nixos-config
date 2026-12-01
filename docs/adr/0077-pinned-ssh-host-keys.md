# 0077: SSH host keys are pinned, never trusted on first use

## Context

Clients must not trust a fleet host or github.com on first use (nixos-config#86).

## Decision

/etc/ssh/ssh_known_hosts pins the fleet and github.com. github.com's key comes from the publisher's API
(api.github.com/meta; SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU). Each fleet key, with its fingerprint, is in
hosts/<dir>/ssh_known_hosts and converts (ssh-to-age) to that host's recipient in secrets/.sops.yaml, evidence
independent of any ssh connection (docs/ssh-host-keys.md). A host reaches itself as localhost too, under its own key
only, as lenovo's deploy-rs node is a loopback self-push.

## Consequence

A changed host key fails ssh until its pinned file changes in review.
