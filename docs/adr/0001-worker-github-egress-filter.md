# 0001: Worker GitHub egress through a push filter

## Context

A guest reaches GitHub only through the host's egress proxy (modules/workers/default.nix). A push's ref updates and
a pull request's head travel in the request body, which Caddy cannot read, and GraphQL names no repository in its path.

## Decision

- Every receive-pack, and every pull request creation or edit on a listed repository however spelled, goes to the push
  filter, which passes only the slot's own task's on to the push site, which signs it.
- GraphQL stays refused except one mutation: the ready mark of the slot's own task's pull request. Without the filter
  GraphQL is off unless asked for.
- The filter runs as the proxy's user, the two connect to each other's sockets (only the owner may), and it has no
  network of its own. The push socket sits in the proxy's own runtime directory,
  `/run/dev-env-egress-push`, which no guest binds. Its metrics directory is its own (node-exporter's is root's) and exists before the
  filter's first write: a missing one is a textfile scrape error; one lost at runtime loses the count, never the push.
- acer's proxy binds each slot's veth host address and the push socket only. Each slot's site sends receive-pack, pull request creation and edit, issue
  writes and GraphQL to the filter under the slot's own name (X-Pool-Slot). There is no fleet site, no path trusted by
  source address and no `.fleet` slot: #1367 removed acer's fleet github-egress site, and the filter's `.fleet` code
  followed (issue #1313).
- gh keeps the token in hosts.yml (no keyring on the hosts); the proxy reads it at each start, as gh rewrites the file
  on a login or refresh. Without one the Claude proxy still starts and GitHub answers 401.
- A pool attempt's HOME is its own and empty: gh is pointed at the socket (else it sends GH_TOKEN to GitHub), the git
  config is the system's, and a mkForce wins over the fleet's ssh rewrite, as git applies only the longest one.

## Consequence

A slot can push, open and edit pull requests only for its own task, and an issue edit that sets a pull request's state
is held to the task's own; anything the filter does not recognise is refused.
