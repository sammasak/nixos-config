# 0021: Guests read the host's limits from /etc/dev-environment

**Context.** A guest's cgroup files read max, so a job inside cannot see its real limits.

**Decision.** The host writes them, read from the units that set them, to /etc/dev-environment as shell key=value with
sizes in bytes, so a job sources it or greps it without a parser.

**Consequence.** The file changes with the units; a guest switch picks it up.
