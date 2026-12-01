# 0028: The agent's command line is a file the guest sources

**Context.** The host starts the agent in a guest over ssh, and ssh hands its arguments to the guest's shell
(`shell`, fish here) as one string.

**Decision.** The agent's command line is written to a store file in the guest's shell syntax, which the login shell
sources, so no user string is ever quoted for ssh. Its words are quoted for that shell: for fish, \\ and \' are
escaped, as a fish single-quoted word reads them as escapes and a POSIX one does not; other shells get
lib.escapeShellArg.

**Consequence.** An agent argument with quotes or backslashes reaches the agent unchanged.
