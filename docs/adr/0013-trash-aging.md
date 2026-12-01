# 0013: The trash is aged by when an entry was trashed

**Context.** Retired and reset homes go to .trash for a week. tmpfiles ages each file by its own times, so a retired
home's old files would go at its next clean.

**Decision.** A daily sweep ages each entry by its ctime, which the rename into .trash sets; daily, as a reset trashes
a home with no deploy. A .trash that is a link or another mount is refused. The sweep records counts only (entries,
bytes), never a name; the activation passes no recorder, so it never waits on Loki.

**Consequence.** A trashed home is recoverable for a week whatever the age of its files.
