# 0012: Retire and reset share one set of steps

**Context.** Pool slots need a fresh home per task without a deploy, and instances are declared, paused or retired in
Nix.

**Decision.** A reset runs the retire steps, so it leaves exactly what a retire plus a new declaration would. Only
what `retired` names is trashed: a rollback or an older checkout that lacks an instance just stops it. A paused
instance's units go as a retired one's do, and nothing removes what it holds. `dev-env-reset@<name>` is refused while
the agent runs or a clone holds unpushed work; that refusal ends the unit inactive, not failed (the post-deploy check
fails a host with a failed unit), and the runner reads the exit status from the preserved runtime directory. The reset
steps run as one script apart from their caller, so its ERR trap marks any failed step; inside the caller's if
condition bash would ignore it.

**Consequence.** A reset never fails a deploy because an agent is busy, and never discards unpushed work.
