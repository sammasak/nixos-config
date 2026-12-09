# 0001: Worker GitHub egress through a push filter

## Context

A guest reaches GitHub only through the host's egress proxy (modules/workers/default.nix). A push's ref updates and
a pull request's head travel in the request body, which Caddy cannot read, and GraphQL names no repository in its path.

## Decision

- Every receive-pack, and every pull request creation on a listed repository however spelled, goes to the push filter,
  which passes only the slot's own task's on to the push site; that site signs it, or forwards it to the fleet's sidecar.
- GraphQL stays refused except one mutation: the ready mark of the slot's own task's pull request. Without the filter
  GraphQL is off unless asked for. acer's sidecar passes any task's ready mark, so only a slot's filter scopes it.
- The filter runs as the proxy's user, the two connect to each other's sockets (only the owner may), and it has no
  network of its own. The push socket sits in the proxy's runtime directory, which no guest binds whole, under a dot
  name no instance can take. Its metrics directory is its own (node-exporter's is root's) and exists before the
  filter's first write: a missing one is a textfile scrape error; one lost at runtime loses the count, never the push.
- msi's and asus's slots reach GitHub through acer's sidecar (sam.fleet.listeners.github-egress): neither holds a
  token. That site on acer trusts by source address and runs no push filter, so any process on msi, lenovo or asus
  (asus's gaming boot stops its non-root game processes with an OUTPUT reject to acer on the three pool listener ports, not root's) reaches it unfiltered; the push filter and own-refs rule bind only each host's slots.
  Accepted as the fleet's trust model when asus's runner was turned on (#1312); a filter on acer's fleet site is owed.
- gh keeps the token in hosts.yml (no keyring on the hosts); the proxy reads it at each start, as gh rewrites the file
  on a login or refresh. Without one the Claude proxy still starts and GitHub answers 401.
- A pool attempt's HOME is its own and empty: gh is pointed at the socket (else it sends GH_TOKEN to GitHub), the git
  config is the system's, and a mkForce wins over the fleet's ssh rewrite, as git applies only the longest one.

## Consequence

A slot can push and open pull requests only for its own task; anything the filter does not recognise is refused.
