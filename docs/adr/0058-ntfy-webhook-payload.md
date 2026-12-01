# 0058: Alerts reach ntfy as a JSON publish

## Context

Alertmanager (0.33.1, template.DeepCopyWithTemplate) parses each rendered webhook string as YAML and sends what that
yields unless it is a string, which is what lets the template write tags as "[a, b]" and priority as "3" and have them
sent as a list and an int; but "[WARNING] X" becomes a list and "Disk full:\nQuery: q" an object, which ntfy refuses.
ntfy's root URL takes a JSON publish (https://docs.ntfy.sh/publish/#publish-as-json) and admits any LAN source without
credentials.

## Decision

One webhook posts to lenovo's ntfy root URL. Title and message start with a tab, which fails the YAML parse and which
ntfy trims. No template function subtracts, so the overflow line counts all alerts; printf cuts runes, not bytes, so
ntfy's 4096-byte limit holds only for mostly ASCII text. An empty link renders as null, no link.

## Consequence

Every alert that pages arrives as text; a long non-ASCII message becomes a refused attachment.
