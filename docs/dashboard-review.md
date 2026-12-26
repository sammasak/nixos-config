# Dashboard review: can a stranger read the product from the dashboards alone

The loop of #2057. One iteration is one PR: render, blind review, fix the top gap, record the score. The epic is done
when three fresh reviewers in a row score at least 9 of 10 on live data.

## 1. Render

```sh
nix run .#dashboard-review -- /tmp/dashboard-review
```

This starts the review Grafana and writes `<uid>.light.png` and `<uid>.dark.png` for every provisioned dashboard, whole
page at 1920 px wide, plus `index.tsv` (uid, title, file, panels, count of "No data" and error marks). It takes about a
minute per ten dashboards when the datasources answer.

The review Grafana (`scripts/dashboard-review.py`, `flake-modules/dashboard-review.nix`, wrapped by `pkgs/dashboard-review/package.nix`) is a throwaway process, not a
service:

- the dashboards and the two datasources are black-pi's own (`homelab.grafana.dashboards`, the provisioned Prometheus
  and Loki), so it shows the tree it is run from, before any deploy;
- it listens on 127.0.0.1 on a free port, with anonymous access as Viewer, no login form, no basic auth and no admin
  account; nobody can sign in and it holds no credential;
- the Prometheus and Loki datasource plugins come from nixpkgs (`grafanaPlugins`), with Grafana's own download off;
- its data directory is a temporary one, removed when it stops.

`nix run .#dashboard-review -- /tmp/dashboard-review --serve` keeps it up to look at a page by hand.
`checks.x86_64-linux.dashboard-review` starts it with no network and holds the three properties above that matter:
every dashboard is listed, `/api/user` answers 401, and a dashboard or datasource write answers 403.

It reads black-pi from the LAN, so it must run on a host black-pi's firewall admits: Loki admits every fleet host,
Prometheus only acer and lenovo (`sam.fleet.listeners.prometheus.from`). Run from msi or asus, every Prometheus panel
times out and is counted in `index.tsv`'s last column; such a render is not a review on live data.

## 2. Blind review

A fresh subagent gets the screenshots of one theme and the prompt below, nothing else: no repository, no docs, no
issue text, no chat. It is told to read the images only.

> You are looking at screenshots of the dashboards of a system you know nothing about. Read every image. Then answer
> the ten questions below from what the screenshots show, nothing else. For each answer, name the dashboard and panel
> you read it from. If the screenshots do not let you answer, write "cannot tell" and say what was missing; do not
> guess. End with a list of everything that confused you or that you could not tell.

The questions are fixed; changing one restarts the count of reviewers in a row.

1. What is this product? Say it in two sentences to someone who has never seen it.
2. What are its main parts, and what does each one do?
3. Follow one piece of work from the moment it is asked for until it is in use. Name each step in order.
4. Which projects does it work on? For each, how much work is in progress right now and where is most of it waiting?
5. Which project is doing worst right now, and which number tells you so?
6. What is broken or over its limit right now? List each thing.
7. For each of those, who has to act next, and what do they do?
8. How fresh is what you are looking at? Is anything stale or missing, and how can you tell?
9. Compared with a week ago, is it doing better or worse? Give two numbers and their direction.
10. What did the last day cost in tokens or money, and what was delivered for it?

## 3. Score

The grader (the session that rendered, never the reviewer) writes the key from the live system at render time, one
line per question with the command it read it from, then gives each answer 1 (right, and read from a panel), 0.5
(right in part, or right but not traceable to a panel) or 0 (wrong, or "cannot tell"). A confident wrong answer
counts as 0 and is listed first among the gaps: a page that misleads is worse than one that is silent. A render where
a datasource did not answer is scored but does not count toward the three in a row.

The score, the reviewer's "could not tell" list and the top gap go on #2057; the next PR fixes that gap.
