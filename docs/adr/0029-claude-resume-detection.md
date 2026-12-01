# 0029: Claude resumes when its home holds a transcript

**Context.** The surface restarts an agent with `--continue` only when there is a session to continue.

**Decision.** Claude's resumeWhen is the glob of transcripts under `.claude/projects/` for the home, as Claude Code
keeps a session's transcript under the project dir of the cwd it started in, the home here.

**Consequence.** If Claude Code moves its transcripts, agents start fresh instead of resuming; the glob is the place
to change.
