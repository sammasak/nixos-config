# 0059: Shipping alerts wait for the morning

## Context

Shipping alerts (modules/homelab/monitoring/rules/shipping.nix) are not urgent at night, and amtool checks the file
where there may be no tzdata.

## Decision

They are muted from 19:00 to 07:30 UTC, the shipping policy's quiet hours, which covers 21:00 to 08:30 Stockholm in
both seasons and mutes one hour more (20:00 to 21:00 in winter, 08:30 to 09:30 in summer). One still firing is sent
when the night ends.

## Consequence

Nights are quiet for shipping; the extra hour is accepted to avoid a time zone in the file.
