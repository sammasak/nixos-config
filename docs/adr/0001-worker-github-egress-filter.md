# 0001: Worker GitHub egress through a push filter

## Context

A guest reaches GitHub only through the host's egress proxy (modules/workers/default.nix). A push's ref updates and
a pull request's head travel in the request body, which Caddy cannot read, and GraphQL names no repository in its path.

## Decision

- Every receive-pack, and every pull request creation or edit on a listed repository however spelled, goes to the push
  filter, which passes only the slot's own task's on to the push site, which signs it.
- GraphQL is refused whole, by the site before the filter.
- The filter runs as the proxy's user, the two connect to each other's sockets (only the owner may), and it has no
  network of its own. The push socket sits in the proxy's own runtime directory,
  `/run/dev-env-egress-push`, which no guest binds. Its metrics directory is its own (node-exporter's is root's) and exists before the
  filter's first write: a missing one is a textfile scrape error; one lost at runtime loses the count, never the push.
- A slot host's proxy binds each slot's veth host address, 127.0.0.1 for the host's own sites and the push socket,
  nothing else. Each slot's site sends receive-pack, pull request creation and edit and issue writes to the filter's
  own socket for that slot, `/run/exec-pool-push-filter/<host>-<name>.sock`: the socket names the slot, and the
  X-Pool-Slot header is removed (#2090). There is no fleet site and no path trusted by source address: every slot
  host signs its own calls, and acer's `github-egress` listener for msi and asus, with the filter's `fleet` key, is
  deleted (#2090, ADR 0099).
- The token is the owner's, at rest in sops (`sam.workers.ghTokenFile`, keys `token` and `basic`), root's alone and
  loaded by the proxy as its own credentials. No home is read: the read of gh's hosts.yml at each proxy start and its
  path unit are removed, and a host with a GitHub site fails its evaluation without the file (#2090, ADR 0099).
- The host user of a slot host gets the same site on 127.0.0.1:4102 (#2090), admitted by the guard's uid rule like
  every other host site and bound to that address alone. Its floor is the guests', wider in one place, the branch
  prefixes its pushes and pull requests may use (pool, fix, feat, dash and docs: a slot's `branches` in the filter's
  slots file), and narrower in one, an issue's routes (comments alone: no new issue, label or assignment). It is
  reached by URL, `git push http://127.0.0.1:4102/<owner>/<repo>.git` and `curl` for REST: no token, placeholder,
  `insteadOf` or gh config is set for the host user, and gh is not pointed at it, as `gh pr` and `gh issue` speak
  GraphQL, which stays refused whole (a body allow-list would need a GraphQL parser in the filter).
- The uid rule admits every process of the host user, a browser included, and a web page may post to 127.0.0.1
  without a preflight. So the host's site refuses any request with an `Origin` or a `Sec-Fetch-Site` header (git,
  curl and gh send neither) and removes GitHub's `Access-Control-Allow-Origin` from its answers, and the filter
  reads a push only as `application/x-git-receive-pack-request`, a type a page cannot send unasked (#2090). The
  proxy requires the guard and starts after it, so the site never listens without the uid rule.
- The filter refuses a comment line shaped like any host's signature: dashes, a space, then one word ending in
  `-host`, in any case or with four letters not all ASCII in place of `host`, with combining marks or format
  characters inside, or wrapped in `*`, `_` or backticks. Without the space it refuses only this host's name or a
  name not all ASCII, so a line that only ends in `-host` (`--target-host`) passes: every reader of
  `-- <host>-host` must still compare the last line exactly.
- A pool attempt's HOME is its own and empty: gh is pointed at the socket (else it sends GH_TOKEN to GitHub), the git
  config is the system's, and a mkForce wins over the fleet's ssh rewrite, as git applies only the longest one.

## Consequence

A slot can push, open and edit pull requests only for its own task, and an issue edit that sets a pull request's state
is held to the task's own; anything the filter does not recognise is refused.
