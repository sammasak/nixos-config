# 0042: Legacy session trees go to the trash only when handed back

## Context

The session layout before state moved to the remote left trees in .sessions/<hex>/tree and copies in
.sessions-store/<hex>, which nothing reads.

## Decision

A tree whose session is cancelled, or whose last turn's branch held it whole (session_gc's handed_back), is moved into
.trash and freed a week later; any other, or one the queue does not know, is kept and counted. .sessions-store goes
once empty. The session list is read as exec_pool by its own oneshot, which has the network and the credential, fresh
each run; root's remover has neither, holds only CAP_DAC_OVERRIDE for the 0700 renames, and keeps its textfile and
state in root's own directories, as in exec_pool's reach a planted link would turn root's write anywhere.

## Consequence

No tree with unpushed work is removed, and the remover never acts on exec_pool's files.
