def grade: (.line | capture("^grade [^ ]+ (?<n>[0-9]+)/10 head [0-9a-f]+ on the PR head$")? | .n | tonumber) // 0;
.changes[]? | select(type == "object" and (.line | type) == "string")
| select(
    (.kind == "grade" and grade >= 9)
    or (.kind == "session" and (.line | test(" pool/[^ ]+ (failed|needs_review)( |$)")))
    or .kind == "audit"
    or .kind == "unavailable"
    or .kind == "blocked"
    or .kind == "gone"
    or (.kind == "host" and (.line | test(" unreachable \\(|, open handoffs ")))
  )
| .line
