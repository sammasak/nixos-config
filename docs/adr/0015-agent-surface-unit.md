# 0015: The agent surface unit survives deploys

**Context.** The agent runs in a terminal surface on the host, started by a user unit, and reached through ssh.

**Decision.** The unit is `simple` (a deploy adding an instance does not wait for its agent) and not restarted by a
deploy (that would kill the running agent); a container restart brings it back. It restarts on failure, as at a cold
boot the session server can come up late, but not on exit 2, a failed home setup, which would start the agent on a
first-run screen. It starts after user@ so it stops first at shutdown. The agent's command line is a file the guest's
login shell sources, so no user string is quoted for ssh; fish reads \\ and \' as escapes in single quotes, POSIX does
not.

**Consequence.** Changing the surface takes effect at the next container restart, not at deploy.
