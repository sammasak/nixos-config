# 0027: One credential proxy, a socket directory per instance

**Context.** Guests call GitHub, Anthropic and Codex but must hold no token.

**Decision.** The proxy keeps a socket directory per instance (its identity) and its secrets as unit credentials,
never in the store. A guest holds placeholders; the proxy adds the login to each call. It parses guests' requests as
the host user, so that user's other secrets and the guests' homes are inaccessible to it. Its runtime directory is
preserved across restarts, as guests bind it, and each container wants the proxy started first, as a bind's source
must exist.

**Consequence.** A guest's credentials are only what the proxy adds on its way out.
