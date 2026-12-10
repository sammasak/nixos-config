# 0002: The slots' Codex on the host user's login

## Context

Pool slots run Codex but must hold no OpenAI or ChatGPT credential. A reused ChatGPT refresh token is lost for good
(docs/records/execution-pool-credentials.md).

## Decision

- codex-auth.nix (deleted in pool deletion B): root derives the egress proxy's credentials from sam.workers.codexAuthFile, read
  as its owner so a link in the owner's home reaches nothing only root may read; a file that does not parse is read
  again for 10 s, then the last credentials stay. A timer lets Codex refresh the login in place as that user (Codex
  stays the one writer; root keeps the marker and textfile), through app-server's account/read with refreshToken,
  calling no model. The failure marker is written first and a failed refresh is never retried until the token
  changes. The timer also catches a change the path unit missed; its own timeout counts as no retry.
- The proxy signs per request: a ChatGPT login goes to the ChatGPT backend with the client's token and account id
  replaced and no header added; an API key goes to api.openai.com. A 429 is passed through (Caddy retries no POST).
  The built-in provider cannot turn its WebSocket off, so the proxy answers 426, which sends Codex to HTTP at once.
- The guest's Codex config lives in /etc (an attempt's HOME is empty) and uses a custom provider with no retries; web
  search has no route on the ChatGPT backend and analytics would go to chatgpt.com unsigned, so both are off.
- msi's slots use acer's route (sam.fleet.listeners.codex-egress): msi holds no login.

## Consequence

One login serves every slot; a broken refresh needs the owner to log in again, and nothing retries it.
