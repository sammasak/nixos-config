#!/usr/bin/env python3
"""The PR-plus-main proof for a merge comment (nixos-config#1863): a fresh clone of sammasak/REPO, each PR in order
merged onto origin/main by `git merge-tree --write-tree` and `git commit-tree`, the checks run once on the final tree,
each build and devenv task under the heavy-work lock, each evaluation under the proof lock alone, stopping at the first failure unless --keep-going (#2087), and for nixos-config
what each changed file selects (#1979), each run bounded by --timeout once it holds the lock: first every selected
check and pkgsDir package in `nix eval --json` of their drvPath and outPath, 6 per eval bounded at 600 s, a chunk
that fails or times out leaving its checks UNKNOWN, never failed (#2532), after one eval of the tree's check names
under the same bound, each selected check the tree lacks printed `absent: <name>` and dropped (#2562), each outPath whose
`nix-store --check-validity` (no eval, no lock) finds it in the store reused (#2501: the same derivation gives the
same result), the rest in one `nix build --no-link --keep-going <drvPath>^*` bounded by --timeout per check, a check
passing when its outPath is valid afterwards; then what a test file selects as a devenv task, nixos:push-eval (only when a PR
changes flake.nix or flake.lock) and the --check commands, then the other changed files' devenv tasks and liveChecks build; flake.nix and flake.lock selecting each check whose drvPath differs from main's (every
when either side's eval fails or is killed (main's first; the tree's is then skipped), flake.nix and flake.lock are
unmapped, the verdict UNKNOWN, never every check: one eval of every check ran out of memory at 8.4 GB on acer-dev1;
each eval bounded by --timeout). A file selects every check the
flake-modules file defining it declares (flake-parts' own definition locations, generated names included), and every
check whose module names the file, its pkgs/<name>/ directory or, for scripts/test-NAME.py,
`test "NAME"` (the enclosing check, else all of that module's), monitoring rules and dashboards selecting the
monitoring-rules-tests and grafana checks; the devenv task that runs a scripts/test-* file; a build of the liveChecks
packages for flake-modules/live-checks.nix; check-out-constant, when defined, for any .nix file under flake-modules/
or lib/, the files it scans (#2025); for flake-modules/pkgs-dir.nix or a pkgs/<name>/ file, a build of each
legacyPackages pkgsDir package whose drvPath is new or differs from main's (#2067). Then, for nixos-config, the toplevel drvPath of each nixosConfigurations host on the tree and on main, one eval
per host and side under --timeout, main's the plain attribute so the eval cache serves it again, or read from ~/.cache/prove-pr/main-toplevels.json
when it records main's tree sha (#2681; a missing, unreadable or other tree's record is evaluated) (rule 2: the proof evaluates each host the PR touches, #2352, #2529), the hosts chosen from the changed paths and
printed `hosts chosen: <rule>: <hosts>` (#2589): none when every path is NO_HOST, the one whose hosts.nix hostDir
holds every path when no other .nix file names that directory and none is its ssh_known_hosts, else all; a host whose eval
fails on the tree fails the verdict, one failing on main too is UNKNOWN, and an unreadable host list is UNKNOWN. A test file (a flake-modules check or test module, a tests/*.nix, a
scripts/test-*) that nothing selects is printed unreferenced and passes (#2562); one named only outside any check,
or mapping to a check that cannot run, is printed unmapped. Last the glue
ratchet and the plain-Python push lints of devenv.nix `lints` (#2635: lint-marker-grammar against origin/main,
deploy-rs-pins), each bounded at 300 s, a failure or timeout failing the verdict, printed `verdict: FAIL (<lints>)`
and named in the status's failed=, a lint script the tree lacks printed `not in the tree, not run`, or failed when main has it. For nixos-config it first prints `stage-floor: 4` when a file the tree changes against origin/main
matches factory_pick's PROTECTED or FLOOR, or it deletes a test or a flake-modules file, or the diff fails, else
`stage-floor: 1` (ADR 0104, #2293; it binds nothing).
A nixos-config tree whose every changed file matches PROSE (rule 2's prose-only PR: README, CHANGELOG,
docs Markdown but the generated docs/factory-states.md, no rule, skill or agent file) passes at once, no check run
(#2073). It prints main, then per PR its head, synthetic merge and tree, then each check with its rc, and for
nixos-config a last line `verdict: PASS`, `FAIL` or `UNKNOWN` (rc 0, a test file it could not run). herman builds
in a persistent per-host CARGO_TARGET_DIR, so the next proof is warm. It never pushes or merges and deletes only its
own clone, by its literal path.

With --pin (nixos-config, one PR, #1899) it prints the rule 2 pin-bump merge comment instead: the input moved by the
PR's one `?rev=` and its lock node, or by a flake.lock-only change of one root input's node when
flake.nix pins no rev for it (#1916) (the weekly lane's refusal rule), the ancestry and first-parent facts in a clone of
the sammasak input, each PR merged in the first-parent range with its newest grade on its own head or prose-only, and
the consumer eval on the PR head (default acer-swift's drvPath; it serves herman and carries the other tools). Only
AUTHOR's PRs and comments count (#2412): a range commit whose merged PRs are all another login's reached main without
a PR, and a grade in another login's comment, or one with no author, is no grade.

With --carry M --head H (nixos-config, one PR, #2101) a passing proof made on main M is carried to origin/main without
running the selected checks when the fetched head is H, M is an ancestor of origin/main and no file main changed
since merge-base(head, M), or from M to origin/main, is one the PR changes or, while the PR selects a check,
flake.nix, flake.lock, a pkgsDir file while a package is selected, a devenv file while a devenv task is selected, a
file whose own selection (the same rules) meets the PR's, or a .py file under scripts/ or pkgs/<name>/ that sits in
the directory of a PR file or whose name a tracked .py file imports (`import name`, `from name`); push-eval (on the
same rule) and the glue ratchet still run on the new tree. Otherwise it prints `needs proof on new main: <why>` and runs the full proof.

With --batch (#2470) the PRs are taken in parts of at most 4, each with its own --total deadline capped at 900 s plus
450 s per PR (#2532, #2689); a PR that conflicts with the part's stack before it is set aside and proved alone after the parts, the
rest of a part are proved as one stack, and a pass posts each member's status as for one PR, its tree the stack's, its live=
read from that member's body against every host the stack changes, and its description ending ` batch=<members>`; a stack whose check fails is split in two halves (an UNKNOWN or TIMEOUT part is posted, never split), each proved alone on
origin/main, until a part passes or one PR's own verdict is posted; a PR that conflicts with main alone is dropped and
named. It exits 1 when a PR's own proof failed, else 8 when a PR was dropped, else 0. Parts run without push-eval
(#2552): it runs once before them, under its own deadline, on main and the PRs that change flake.nix or flake.lock
(#2562), and is skipped when none does; a failure or timeout there prints its last 30 lines and posts UNKNOWN on those
PRs only, never failed=, the description ending ` push-eval=<reason>`.

Usage: prove-pr.py [--check CMD]... [--remote URL] [--workdir DIR] [--lock FILE] [--proof-lock FILE] [--timeout S]
                   [--total S] [--pin] [--carry M --head H] [--batch] REPO N...
One proof per host is in flight (#2101): it holds --proof-lock from before its clone to its exit, and a second one
prints `prove-pr: proof already running on <host>` and exits 7 at once, no clone and no build queued. A host without
the lock file says so and runs unserialised.
On a verdict (exit 0 or 1) for one PR it posts a prove/pr-plus-main commit status on its head (#1929), success or
failure, described `main=<sha12> tree=<sha12> <seconds>s hosts=<evaluated>/<hosts>` (`hosts=0/0` for a prose-only
tree, none for herman), then for nixos-config with a host ` live=ok:<digest>` or ` live=no:<digest>` (#2427): ok when
each host whose toplevel drvPath differs from main's (or fails there) has a whole `Live-check: NAME` line (or `NAME. prose`) in the PR
body, read with gh, whose NAME the tree's liveChecks.<host> declares, or, when another such host has one, declares
host-healthy, counted after the digest as ` fallback=<n>`, the hosts named in the log (#2605), no when one has none or the body or liveChecks
is unread; the digest is the first 8 hex of sha256 over the body's sorted distinct names joined by newlines, so the
picker can tell the body it judged; then ` built=<n> reused=<n>` when a check was selected, and ` failed=<names>` naming
the checks that failed, cut to the 140 characters a status holds with `+<n>` for the rest; an UNKNOWN verdict posts failure, described `UNKNOWN main=...`, never success;
a proof past --total seconds (default 3600, #2501) starts no further check or eval and posts failure on each PR not
yet posted, described `TIMEOUT total=<S>s main=...`; a carry is described `main=<sha12> from=<sha12> tree=...`; a stack
without --batch posts none, its tree is no single head's, nor does a host without gh. A failed post is printed and leaves rc as the
checks set it. After a success posted for one PR whose head is a merge, it posts the rule 2 `Grade survives:
<first> -> <head>` comment (#2396) when the newest sammasak grade on the first parent is 9 or more, the second parent
is on origin/main, `git show --remerge-diff` of the head is empty and no such comment is there yet, else prints why
not. After a success posted for one PR, not a --batch member, it prints `merge comment:` with the grade it read (or
prose-only), the status and the proven tree, then the line `merge: git fetch -q origin main refs/pull/N/head && [ "$(git
merge-tree --write-tree origin/main <head>)" = <tree> ] && gh pr merge N -R sammasak/REPO --squash --match-head-commit
<head>`; it never merges. Its last line is `prove-pr: rc=N main=<sha12> seconds=S prs=N batch=0|1 hosts_evaluated=E
hosts_reused=R built=B tree_reused=T` (#2681).
A proof past --total posts no TIMEOUT on a head whose newest prove/pr-plus-main status is a success naming the same
main=, printed `status prove/pr-plus-main kept green on <head12>` (#2689); an unread status posts it.

For nixos-config a passing proof (no UNKNOWN, no timeout, not prose-only, not carried, no push-eval lost in its part)
records its tree sha, main, hosts and counts in ~/.cache/prove-pr/green-trees.json (the newest 64). A later proof
without --check, --pin or push-eval whose stack has a recorded tree, whose recorded main is an ancestor of origin/main,
whose changed paths against origin/main are among those against the recorded main, and whose glue ratchet and push
lints pass, runs no check and no eval, prints `tree <sha12> already proved green on main <old12>: no check run` and
posts as a carry from that main; anything else, an unreadable or malformed record included, proves in full.

Before any check, push-eval or lint, and without --pin, it reads each PR's sammasak comments with gh and refuses a
PR, printed `REFUSED: #N <reason>: no check run` with a failure status described `REFUSED <reason>` on its head
(#1935), unless the newest grade on its head is 9 or more with an Evidence: line (factory_pick's EVIDENCE) and is
unsigned or signed `-- <slot>` by the slot of the review claim it sits in (the newest Slot: claim before it, with no
Done: between), that slot holding no implement or fix claim on the PR or on an issue its body links; or the head has
no grade and is a merge whose first parent has such a grade, whose second parent is on origin/main and whose
`git show --remerge-diff --format=` is empty, the three commands printed; or every file it changes against main
matches PROSE. A graded or surviving head is refused too while the newest Slot: claim on the PR, or on an issue its body links, has no `Freed: <its slot>` after it. An unread comment list or body, or no gh on the host, refuses. A refused PR exits 1 at once; with
--batch only it is left out, and the run exits 1 after the rest. Grades in the --pin range need an Evidence: line too.

Before the proof lock and the clone it reads each PR's state with gh (#2527): a PR that is not open is printed
`prove-pr: #N is <state>, not open: not proved, no status`, and the run exits 3 at once, no lock, clone or status;
with --batch only those PRs are left out, and it exits 3 when none is open. An unread state (gh failed, printed
nothing or ran past 60 s) is printed and the PR proved as an open one; a host without gh reads none.

On SIGINT (the picker's ctrl+c to a proof of a PR no longer open, #2527) it sends SIGTERM to every process it started,
each `timeout` in its own process group included, so no build keeps the heavy-work lock, deletes its clone, posts no
status and exits 130.

Exit 0 all green, 1 a check failed, a PR was refused its proof or a pin fact is false, 2 bad usage, not a pin bump or its caller holds the lock,
3 a PR is not open (named),
7 another proof is in flight on this host, 8 a PR conflicts (named), 9 the clone, a fetch or a gh read failed; --pin on
a host without gh exits 2.
"""

import argparse
import fcntl
import functools
import hashlib
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERMAN = ["devenv shell -- cargo test -p herman-app -p herman-ui --lib", "devenv tasks run herman:web-dist",
          "devenv tasks run herman:bundle-freshness"]
PUSH_EVAL = "devenv tasks run nixos:push-eval"
SUMMARY = {"herman": re.compile(r"^test result|wasm\.gz|gz ")}
IDENT = ["-c", "user.name=proof", "-c", "user.email=proof@localhost"]
VOLATILE = ("rev", "narHash", "lastModified", "revCount")
DEFS = ("let f = builtins.getFlake (toString ./.); ev = f.inputs.flake-parts.lib.mkFlake { inputs = f.inputs // "
        "{ self = f; }; } { imports = [ (f.inputs.import-tree (f.outPath + \"/flake-modules\")) ]; debug = true; }; "
        "in map (d: { inherit (d) file; names = builtins.attrNames d.value; }) "
        "ev.debug.allSystems.x86_64-linux.allModuleArgs.options.checks.definitionsWithLocations")
CHECK_DEFS = f"nix eval --impure --json --expr {shlex.quote(DEFS)}"
LIVE = "liveChecks"
FLAKE = ("flake.nix", "flake.lock")
DEADLINE = math.inf
DRVS = "nix eval --json {ref}#{attr} --apply 'builtins.mapAttrs (_: c: c.drvPath)'"
LIVE_ATTRS = ("nix eval --raw .#liveChecks --apply 'l: toString (builtins.concatLists (builtins.attrValues "
              "(builtins.mapAttrs (h: v: map (n: \".#liveChecks.${h}.${n}\") (builtins.attrNames v)) l)))'")
RULES = re.compile(r"modules/homelab/monitoring/(?:rules|dashboards)/.+")
MONITORING = ["monitoring-rules-tests", "grafana-dashboards", "grafana-workers", "grafana-dashboard-removal",
              "grafana-alert-limits"]
SCANNED = re.compile(r"(?:flake-modules|lib)/.+\.nix")
PKG_FILE = re.compile(r"flake-modules/pkgs-dir\.nix|pkgs/[^/]+/.+")
PKGS = "legacyPackages.x86_64-linux.pkgsDir"
TESTS = re.compile(r"(?:.*/)?(?:tests?/.+|test[-_][^/]+|[^/]+[-_]tests?\.[A-Za-z]+)|flake-modules/[^/]+\.nix")
TEST_FILE = re.compile(r"flake-modules/[^/]+-(?:check|checks|test)\.nix|tests/[^/]+\.nix|scripts/test[-_][^/]+")
CONSUMER = "nix eval --raw .#nixosConfigurations.acer-swift.config.system.build.toplevel.drvPath"
HOSTS = "nix eval --option builders '' --json {ref}#nixosConfigurations --apply builtins.attrNames"
NO_HOST = re.compile(r"tests/.+|flake-modules/[^/]+-check\.nix|scripts/test-[^/]+\.py|scripts/glue-ratchet/.+|\.github/.+")
HOST_DIR = re.compile(r"hosts/([^/]+)/(?!ssh_known_hosts$).+")
TOPLEVEL = "nix eval --option builders '' --raw {ref}#nixosConfigurations.{host}.config.system.build.toplevel.drvPath"
ABSENT = ("let c = (builtins.getFlake {ref}).checks.x86_64-linux; names = builtins.attrNames c; "
          "in builtins.filter (n: !(builtins.elem n names)) {names}")
OUTPUTS = ("let f = builtins.getFlake {ref}; c = f.checks.x86_64-linux; p = f.{pkgs}; t = x: let v = {{ inherit (x) "
           "drvPath; out = x.outPath; }}; r = builtins.tryEval (builtins.deepSeq v v); in if r.success then r.value else null; "
           "in {{ {body} }}")
PUSH_LINTS = (("lint-marker-grammar", ["scripts/lint-marker-grammar.py", "--base", "origin/main"]),
              ("deploy-rs-pins", ["scripts/deploy-rs-pins.py"]))
LINT_SEC = 300
STATUS_MAX = 140
CHUNK = 6
CHUNK_SEC = 600
PART = 4
PART_SEC = 1800
DECLARED = "nix eval --option builders '' --json .#liveChecks --apply 'builtins.mapAttrs (_: builtins.attrNames)'"
LIVE_LINE = re.compile(r"^Live-check:[ \t]*([a-z0-9][a-z0-9-]*)(?:\.(?:[ \t].*)?)?[ \t\r]*$", re.MULTILINE)
AUTHOR = "sammasak"
GRADED = re.compile(r"^Grade: (10|[0-9])/10 \(head ([0-9a-f]{7,40})\)", re.M)
GH_SEC = 120
GRADES: dict[int, str] = {}
MAIN_TOPS = Path.home() / ".cache" / "prove-pr" / "main-toplevels.json"
GREEN = MAIN_TOPS.parent / "green-trees.json"
TOPS = {"evaluated": 0, "reused": 0, "built": 0, "tree_reused": 0}
PROSE = re.compile(r"(?!(?:.*/)?(?:\.claude|skills|agents)/|(?:.*/)?(?:CLAUDE|AGENTS)\.md$|docs/factory-states\.md$)"
                   r"(?:README\.md|CHANGELOG\.md|docs/.*\.md|dashboards/.*\.json)")
_spec = importlib.util.spec_from_file_location(
    "lane", Path(__file__).resolve().parent.parent / "pkgs/nixpkgs-weekly-lane/nixpkgs_weekly_lane.py")
assert _spec is not None and _spec.loader is not None
lane = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lane)
_spec = importlib.util.spec_from_file_location("hosts_table", Path(__file__).resolve().parent / "hosts-table.py")
assert _spec is not None and _spec.loader is not None
hosts_table = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hosts_table)
_spec = importlib.util.spec_from_file_location(
    "factory_pick", Path(__file__).resolve().parent.parent / "pkgs/factory-pick/factory_pick.py")
assert _spec is not None and _spec.loader is not None
pick = sys.modules["factory_pick"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pick)


def git(clone: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(clone), *IDENT, *args], capture_output=True, text=True)


def fetched(clone: Path, prs: list[int]) -> subprocess.CompletedProcess[str]:
    new = [n for n in prs if git(clone, "rev-parse", "-q", "--verify", f"refs/prove/{n}").returncode]
    return git(clone, "fetch", "-q", "origin", *(f"refs/pull/{n}/head:refs/prove/{n}" for n in new)) if new else \
        subprocess.CompletedProcess([], 0, "", "")


def stack(clone: Path, prs: list[int], kept: list[int] | None = None) -> int:
    fetch = fetched(clone, prs)
    if fetch.returncode:
        print(f"fetch failed: {fetch.stderr.strip()}", file=sys.stderr)
        return 9
    running = git(clone, "rev-parse", "origin/main").stdout.strip()
    print(f"main={running}")
    for n in prs:
        head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
        tree = git(clone, "merge-tree", "--write-tree", running, head)
        if tree.returncode:
            print(f"conflict: #{n} head={head} does not merge onto the stack before it")
            print(tree.stdout.strip())
            if kept is None:
                return 8
            print(f"set aside: #{n}, proved alone after the stack")
            continue
        if kept is not None:
            kept.append(n)
        t = tree.stdout.split()[0]
        running = git(clone, "commit-tree", t, "-p", running, "-p", head, "-m", f"proof #{n}").stdout.strip()
        print(f"#{n} head={head} merge={running} tree={t}")
    return git(clone, "checkout", "-q", running).returncode and 9


def expired() -> bool:
    return time.monotonic() >= DEADLINE


def bounded(lock: str | None, cmd: str) -> list[str]:
    left = max(1, math.ceil(DEADLINE - time.monotonic()))
    m = re.match(r"timeout -k 30 (\d+) ", cmd)
    inner = f"timeout -k 30 {min(int(m.group(1)), left)} {cmd[m.end():]}" if m else \
        f"timeout -k 30 {left} bash -c {shlex.quote(cmd)}"
    return ["timeout", "-k", "30", str(left), *(["flock", "-o", lock] if lock else []), "bash", "-c", inner]


def defined(text: str, names: list[str]) -> list[tuple[int, str]]:
    return [(i, m.group(1)) for i, ln in enumerate(text.splitlines())
            if (m := re.match(r'\s*"?([A-Za-z0-9_-]+)"?\s*=', ln)) and m.group(1) in names]


def stage_floor(clone: Path) -> int:
    p = git(clone, "diff", "--no-renames", "--name-status", "origin/main", "HEAD")
    rows = [ln.split("\t") for ln in p.stdout.splitlines()]
    return 4 if p.returncode or any(pick.PROTECTED.fullmatch(r[-1]) or pick.FLOOR.fullmatch(r[-1])
                                    or r[0] == "D" and TESTS.fullmatch(r[-1]) for r in rows) else 1


def task_of(clone: Path, path: str) -> set[str]:
    devenv = clone / "devenv.nix"
    lines = devenv.read_text().splitlines() if devenv.is_file() else []
    found = set()
    for i, ln in enumerate(lines):
        if path in ln and not ln.lstrip().startswith("#") and (b := next((m.group(1) for ln2 in reversed(lines[:i + 1])
                                      if (m := re.match(r"  ([A-Za-z0-9_]+) =", ln2))), None)):
            found |= {f"devenv:{shlex.quote(t)}" for t in re.findall(
                rf'"([^"]+)" =\s*task\s+"(?:[^"\\]|\\.)*"\s+{b}\s*;', "\n".join(lines))}
    return found


def named_by(path: str) -> re.Pattern[str]:
    stem = re.fullmatch(r"scripts/test-(.+)\.py", path)
    pkg = re.fullmatch(r"(pkgs/[^/]+)/.+", path)
    return re.compile("|".join([rf"(?<![\w.-]){re.escape(path)}(?![\w-]|\.\w)", *([rf'\btest "{re.escape(stem.group(1))}"'] if stem else []),
                                *([re.escape(pkg.group(1)) + r"(?![\w.-])"] if pkg else [])]))


def mapped(clone: Path, path: str, owners: dict[str, list[str]], drvs: set[str]) -> set[str]:
    names = {n for own in owners.values() for n in own}
    scan = {"check-out-constant"} & names if SCANNED.fullmatch(path) else set()
    if path in owners or path in FLAKE or path == "flake-modules/live-checks.nix":
        return drvs if path in FLAKE else (set(owners[path]) if path in owners else {LIVE}) | scan
    found = {n if n in names else f"{n} (no check)" for n in MONITORING} if RULES.fullmatch(path) else set()
    stem, refs = re.fullmatch(r"scripts/test-(.+)\.py", path), named_by(path)
    for module in sorted((clone / "flake-modules").glob("*.nix")):
        rel = str(module.relative_to(clone))
        lines = module.read_text().splitlines()
        defs = defined("\n".join(lines), owners.get(rel, []))
        for i, ln in enumerate(lines):
            if refs.search(ln) and not ln.lstrip().startswith("#"):
                at = next((n for j, n in reversed(defs) if j <= i and inside(lines, j, i)), None)
                found |= {at} if at else set(owners.get(rel, [])) or {f"{rel}:{i + 1} (no check)"}
    return found | scan | (task_of(clone, path) if stem else set())


def drv_diff(clone: Path, timeout: int, attr: str) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    ref = f"git+file://{clone.resolve()}?rev={git(clone, 'rev-parse', 'origin/main').stdout.strip()}"
    sides: list[dict[str, str]] = []
    for r in (ref, "."):
        cmd = f"timeout -k 30 {timeout} " + DRVS.format(ref=shlex.quote(r), attr=attr)
        p = subprocess.run(bounded(None, cmd), cwd=clone, capture_output=True, text=True)
        ok = not p.returncode and p.stdout.lstrip().startswith("{")
        print(f"[{cmd}] rc={p.returncode}" + "".join(f"\n{ln}" for ln in p.stderr.splitlines()[-8:] * (not ok)))
        if not ok:
            return None, None
        sides.append(json.loads(p.stdout))
    return sides[0], sides[1]


def shared(clone: Path, d: str) -> bool:
    return git(clone, "grep", "-qF", f"hosts/{d}/", "--", "*.nix", f":!hosts/{d}/", ":!tests/",
               ":!flake-modules/*-check.nix").returncode != 1


def reach(clone: Path, paths: list[str], names: list[str]) -> tuple[str, list[str]]:
    dirs = {d: n for n, d in hosts_table.read_entries(str(clone / "flake-modules/hosts.nix"))}
    own = {dirs.get(m.group(1)) if (m := HOST_DIR.fullmatch(f)) and not shared(clone, m.group(1)) else None
           for f in paths}
    if len(own) == 1 and (one := own.pop()) in names:
        return "every changed path is under its own host directory", [one]
    return "a changed path any host may read", names


def toplevels(clone: Path, timeout: int) -> tuple[int, int, list[str], list[str]]:
    rev, _, key = git(clone, "rev-parse", "origin/main", "origin/main^{tree}").stdout.partition("\n")
    main, key = f"git+file://{clone.resolve()}?rev={rev.strip()}", key.strip()

    def ev(cmd: str) -> subprocess.CompletedProcess[str]:
        p = subprocess.run(bounded(None, f"timeout -k 30 {timeout} {cmd}"), cwd=clone, capture_output=True, text=True)
        print(f"[{cmd}] rc={p.returncode}" + "".join(f"\n{ln}" for ln in p.stderr.splitlines()[-8:] * bool(p.returncode)))
        return p

    def each(ref: str, names: list[str]) -> dict[str, str | None]:
        TOPS["evaluated"] += len(names)
        return {h: None if (p := ev(TOPLEVEL.format(ref=ref, host=h))).returncode else p.stdout.strip() for h in names}

    paths = git(clone, "diff", "--no-renames", "--name-only", "origin/main", "HEAD").stdout.split()
    if paths and all(NO_HOST.fullmatch(f) for f in paths):
        print("hosts chosen: no host reads any changed path: none")
        return 0, 0, [], []
    listed = ev(HOSTS.format(ref="."))
    try:
        names = json.loads(listed.stdout) if not listed.returncode else None
    except ValueError:
        names = None
    if not isinstance(names, list) or not names or not all(
            isinstance(h, str) and re.fullmatch(r"[A-Za-z0-9_-]+", h) for h in names):
        return 0, 0, ["the host list"], []
    why, names = reach(clone, paths, names)
    print(f"hosts chosen: {why}: {' '.join(names)}")
    tree = each(".", names)
    was: dict[str, str | None] = {h: d for h, d in recorded(key).items() if h in names}
    TOPS["reused"] += len(was)
    if was:
        print(f"main toplevels reused for main tree {key[:12]}: {' '.join(was)}")
    was |= each(shlex.quote(main), [h for h in names if h not in was])
    record(key, was)
    changed = [h for h, d in tree.items() if d is not None and was.get(h) != d]
    unknown = [f"host {h}, whose toplevel fails on main too" for h, d in tree.items() if d is None and was.get(h) is None]
    ok = sum(d is not None for d in tree.values())
    print(f"hosts: {ok}/{len(tree)} toplevel drvPaths evaluated, changed: {' '.join(changed) or 'none'}")
    return ok, len(tree), unknown, changed


def recorded(tree: str) -> dict[str, str]:
    try:
        r = json.loads(MAIN_TOPS.read_text())
    except (OSError, ValueError):
        return {}
    hosts = r.get("hosts") if isinstance(r, dict) and r.get("tree") == tree else None
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree) or not isinstance(hosts, dict):
        return {}
    return {h: d for h, d in hosts.items() if isinstance(d, str) and re.fullmatch(r"/nix/store/[^/\s]+\.drv", d)}


def record(tree: str, was: dict[str, str | None]) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree):
        return
    tmp = MAIN_TOPS.with_suffix(".tmp")
    try:
        MAIN_TOPS.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"tree": tree, "hosts": recorded(tree) | {h: d for h, d in was.items() if d}}))
        os.replace(tmp, MAIN_TOPS)
    except OSError as e:
        print(f"main toplevels not recorded: {e}")


def sound(e: object) -> bool:
    h, c = (e.get("hosts"), e.get("counts")) if isinstance(e, dict) else (None, None)
    return isinstance(e, dict) and isinstance(e.get("main"), str) \
        and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", e["main"]) is not None \
        and isinstance(h, list) and len(h) == 3 and all(type(x) is int and x >= 0 for x in h[:2]) \
        and isinstance(h[2], list) and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]+", x) for x in h[2]) \
        and isinstance(c, list) and len(c) == 2 and all(type(x) is int and x >= 0 for x in c)


def greens() -> dict[str, dict[str, Any]]:
    try:
        r = json.loads(GREEN.read_text())
    except (OSError, ValueError):
        return {}
    return {t: e for t, e in r.items() if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", t) and sound(e)} \
        if isinstance(r, dict) else {}


def remember(clone: Path, hosts: tuple[int, int, list[str]], counts: tuple[int, int, tuple[str, ...]]) -> None:
    got = git(clone, "rev-parse", "HEAD^{tree}", "origin/main").stdout.split()
    if len(got) != 2 or not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", g) for g in got):
        return
    tree, main = got
    kept = {t: e for t, e in greens().items() if t != tree}
    kept[tree] = {"main": main, "hosts": [hosts[0], hosts[1], list(hosts[2])], "counts": [counts[0], counts[1]]}
    tmp = GREEN.with_suffix(".tmp")
    try:
        GREEN.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(dict(list(kept.items())[-64:])))
        os.replace(tmp, GREEN)
    except OSError as e:
        print(f"green tree not recorded: {e}")


def reproved(clone: Path) -> tuple[str, tuple[int, int, list[str]] | None, tuple[int, int, tuple[str, ...]]] | None:
    tree = git(clone, "rev-parse", "HEAD^{tree}").stdout.strip()
    e = greens().get(tree)
    if e is None:
        return None
    old = e["main"]
    now, was = (git(clone, "diff", "--no-renames", "--name-only", b, "HEAD") for b in ("origin/main", old))
    why = ("its main is no ancestor of origin/main" if git(clone, "merge-base", "--is-ancestor", old, "origin/main").returncode
           else "a diff failed" if now.returncode or was.returncode
           else "origin/main's diff names a path the recorded diff does not"
           if not set(now.stdout.split()) <= set(was.stdout.split())
           else "a push lint failed" if ratchet(clone) or push_lints(clone) else "")
    if why:
        print(f"tree {tree[:12]} proved green on main {old[:12]}, proved again: {why}")
        return None
    print(f"stage-floor: {stage_floor(clone)}\ntree {tree[:12]} already proved green on main {old[:12]}: no check run")
    TOPS["tree_reused"] += 1
    return old[:12], (e["hosts"][0], e["hosts"][1], e["hosts"][2]), (e["counts"][0], e["counts"][1], ())


def prose(clone: Path) -> bool:
    changed = git(clone, "diff", "--no-renames", "--name-only", "origin/main", "HEAD").stdout.split()
    return bool(changed) and all(PROSE.fullmatch(f) for f in changed)


def invalid(paths: list[str]) -> set[str] | None:
    if not paths:
        return set()
    p = subprocess.run(["nix-store", "--check-validity", "--print-invalid", *paths], capture_output=True, text=True)
    return None if p.returncode else set(p.stdout.split())


def outputs(clone: Path, lock: str, timeout: int, labels: list[str]) -> tuple[list[str], list[str], int, int]:
    ref = f"git+file://{clone.resolve()}?rev={git(clone, 'rev-parse', 'HEAD').stdout.strip()}"
    asked = [n for n in labels if not n.startswith("pkg:")]
    if asked and not expired():
        expr = ABSENT.format(ref=json.dumps(ref), names="[ " + " ".join(map(json.dumps, asked)) + " ]")
        cmd = f"timeout -k 30 {CHUNK_SEC} nix eval --option builders '' --json --expr {shlex.quote(expr)}"
        p = subprocess.run(bounded(None, cmd), cwd=clone, capture_output=True, text=True)
        try:
            absent = json.loads(p.stdout) if not p.returncode else None
        except ValueError:
            absent = None
        print(f"[nix eval of the tree's check names for {len(asked)} selected] rc={p.returncode}"
              + "".join(f"\n{ln}" for ln in p.stderr.splitlines()[-8:] * (not isinstance(absent, list))))
        lacks = {n for n in absent if n in asked} if isinstance(absent, list) else set()
        for n in labels:
            if n in lacks:
                print(f"absent: {n}")
        labels = [n for n in labels if n not in lacks]
    results = dict[str, object]()
    for part in (labels[i:i + CHUNK] for i in range(0, len(labels), CHUNK) if not expired()):
        expr = OUTPUTS.format(ref=json.dumps(ref), pkgs=PKGS, body=" ".join(
            f"{json.dumps(n)} = t {'p' if n.startswith('pkg:') else 'c'}.{json.dumps(n.removeprefix('pkg:'))};"
            for n in part))
        cmd = f"timeout -k 30 {CHUNK_SEC} nix eval --option builders '' --json --expr {shlex.quote(expr)}"
        p = subprocess.run(bounded(None, cmd), cwd=clone, capture_output=True, text=True)
        try:
            got = json.loads(p.stdout) if not p.returncode else None
        except ValueError:
            got = None
        print(f"[nix eval of {len(part)} of {len(labels)} selected outputs] rc={p.returncode}"
              + "".join(f"\n{ln}" for ln in p.stderr.splitlines()[-8:] * (not isinstance(got, dict))))
        if isinstance(got, dict):
            results |= {n: got.get(n) for n in part}
    paths = {n: v["out"] for n, v in results.items() if isinstance(v, dict) and isinstance(v.get("out"), str)
             and isinstance(v.get("drvPath"), str)}
    drvs = {n: v["drvPath"] for n, v in results.items() if n in paths and isinstance(v, dict)}
    lost = [n for n in labels if n not in results]
    gone = invalid(list(paths.values()))
    todo = [n for n in paths if gone is None or paths[n] in gone]
    if todo and not expired():
        cmd = (f"timeout -k 30 {(limit := timeout * len(todo))} nix build --no-link --keep-going "
               + " ".join(shlex.quote(f"{drvs[n]}^*") for n in todo))
        b = subprocess.run(bounded(lock, cmd), cwd=clone, capture_output=True, text=True)
        print(f"[nix build --no-link --keep-going of {len(todo)} unbuilt] rc={b.returncode}"
              + (f" (timed out after {limit} s)" if b.returncode == 124 else "")
              + (" (the proof's total time limit)" if expired() else "")
              + "".join(f"\n{ln}" for ln in (b.stdout + b.stderr).splitlines()[-30:] * bool(b.returncode)))
    after = invalid([paths[n] for n in todo]) if todo else set()
    failed = [n for n in labels if n not in lost and (n not in paths or n in todo and (after is None or paths[n] in after))]
    for n in labels:
        print(f"{shown(n)}: {'UNKNOWN' if n in lost else 'FAILED' if n in failed else 'built' if n in todo else 'reused'}")
    TOPS["built"] += len(todo) - len(set(todo) & set(failed))
    return failed, lost, len(todo) - len(set(todo) & set(failed)), len(paths) - len(todo)


def live(clone: Path, repo: str, pr: int, timeout: int, changed: list[str]) -> str:
    try:
        body = subprocess.run(["gh", "api", f"repos/sammasak/{repo}/pulls/{pr}", "--jq", ".body"],
                              capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError) as e:
        print(f"live: the PR body unread ({e}): live=no")
        return "no:" + hashlib.sha256(b"unread").hexdigest()[:8]
    names = sorted(set(LIVE_LINE.findall(body)))
    digest = hashlib.sha256("\n".join(names).encode()).hexdigest()[:8]
    if not changed:
        return f"ok:{digest}"
    p = subprocess.run(bounded(None, f"timeout -k 30 {timeout} {DECLARED}"), cwd=clone, capture_output=True, text=True)
    try:
        declared = json.loads(p.stdout) if not p.returncode else None
    except ValueError:
        declared = None
    if not isinstance(declared, dict):
        print(f"live: [{DECLARED}] rc={p.returncode} read no liveChecks: live=no")
        return f"no:{digest}"
    own = {h: [n for n in names if n in (declared.get(h) or [])] for h in changed}
    fallback = [h for h in changed if not own[h] and any(own.values()) and "host-healthy" in (declared.get(h) or [])]
    print("\n".join(f"live: {h}: " + (", ".join(own[h]) if own[h] else "host-healthy (fallback: the Live-check names "
                                       "another changed host's check)" if h in fallback else
                                       f"no Live-check: line names a check liveChecks.{h} declares") for h in changed))
    return (f"{'no' if len(fallback) < sum(not v for v in own.values()) else 'ok'}:{digest}"
            + (f" fallback={len(fallback)}" if fallback else ""))


def inside(lines: list[str], start: int, at: int) -> bool:
    indent = len(lines[start]) - len(lines[start].lstrip())
    return all(len(ln) - len(ln.lstrip()) > indent or len(ln) - len(ln.lstrip()) == indent and ln.lstrip()[0] in "]})'"
               for ln in lines[start + 1:at + 1] if ln.strip())


def command(label: str, timeout: int) -> str:
    if label == LIVE:
        return f"timeout -k 30 {timeout} bash -c " + shlex.quote(
            f"a=$({LIVE_ATTRS}) && {{ [ -z \"$a\" ] || nix build --no-link $a; }}")
    return f"timeout -k 30 {timeout} devenv tasks run {label[7:]}"


def shown(label: str) -> str:
    return "the liveChecks packages" if label == LIVE else f"devenv tasks run {label[7:]}" \
        if label.startswith("devenv:") else f"{PKGS}.{label[4:]}" if label.startswith("pkg:") \
        else f"checks.x86_64-linux.{label}"


@functools.cache
def owners_of(clone: Path) -> dict[str, list[str]] | None:
    p = subprocess.run(bounded(None, CHECK_DEFS), cwd=clone, capture_output=True, text=True)
    if p.returncode:
        print(f"[{CHECK_DEFS}] rc={p.returncode}")
        print("\n".join(p.stderr.splitlines()[-8:]))
        return None
    owners: dict[str, list[str]] = {}
    for d in json.loads(p.stdout):
        owners.setdefault(re.sub(r"^/nix/store/[^/]+/|, via .*$", "", d["file"]), []).extend(d["names"])
    return owners


def imported(clone: Path, g: str) -> bool:
    stem = re.escape(Path(g).stem)
    return git(clone, "grep", "-qE", rf"^[[:space:]]*(from|import)[[:space:]]+{stem}([^A-Za-z0-9_]|$)", "--", "*.py").returncode != 1


def carries(clone: Path, old: str, labels: list[str], head: str = "") -> bool:
    fetched = git(clone, "rev-parse", "HEAD^2").stdout.strip()
    if not head or fetched != head:
        print(f"needs proof on new main: the fetched head {fetched[:12]} is not the proved head {head[:12] or 'unnamed'}")
        return False
    m1 = git(clone, "rev-parse", "--verify", "--quiet", f"{old}^{{commit}}").stdout.strip()
    base = git(clone, "merge-base", "HEAD^2", m1).stdout.strip() if m1 else ""
    diffs = [git(clone, "diff", "--no-renames", "--name-only", a, b)
             for a, b in ((base, "HEAD^2"), (base, "origin/main"), (m1, "origin/main"))]
    if not base or git(clone, "merge-base", "--is-ancestor", m1, "origin/main").returncode or any(
            d.returncode for d in diffs):
        print(f"needs proof on new main: main {old} is no ancestor of origin/main here, or a read failed")
        return False
    pr, went = set(diffs[0].stdout.split()), set(diffs[1].stdout.split() + diffs[2].stdout.split())
    owners = owners_of(clone) if labels else {}
    both = sorted(pr & went)
    hit = sorted(g for g in went if labels and owners is not None and (
        g in ("flake.nix", "flake.lock") or PKG_FILE.fullmatch(g) and any(n.startswith("pkg:") for n in labels)
        or g in ("devenv.nix", "devenv.lock", "devenv.yaml") and any(n.startswith("devenv:") for n in labels)
        or set(labels) & mapped(clone, g, owners, set())
        or re.fullmatch(r"(?:scripts|pkgs/[^/]+)/.+\.py", g) and (
            any(str(Path(f).parent) == str(Path(g).parent) for f in pr) or imported(clone, g))))
    if both or hit or owners is None:
        print(f"needs proof on new main: since {base[:12]} main changed {', '.join(both) or 'none'} of the PR's files "
              f"and {', '.join(hit) or 'none'} of its selected checks' inputs" + (", owners unread" * (owners is None)))
        return False
    print(f"carried from main {old}: main changed {len(went)} file(s) since {base[:12]}, none the PR's, none an input "
          f"of {', '.join(map(shown, labels)) or 'no selected check'}")
    return True


def moved(clone: Path, timeout: int) -> set[str] | None:
    was, now = drv_diff(clone, timeout, "checks.x86_64-linux")
    if was is None or now is None:
        return None
    hit = {n for n, d in now.items() if was.get(n) != d}
    print(f"flake: {len(hit)} of {len(now)} checks' drvPath differ from main's")
    return hit


def package_drvs(clone: Path, timeout: int) -> set[str] | None:
    was, now = drv_diff(clone, timeout, PKGS)
    return None if was is None or now is None else {f"pkg:{n}" for n, d in now.items() if was.get(n) != d}


def test_checks(clone: Path, timeout: int) -> tuple[list[str], list[str], int, list[str], list[str],
                                                               list[str]]:
    changed = git(clone, "diff", "--no-renames", "--name-only", "origin/main", "HEAD").stdout.split()
    held = {f for f in changed if TEST_FILE.fullmatch(f) or RULES.fullmatch(f) or re.fullmatch(
        r"flake-modules/[^/]+\.nix", f) and (clone / f).is_file() and "checks" in (clone / f).read_text()}
    unknown = [f for f in changed if f in held and not RULES.fullmatch(f) and not (clone / f).is_file()]
    for f in unknown:
        print(f"unmapped: {f} (deleted)")
    texts = [m.read_text() for m in (clone / "flake-modules").glob("*.nix")]
    changed = [f for f in changed if f not in unknown and (f in held or f in FLAKE or PKG_FILE.fullmatch(f) or SCANNED.fullmatch(
        f) and (clone / f).is_file() or any(named_by(f).search(t) for t in texts))]
    if not changed:
        return [], [], 0, unknown, [], []
    owners = owners_of(clone)
    if owners is None:
        return [], [], 1, unknown, [], []
    drvs = moved(clone, timeout) if set(changed) & set(FLAKE) else set()
    pkgs = package_drvs(clone, timeout) if any(PKG_FILE.fullmatch(f) for f in changed) else set()
    own, other = list[str](), list[str]()
    for f in changed:
        if PKG_FILE.fullmatch(f) and pkgs is None or f in FLAKE and drvs is None:
            print(f"unmapped: {f} (the {'pkgsDir drvPaths' if PKG_FILE.fullmatch(f) else "checks' drvPaths"} did not evaluate)")
            unknown.append(f)
            continue
        hit = sorted(mapped(clone, f, owners, drvs or set()) | (pkgs or set() if PKG_FILE.fullmatch(f) else set()))
        named = [h for h in hit if not h.endswith("(no check)")]
        if named and (f not in held or named == hit) and not (
                f in held and hit == ["check-out-constant"] and "check-out-constant" not in owners.get(f, [])
                and not PKG_FILE.fullmatch(f)):
            print(f"test {f} -> {', '.join(map(shown, named))}")
            (into := own if f in held else other).extend([h for h in named if h not in into])
        elif f in held and not hit:
            print(f"unreferenced: {f}, nothing selects it: pass")
        elif f in held:
            print(f"unmapped: {f} (maps to {len(hit)}: {', '.join(hit)})")
            unknown.append(f)
    store = list(dict.fromkeys(n for n in [*own, *other] if n != LIVE and not n.startswith("devenv:")))
    return [command(n, timeout) for n in own if n not in store], [
        command(n, timeout) for n in other if n not in own and n not in store], 0, unknown, [*own, *other], store


def checks(clone: Path, repo: str, cmds: list[str], lock: str, timeout: int, keep_going: bool = False,
           old: str = "", head: str = "") -> tuple[int, list[str], str, tuple[int, int, list[str]] | None,
                                                    tuple[int, int, tuple[str, ...]]]:
    env = dict(os.environ)
    if repo == "herman":
        env |= {"CARGO_PROFILE_DEV_DEBUG": "0",
                "CARGO_TARGET_DIR": str(Path.home() / ".cache" / "prove-pr" / "herman-target")}
    failed, unknown, extra, given = 0, list[str](), list[str](), [f"[{c}]" for c in cmds if c != PUSH_EVAL]
    changed = git(clone, "diff", "--no-renames", "--name-only", "origin/main", "HEAD").stdout.split()
    if repo == "nixos-config":
        print(f"stage-floor: {stage_floor(clone)}")
    if repo == "nixos-config" and prose(clone):
        print(f"prose-only: {len(changed)} changed file(s), each matching PROSE: no check run\nverdict: PASS")
        return 0, [], "", (0, 0, []), (0, 0, ())
    carried, built, reused, bad = "", 0, 0, list[str]()
    if old and repo != "nixos-config":
        print(f"needs proof on new main: {repo} has no path rules")
    if repo == "nixos-config":
        own, rest, failed, unknown, labels, store = test_checks(clone, timeout)
        if failed and not keep_going:
            print(f"stopped at the first failure, a selection eval; not run: {' '.join(map(shlex.quote, cmds))}")
        if old and (failed or unknown):
            print("needs proof on new main: the PR's checks could not be selected")
        elif old and carries(clone, old, labels, head):
            carried, own, rest, store = old[:12], [], [], []
        if store and (keep_going or not failed):
            bad, lost, built, reused = outputs(clone, lock, timeout, store)
            unknown += [f"{shown(n)}, whose eval failed or timed out" for n in lost]
            if bad and not keep_going:
                print(f"stopped at the first failure, {' '.join(bad)}; --keep-going runs the rest")
            failed |= bool(bad)
        extra, cmds = [*own, *rest], [*own, *cmds, *rest] if (keep_going or not failed) and not expired() else []
    for cmd in cmds:
        p = subprocess.run(bounded(lock, cmd), cwd=clone, env=env, capture_output=True, text=True)
        lines = (p.stdout + p.stderr).splitlines()
        built += cmd in extra and not p.returncode
        print(f"[{cmd}] rc={p.returncode}" + (f" (timed out after {timeout} s)" if p.returncode == 124 and cmd in extra else "")
              + (" (the proof's total time limit)" if expired() else ""))
        if repo in SUMMARY:
            print("\n".join([ln for ln in lines if SUMMARY[repo].search(ln)][-3:]))
        if p.returncode:
            failed = 1
            print("\n".join(lines[-30:]))
            if not keep_going:
                print(f"stopped at the first failure, [{cmd}] rc={p.returncode}; --keep-going runs the rest")
                break
        if expired():
            break
    hosts = None
    if expired():
        failed = 1
        print("stopped: the proof's total time limit was hit")
    elif repo == "nixos-config" and (keep_going or not failed):
        ok, total, more, changed = toplevels(clone, timeout)
        failed |= ok + len(more) < total
        unknown, hosts = [*unknown, *more], (ok, total, changed)
    if repo == "nixos-config":
        failed |= ratchet(clone) != 0
        red = push_lints(clone)
        failed |= bool(red)
        bad = [*bad, *red]
        named = f" ({', '.join(red)})" if red else ""
        print("verdict: " + (f"FAIL{named}" if failed else f"UNKNOWN, not run: {', '.join(unknown)}; --check ran: "
                             f"{' '.join(given) or 'none'}" if unknown else "PASS"))
    return failed, unknown, carried, hosts, (built, reused, tuple(bad))


def ratchet(clone: Path) -> int:
    p = subprocess.run(["python3", "scripts/lint_ratchet.py", "glue"], cwd=clone, capture_output=True, text=True)
    print(((p.stdout + p.stderr).strip().splitlines() or [""])[-1])
    print(f"ratchet rc={p.returncode}")
    return p.returncode


def push_lints(clone: Path) -> list[str]:
    red = []
    for name, argv in PUSH_LINTS:
        if not (clone / argv[0]).is_file():
            gone = git(clone, "cat-file", "-e", f"origin/main:{argv[0]}").returncode == 0
            print(f"{name}: not in the tree" + (f", but on main: {name} rc=missing" if gone else ", not run"))
            red += [name] * gone
            continue
        try:
            p = subprocess.run(["python3", *argv], cwd=clone, capture_output=True, text=True, timeout=LINT_SEC)
            rc, out = p.returncode, (p.stdout + p.stderr).strip().splitlines()
        except subprocess.TimeoutExpired:
            rc, out = 124, [f"timed out after {LINT_SEC} s"]
        print("\n".join(out[-10:]))
        print(f"{name} rc={rc}")
        if rc:
            red.append(name)
    return red


def gh(*args: str) -> object:
    p = subprocess.run(["gh", *args], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"gh {' '.join(args)} exited {p.returncode}: {p.stderr.strip()[-300:]}")
    return json.loads(p.stdout)


def descendants(pid: int) -> list[int]:
    try:
        kids = [int(k) for t in os.listdir(f"/proc/{pid}/task")
                for k in Path(f"/proc/{pid}/task/{t}/children").read_text().split()]
    except OSError:
        return []
    return [d for k in kids for d in (k, *descendants(k))]


def interrupted(*_: object) -> None:
    for pid in descendants(os.getpid()):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    raise KeyboardInterrupt


def shut(repo: str, prs: list[int]) -> list[tuple[int, str]]:
    out = []
    for n in prs:
        try:
            p = subprocess.run(["gh", "api", f"repos/sammasak/{repo}/pulls/{n}", "--jq", ".state"],
                               capture_output=True, text=True, timeout=60)
            state = p.stdout.strip() if not p.returncode else ""
        except subprocess.TimeoutExpired:
            state = ""
        if not state:
            print(f"prove-pr: #{n}'s state is unread, proved as an open PR", file=sys.stderr)
        elif state != "open":
            out.append((n, state))
    return out


def graded(slug: str, sha: str) -> list[str]:
    pulls = gh("api", f"repos/{slug}/commits/{sha}/pulls")
    merged = [pr for pr in pulls if pr.get("merged_at") and (pr.get("user") or {}).get("login") == AUTHOR] \
        if isinstance(pulls, list) else []
    if not merged:
        return [f"  - {sha[:12]} reached main without a PR: REFUSED"]
    rows = []
    for pr in merged:
        n, head = pr["number"], pr["head"]["sha"]
        view = gh("pr", "view", str(n), "-R", slug, "--json", "comments,files")
        assert isinstance(view, dict)
        files = [f["path"] for f in view["files"]]
        mine = [c for c in view["comments"] if (c.get("author") or {}).get("login") == AUTHOR]
        grades = [(m, c["body"]) for c in mine for m in GRADED.finditer(c["body"]) if head.startswith(m.group(2))]
        passing = bool(grades) and int(grades[-1][0].group(1)) >= 9
        if passing and pick.EVIDENCE.search(grades[-1][1]):
            rows.append(f"  - #{n} {grades[-1][0].group(0)}")
        elif files and all(PROSE.fullmatch(f) for f in files):
            rows.append(f"  - #{n} prose-only")
        else:
            rows.append(f"  - #{n} " + (f"{grades[-1][0].group(0)}: no Evidence: line, REFUSED" if passing else
                                        f"{grades[-1][0].group(0)}: below 9, REFUSED" if grades else
                                        f"no grade found on head {head[:12]}: REFUSED"))
    return rows


def comments(clone: Path, repo: str, n: int) -> list[str] | None:
    try:
        p = subprocess.run(["gh", "api", "--paginate", f"repos/sammasak/{repo}/issues/{n}/comments", "--jq",
                            f'.[] | select(.user.login == "{AUTHOR}") | .body | @json'], cwd=clone,
                           capture_output=True, text=True, timeout=GH_SEC)
        return None if p.returncode else [str(json.loads(ln)) for ln in p.stdout.splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def grade(bodies: list[str], sha: str) -> tuple[str, str]:
    at = [(i, m) for i, b in enumerate(bodies) for m in GRADED.finditer(b) if sha.startswith(m.group(2))]
    if not at:
        return f"no grade on head {sha[:12]}", ""
    i, m = at[-1]
    sig = re.search(r"\n\n-- (\S+)\s*$", bodies[i])
    claim = next((c for b in reversed(bodies[:i]) if (c := pick.CLAIM.fullmatch(b)) or b.startswith("Done:")), None)
    return ((f"the newest grade on head {sha[:12]} is {m.group(1)}/10" if int(m.group(1)) < 9
             else f"{m.group(0)} has no Evidence: line" if not pick.EVIDENCE.search(bodies[i])
             else f"{m.group(0)} is signed by {sig.group(1)}, not by the slot of the review claim it sits in"
             if sig and not (claim and claim.group(2) == "review" and claim.group(1) == sig.group(1)) else ""),
            f"{m.group(0)} " + (f"signed by {sig.group(1)}" if sig else "unsigned"))


def admitted(clone: Path, repo: str, n: int) -> str:
    head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
    files = git(clone, "diff", "--no-renames", "--name-only", f"origin/main...{head}").stdout.split()
    if files and all(PROSE.fullmatch(f) for f in files):
        print(f"grade: #{n} prose-only, {len(files)} changed file(s) each matching PROSE")
        return ""
    if not shutil.which("gh"):
        return "no gh on this host to read its grade"
    if (bodies := comments(clone, repo, n)) is None:
        return "its comments unread"
    why, seen = grade(bodies, head)
    signer = seen
    parents = git(clone, "rev-list", "--parents", "-n", "1", head).stdout.split()[1:]
    if why.startswith("no grade") and len(parents) == 2 and not (first := grade(bodies, parents[0]))[0]:
        remerge = git(clone, "show", "--remerge-diff", "--format=", head)
        up = git(clone, "merge-base", "--is-ancestor", parents[1], "origin/main").returncode
        print(f"grade: #{n} head {head[:12]} is a merge of first parent {parents[0][:12]} ({first[1]})\n"
              f"- `git rev-parse {head}^1` -> {parents[0]}\n"
              f"- `git merge-base --is-ancestor {parents[1]} origin/main` -> rc={up}\n"
              f"- `git show --remerge-diff --format= {head}` -> rc={remerge.returncode} "
              + ("empty" if not remerge.stdout else f"{len(remerge.stdout.splitlines())} lines"))
        why, seen = ("" if not up and not remerge.returncode and not remerge.stdout else
                     f"{why}, and its merge of main is no survival of the first parent's grade"), \
            f"{first[1]} on first parent {parents[0][:12]}, second parent on origin/main, remerge-diff empty"
        signer = first[1]
    if why:
        return why
    why, lists = linked(clone, repo, n, bodies)
    if why:
        return why
    slot = re.search(r"signed by (\S+)$", signer)
    if slot and any((c := pick.CLAIM.fullmatch(b)) and c.group(1) == slot.group(1) and c.group(2) in ("implement", "fix")
                    for b in (b for x in lists for b in x)):
        return f"graded by {slot.group(1)}, which holds an implement or fix claim on it or its issue"
    if why := unfreed(lists):
        return why
    print(f"grade: #{n} {seen}")
    GRADES[n] = seen
    return ""


def linked(clone: Path, repo: str, n: int, bodies: list[str]) -> tuple[str, list[list[str]]]:
    try:
        body = subprocess.run(["gh", "api", f"repos/sammasak/{repo}/pulls/{n}", "--jq", ".body"], capture_output=True,
                              text=True, timeout=GH_SEC, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return "its body unread, so its linked issue's claims are unread", []
    lists = [bodies]
    for m in sorted({int(k) for k in pick.LINK.findall(body)}):
        if (more := comments(clone, repo, m)) is None:
            return f"the comments of its linked issue #{m} unread", []
        lists.append(more)
    return "", lists


def unfreed(lists: list[list[str]]) -> str:
    for bodies in lists:
        at = [(i, c) for i, b in enumerate(bodies) if (c := pick.CLAIM.fullmatch(b))]
        if at and not any(b.split("\n", 1)[0].rstrip() == f"Freed: {at[-1][1].group(1)}" for b in bodies[at[-1][0] + 1:]):
            return f"the {at[-1][1].group(2)} claim of {at[-1][1].group(1)} has no Freed: after it"
    return ""


def refused(clone: Path, a: argparse.Namespace) -> list[int]:
    out = []
    for n in a.prs:
        if why := admitted(clone, a.repo, n):
            out.append(n)
            head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
            print(f"REFUSED: #{n} {why}: no check run")
            if shutil.which("gh"):
                try:
                    rc = subprocess.run(["gh", "api", "--silent", f"repos/sammasak/{a.repo}/statuses/{head}", "-f",
                                         "state=failure", "-f", "context=prove/pr-plus-main", "-f",
                                         f"description={f'REFUSED {why}'[:STATUS_MAX]}"], capture_output=True,
                                        text=True, timeout=GH_SEC).returncode
                except subprocess.TimeoutExpired:
                    rc = 124
                print(f"status prove/pr-plus-main failure on {head[:12]} rc={rc}")
    return out


def pin(clone: Path, n: int, cmds: list[str], lock: str) -> int:
    fetch = git(clone, "fetch", "-q", "origin", f"refs/pull/{n}/head:refs/prove/{n}")
    if fetch.returncode:
        print(f"fetch failed: {fetch.stderr.strip()}", file=sys.stderr)
        return 9
    head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
    parent = git(clone, "rev-parse", f"{head}^1").stdout.strip()
    files = git(clone, "diff", "--no-renames", "--name-only", parent, head).stdout.split()
    before, after = (git(clone, "show", f"{c}:flake.nix").stdout for c in (parent, head))
    names = re.findall(r'^\s*([A-Za-z0-9_-]+)\.url\s*=\s*"git\+', after, re.M)
    moves = [(k, lane.pin(before, k), lane.pin(after, k)) for k in names if lane.pin(before, k) != lane.pin(after, k)]
    if files == ["flake.lock"]:
        old_roots, new_roots = (lane.roots(git(clone, "show", f"{c}:flake.lock").stdout) for c in (parent, head))
        moved = sorted(k for k in old_roots.keys() | new_roots.keys() if old_roots.get(k) != new_roots.get(k))
        nodes = [nd for nd in (r.get(moved[0]) for r in (old_roots, new_roots))
                 if isinstance(nd, dict) and isinstance(nd.get("locked"), dict)] if len(moved) == 1 else []
        locked = [nd["locked"] for nd in nodes]
        same = [{**nd, "locked": {k: v for k, v in nd["locked"].items() if k not in VOLATILE}} for nd in nodes]
        if len(nodes) != 2 or lane.pin(after, moved[0]) or same[0] != same[1] \
                or not isinstance(same[1].get("original"), dict) or "rev" in same[1]["original"] \
                or not all(re.fullmatch(r"[0-9a-f]{40}", str(lk.get("rev", ""))) for lk in locked):
            print(f"#{n} is not a pin bump: it changes flake.lock and moves {len(moved)} root inputs' lock nodes")
            return 2
        name, url, ref, old, new = moved[0], locked[1].get("url", ""), locked[1].get("ref", "HEAD"), \
            locked[0]["rev"], locked[1]["rev"]
        lock_line = f"only flake.lock's {name} node changes; flake.nix pins no rev for it"
    elif sorted(files) != ["flake.lock", "flake.nix"] or len(moves) != 1 or None in moves[0]:
        print(f"#{n} is not a pin bump: it changes {', '.join(files)} and moves {len(moves)} ?rev= pins")
        return 2
    else:
        name, (url, ref, old, _), (_, _, new, _) = moves[0]
        lock_line = f"only flake.lock's {name} node and its rev= in flake.nix change"
    print(f"Pin bump #{n} head {head}: {name} {old} -> {new}")
    why = lane.refusal(str(clone), git(clone, "rev-parse", "origin/main").stdout.strip(), head, name,
                       new if files != ["flake.lock"] else "")
    if not why:
        locks = [json.loads(git(clone, "show", f"{c}:flake.lock").stdout) for c in (parent, head)]
        own = locks[1]["nodes"][locks[1]["root"]]["inputs"][name]
        nodes = [{k: v for k, v in lk["nodes"].items() if k != own} for lk in locks]
        why = None if nodes[0] == nodes[1] else f"changes a flake.lock node other than {name}'s own node {own}"
    if why:
        print(f"- REFUSED: the head {why}")
        return 1
    print(f"- Lock: {lock_line}; one commit on main {parent[:12]}.")
    m = re.fullmatch(r"ssh://git@github\.com/(sammasak/[A-Za-z0-9_.-]+?)(?:\.git)?", url)
    if not m or ref not in ("HEAD", "refs/heads/main"):
        print(f"- REFUSED: {url} at {ref} is not a sammasak repository's main")
        return 1
    slug = m.group(1)
    info = gh("api", f"repos/{slug}")
    if not isinstance(info, dict) or info.get("fork") is not False:
        print(f"- REFUSED: {slug} is a fork")
        return 1
    src = clone.parent / f"{clone.name}-{name}"
    shutil.rmtree(src, ignore_errors=True)
    try:
        if subprocess.run(["git", "clone", "-q", "--bare", url, str(src)], capture_output=True).returncode:
            print(f"clone of {url} failed", file=sys.stderr)
            return 9
        if git(src, "merge-base", "--is-ancestor", old, new).returncode:
            print(f"- REFUSED: {old[:12]} is not an ancestor of {new[:12]} in {slug}: a backward or sideways move")
            return 1
        trunk = git(src, "rev-list", "--first-parent", "HEAD").stdout.split()
        if new not in trunk:
            print(f"- REFUSED: {new[:12]} is not on {slug} origin/main's first-parent history")
            return 1
        print(f"- Ancestry in {slug}: `git merge-base --is-ancestor {old} {new}` rc=0; {new[:12]} is on origin/main's "
              "first-parent history.")
        listed = git(src, "rev-list", "--first-parent", "--reverse", f"{old}..{new}")
        if listed.returncode:
            print(f"- REFUSED: `git rev-list --first-parent {old}..{new}` rc={listed.returncode}")
            return 1
        span = listed.stdout.split()
        rows = [r for sha in span for r in graded(slug, sha)]
    finally:
        shutil.rmtree(src, ignore_errors=True)
    print(f"- Range {old[:12]}..{new[:12]} (first-parent, {len(span)} commits):", *rows, sep="\n")
    if any(r.endswith("REFUSED") for r in rows):
        return 1
    git(clone, "checkout", "-q", head)
    failed = 0
    for cmd in cmds or [CONSUMER]:
        p = subprocess.run(bounded(lock, cmd), cwd=clone, capture_output=True, text=True)
        print(f"- Consumer eval on head {head[:12]}: `{cmd}` rc={p.returncode}")
        print("\n".join((p.stdout.strip().splitlines() or [""])[-1:] + p.stderr.splitlines()[-8:] * bool(p.returncode)))
        failed |= p.returncode != 0
    return failed


def held_by_ancestor(lock: str) -> int | None:
    fd = os.open(lock, os.O_RDONLY | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return None
    except BlockingIOError:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    ident = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    holders = {int(c[4]) for c in (ln.split() for ln in Path("/proc/locks").read_text().splitlines())
               if len(c) > 5 and c[1] == "FLOCK" and c[5] == ident}
    pid = os.getpid()
    while pid > 1:
        if pid in holders:
            return pid
        pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    return None


def survives(clone: Path, slug: str, n: int, head: str, desc: str) -> None:
    parents = git(clone, "rev-list", "--parents", "-n", "1", head).stdout.split()[1:]
    if len(parents) != 2:
        return
    first, second = parents
    try:
        p = subprocess.run(["gh", "api", "--paginate", f"repos/{slug}/issues/{n}/comments", "--jq",
                            f'.[] | select(.user.login == "{AUTHOR}") | .body | @json'], capture_output=True, text=True,
                           timeout=GH_SEC)
        bodies = None if p.returncode else [str(json.loads(ln)) for ln in p.stdout.splitlines() if ln.strip()]
    except subprocess.TimeoutExpired:
        print(f"grade survives: unknown, the comment read ran over {GH_SEC}s")
        return
    except ValueError:
        bodies = None
    if bodies is None:
        print("grade survives: unknown, " + (f"the comment read exited {p.returncode}: {p.stderr.strip()[-300:]}"
                                             if p.returncode else "a comment line is not JSON"))
        return
    line = f"Grade survives: {first} -> {head}"
    grades = [m for b in bodies for m in GRADED.finditer(b) if first.startswith(m.group(2))]
    remerge = git(clone, "show", "--remerge-diff", "--format=", head)
    why = (f"none, no grade of 9 or more on first parent {first[:12]}" if not grades or int(grades[-1].group(1)) < 9
           else "already posted" if any((b.splitlines() or [""])[0] == line for b in bodies)
           else f"refused, second parent {second[:12]} is not on origin/main"
           if git(clone, "merge-base", "--is-ancestor", second, "origin/main").returncode
           else f"refused, remerge-diff rc={remerge.returncode}" if remerge.returncode
           else "refused, remerge-diff not empty (a hand-resolved merge needs a scoped re-grade)" if remerge.stdout
           else "")
    if why:
        print(f"grade survives: {why}")
        return
    body = (f"{line}\n- first parent: `git rev-parse {head}^1` -> {first}, graded {grades[-1].group(0)}\n"
            f"- second parent: `git merge-base --is-ancestor {second} origin/main` -> rc=0\n"
            f"- remerge-diff: `git show --remerge-diff --format= {head}` -> empty\n"
            f"- narrow check: prove/pr-plus-main success on {head[:12]} ({desc})")
    try:
        post = subprocess.run(["gh", "api", "--silent", "-X", "POST", f"repos/{slug}/issues/{n}/comments", "-f",
                               f"body={body}"],
                              capture_output=True, text=True, timeout=GH_SEC)
    except subprocess.TimeoutExpired:
        print(f"grade survives: post of {first[:12]} -> {head[:12]} ran over {GH_SEC}s, unknown")
        return
    print(f"grade survives: posted {first[:12]} -> {head[:12]} rc={post.returncode}"
          + (f"\n{post.stderr.strip()[-300:]}" if post.returncode else ""))


def failed_term(bad: tuple[str, ...], room: int) -> str:
    for k in range(len(bad), 0, -1):
        if len(term := f" failed={','.join([*bad[:k], *[f'+{len(bad) - k}'] * (k < len(bad))])}") <= room:
            return term
    return f" failed=+{len(bad)}"


def kept_green(repo: str, head: str, main: str) -> bool:
    try:
        p = subprocess.run(["gh", "api", f"repos/sammasak/{repo}/commits/{head}/statuses"], capture_output=True,
                           text=True, timeout=GH_SEC)
        got = json.loads(p.stdout) if not p.returncode else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    s = next((s for s in got if isinstance(s, dict) and s.get("context") == "prove/pr-plus-main"), None) \
        if isinstance(got, list) else None
    return isinstance(s, dict) and s.get("state") == "success" \
        and re.search(rf"(?:^| )main={main}(?: |$)", str(s.get("description"))) is not None


def statuses(clone: Path, a: argparse.Namespace, prs: list[int], rc: int, unknown: list[str], seconds: int,
             carried: str = "", hosts: tuple[int, int, list[str]] | None = None, members: int = 0,
             counts: tuple[int, int, tuple[str, ...]] = (0, 0, ()), reason: str = "") -> None:
    if not shutil.which("gh"):
        print("status: none posted, no gh on this host; rc is the checks' own")
        return
    main = git(clone, "rev-parse", "origin/main").stdout.strip()[:12]
    state = "failure" if rc or unknown or expired() else "success"
    top = f"refs/prove/{prs[0]}" if a.pin else "HEAD"
    tree = git(clone, "rev-parse", f"{top}^{{tree}}").stdout.strip()[:12]
    for n in prs:
        head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
        if expired() and kept_green(a.repo, head, main):
            print(f"status prove/pr-plus-main kept green on {head[:12]}: a timeout does not replace a success on main {main}")
            continue
        seen = f" live={live(clone, a.repo, n, a.timeout, hosts[2])}" if hosts and not expired() \
            else ""
        desc = (f"{f'TIMEOUT total={a.total}s ' if expired() else ''}{'UNKNOWN ' if unknown else ''}main={main} "
                f"{f'from={carried} ' if carried else ''}tree={tree} {seconds}s"
                f"{f' hosts={hosts[0]}/{hosts[1]}' if hosts else ''}{seen}"
                f"{f' built={counts[0]} reused={counts[1]}' if any(counts) else ''}")
        tail = f" batch={members}" if members else ""
        desc += (failed_term(counts[2], STATUS_MAX - len(desc + tail)) if counts[2] else "") + tail
        desc += f" push-eval={reason}"[:max(0, STATUS_MAX - len(desc))] if reason else ""
        p = subprocess.run(["gh", "api", "--silent", f"repos/sammasak/{a.repo}/statuses/{head}", "-f",
                            f"state={state}", "-f", "context=prove/pr-plus-main", "-f", f"description={desc}"],
                           capture_output=True, text=True)
        print(f"status prove/pr-plus-main {state} on {head[:12]} rc={p.returncode}"
              + (f"\n{p.stderr.strip()[-300:]}" if p.returncode else ""))
        if state == "success" and not p.returncode:
            survives(clone, f"sammasak/{a.repo}", n, head, desc)
            if not members:
                merge_line(clone, a, n, head, desc, tree)


def merge_line(clone: Path, a: argparse.Namespace, n: int, head: str, desc: str, tree: str) -> None:
    full = git(clone, "rev-parse", f"{'refs/prove/' + str(n) if a.pin else 'HEAD'}^{{tree}}").stdout.strip()
    main = git(clone, "rev-parse", "origin/main").stdout.strip()
    grade = "the pin-bump merge comment above" if a.pin else GRADES.get(n, "prose-only")
    print(f"merge comment:\nMerged by prove-pr's merge line on main {main}:\n- grade: {grade}\n"
          f"- proof: prove/pr-plus-main success on {head} ({desc})\n"
          f"- tree: `git merge-tree --write-tree origin/main {head}` must print {full} (tree={tree})")
    print(f"merge: git fetch -q origin main refs/pull/{n}/head && [ \"$(git merge-tree --write-tree origin/main {head})\" = {full} ] && "
          f"gh pr merge {n} -R sammasak/{a.repo} --squash --match-head-commit {head}")


def flake_prs(clone: Path, prs: list[int]) -> list[int]:
    return [n for n in prs if any(f in FLAKE for f in git(
        clone, "diff", "--no-renames", "--name-only", f"origin/main...refs/prove/{n}").stdout.split())]


def push_eval(clone: Path, a: argparse.Namespace) -> tuple[set[int], str]:
    global DEADLINE
    fetched(clone, a.prs)
    picked = flake_prs(clone, a.prs)
    if not picked:
        print("batch: push-eval skipped, no PR changes flake.nix or flake.lock")
        return set(), ""
    DEADLINE = time.monotonic() + a.total
    kept: list[int] = []
    rc = stack(clone, picked, kept)
    p = subprocess.run(bounded(a.lock, PUSH_EVAL), cwd=clone, capture_output=True, text=True) if not rc else None
    rc = p.returncode if p else rc
    print(f"batch: [{PUSH_EVAL}] on main and {' '.join(f'#{n}' for n in kept)} rc={rc}"
          + (" (its own time limit)" if expired() else ""))
    tail = (p.stdout + p.stderr).splitlines()[-30:] if p else []
    last = " ".join(next((ln for ln in reversed(tail) if ln.strip()), "").split())
    if p and rc:
        print("\n".join(tail))
    lost = set(picked) if rc else set(picked) - set(kept)
    why = ("a conflict, set aside" if not rc else "timeout" if rc == 124 or expired()
           else f"rc={rc}" + f" {last}" * bool(last) if p else f"rc={rc} the stack")
    if lost:
        print(f"batch: push-eval UNKNOWN for {' '.join(f'#{n}' for n in sorted(lost))}: {why}")
    return lost, why if lost else ""


def batch(clone: Path, a: argparse.Namespace, cmds: list[str]) -> int:
    global DEADLINE
    total, a.total = a.total, min(a.total, PART_SEC)
    dropped, failed = False, False
    lost, why = push_eval(clone, a) if PUSH_EVAL in cmds else (set[int](), "")
    cmds = [c for c in cmds if c != PUSH_EVAL]
    parts = [(a.prs[i:i + PART], True) for i in range(0, len(a.prs), PART)]
    while parts:
        part, fresh = parts.pop(0)
        start = time.monotonic()
        a.total = min(total, 900 + 450 * len(part))
        DEADLINE = start + a.total
        git(clone, "checkout", "-q", "-f", "--detach", "origin/main")
        git(clone, "clean", "-qfdx")
        kept: list[int] = []
        rc = stack(clone, part, kept if fresh else None)
        if rc == 9:
            return 9
        if fresh:
            parts += [([n], False) for n in part if n not in kept]
            part = kept
            if not part:
                continue
        elif rc == 8:
            if len(part) == 1:
                dropped = True
                print(f"dropped: #{part[0]} conflicts with main")
            else:
                parts[:0] = [(part[:len(part) // 2], False), (part[len(part) // 2:], False)]
            continue
        print(f"batch: proving {' '.join(f'#{n}' for n in part)}")
        if hit := None if cmds or a.repo != "nixos-config" else reproved(clone):
            rc, unknown, (carried, hosts, counts) = 0, list[str](), hit
        else:
            rc, unknown, carried, hosts, counts = checks(clone, a.repo, cmds, a.lock, a.timeout, a.keep_going)
            if not lost & set(part):
                green(clone, a, rc, unknown, carried, hosts, counts)
        if rc and len(part) > 1 and not expired():
            print(f"batch: {' '.join(f'#{n}' for n in part)} failed a check, split in two")
            parts[:0] = [(part[:len(part) // 2], False), (part[len(part) // 2:], False)]
            continue
        failed |= bool(rc)
        for group, more in (([n for n in part if n not in lost], []),
                            ([n for n in part if n in lost], ["push-eval, which failed or timed out"])):
            if group:
                statuses(clone, a, group, rc, unknown + more, round(time.monotonic() - start), carried, hosts, len(part),
                         counts, why if more else "")
    return 1 if failed else 8 if dropped else 0


def green(clone: Path, a: argparse.Namespace, rc: int, unknown: list[str], carried: str,
          hosts: tuple[int, int, list[str]] | None, counts: tuple[int, int, tuple[str, ...]]) -> None:
    if a.repo == "nixos-config" and not rc and not unknown and not carried and hosts is not None and not expired() \
            and not prose(clone):
        remember(clone, hosts, counts)


def report(clone: Path, a: argparse.Namespace, rc: int, unknown: list[str], seconds: int, carried: str = "",
           hosts: tuple[int, int, list[str]] | None = None,
           counts: tuple[int, int, tuple[str, ...]] = (0, 0, ())) -> int:
    main = git(clone, "rev-parse", "origin/main").stdout.strip()[:12]
    if rc in (0, 1) and a.batch:
        print("status: posted per proved part above")
    elif rc in (0, 1) and len(a.prs) > 1:
        print("status: none posted, a stack's tree is no single PR's")
    elif rc in (0, 1):
        statuses(clone, a, a.prs, rc, unknown, seconds, carried, hosts, 0, counts)
    print(f"prove-pr: rc={rc} main={main} seconds={seconds}{metric(a)}")
    return rc


def metric(a: argparse.Namespace) -> str:
    return (f" prs={len(a.prs)} batch={int(a.batch)} hosts_evaluated={TOPS['evaluated']} "
            f"hosts_reused={TOPS['reused']} built={TOPS['built']} tree_reused={TOPS['tree_reused']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--check", action="append", default=[],
                    help="a check command; herman defaults to its three; nixos-config runs push-eval with them")
    ap.add_argument("--remote", help="default git@github.com:sammasak/REPO.git")
    ap.add_argument("--workdir", default=str(Path.home() / "scratch"))
    ap.add_argument("--lock", default="/run/work-locks/heavy-work.lock")
    ap.add_argument("--proof-lock", default="/run/work-locks/prove-pr.lock",
                    help="held for the whole run without waiting; a second proof on this host exits 7")
    ap.add_argument("--timeout", type=int, default=1500, help="seconds for each test check once it holds the lock")
    ap.add_argument("--total", type=int, default=3600,
                    help="seconds for the whole proof, default %(default)s; past it no check starts and each status posted is a failure")
    ap.add_argument("--keep-going", action="store_true", help="run every check after a failure, not stop at the first")
    ap.add_argument("--pin", action="store_true", help="nixos-config, one PR: print the pin-bump merge comment")
    ap.add_argument("--carry", default="",
                    help="the main of the head's last passing proof: carry it to origin/main when the path rules allow")
    ap.add_argument("--head", default="", help="with --carry: the head whose proof passed; another fetched head is proved")
    ap.add_argument("--batch", action="store_true",
                    help="drop a PR that conflicts, prove the rest as one stack, post each member's status, bisect "
                         "a stack that does not pass")
    ap.add_argument("repo")
    ap.add_argument("prs", nargs="+", type=int)
    a = ap.parse_args()
    if a.batch and (a.pin or a.carry or len(set(a.prs)) != len(a.prs)):
        print("prove-pr: --batch takes distinct PRs, without --pin or --carry", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", a.repo):
        print(f"prove-pr: {a.repo!r} is not a repository name", file=sys.stderr)
        return 2
    if a.carry and (not re.fullmatch("[0-9a-f]{12,40}", a.carry) or a.pin or len(a.prs) != 1) or a.head and (
            not a.carry or not re.fullmatch("[0-9a-f]{40}", a.head)):
        print("prove-pr: --carry takes a 12 to 40 hex main and one PR, without --pin; --head a 40 hex sha with --carry",
              file=sys.stderr)
        return 2
    if a.pin and (a.repo != "nixos-config" or len(a.prs) != 1):
        print("prove-pr: --pin takes nixos-config and one PR", file=sys.stderr)
        return 2
    cmds = [PUSH_EVAL, *a.check] if a.repo == "nixos-config" else a.check or (HERMAN if a.repo == "herman" else [])
    if not cmds:
        print(f"prove-pr: no --check for {a.repo}", file=sys.stderr)
        return 2
    if a.pin and not shutil.which("gh"):
        print("prove-pr: --pin reads each range PR's grade with gh, and this host has none", file=sys.stderr)
        return 2
    if shutil.which("gh") and (gone := shut(a.repo, a.prs)):
        for n, state in gone:
            print(f"prove-pr: #{n} is {state}, not open: not proved, no status")
        if not a.batch or len(gone) == len(a.prs):
            return 3
        a.prs = [n for n in a.prs if n not in dict(gone)]
    if (holder := held_by_ancestor(a.lock)) is not None:
        print(f"prove-pr: {a.lock} is held by its own caller, pid {holder}; run it without the outer flock, it locks "
              "per check", file=sys.stderr)
        return 2
    try:
        fcntl.flock(os.open(a.proof_lock, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        print(f"prove-pr: no {a.proof_lock} here, so proofs on this host are not serialised", file=sys.stderr)
    except BlockingIOError:
        print(f"prove-pr: proof already running on {os.uname().nodename}")
        return 7
    global DEADLINE
    start = time.monotonic()
    DEADLINE = start + a.total
    workdir = Path(a.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    clone = workdir / f"prove-{a.repo}-{'-'.join(map(str, a.prs))}"
    shutil.rmtree(clone, ignore_errors=True)
    try:
        cloned = subprocess.run(["git", "clone", "-q", a.remote or f"git@github.com:sammasak/{a.repo}.git",
                                 str(clone)], capture_output=True, text=True)
        if cloned.returncode:
            print(f"clone failed: {cloned.stderr.strip()}", file=sys.stderr)
            return 9
        carried, hosts, counts, no = "", None, (0, 0, tuple[str, ...]()), list[int]()
        if not a.pin:
            fetch = fetched(clone, a.prs)
            if fetch.returncode:
                print(f"fetch failed: {fetch.stderr.strip()}", file=sys.stderr)
                return 9
            if no := refused(clone, a):
                if not a.batch or len(no) == len(a.prs):
                    print(f"prove-pr: rc=1 main={git(clone, 'rev-parse', 'origin/main').stdout.strip()[:12]} "
                          f"seconds={round(time.monotonic() - start)}{metric(a)}")
                    return 1
                a.prs = [n for n in a.prs if n not in no]
        if a.pin:
            try:
                rc, unknown = pin(clone, a.prs[0], a.check, a.lock), list[str]()
            except (RuntimeError, OSError) as e:
                print(f"prove-pr: {e}", file=sys.stderr)
                return 9
        elif a.batch:
            rc, unknown = batch(clone, a, cmds), list[str]()
            rc = 1 if no and rc != 9 else rc
        else:
            rc, unknown = stack(clone, a.prs), list[str]()
            if not rc and PUSH_EVAL in cmds and not flake_prs(clone, a.prs):
                print("single: push-eval skipped, no PR changes flake.nix or flake.lock")
                cmds = [c for c in cmds if c != PUSH_EVAL]
            if hit := None if rc or cmds or a.repo != "nixos-config" else reproved(clone):
                carried, hosts, counts = hit
            elif not rc:
                rc, unknown, carried, hosts, counts = checks(clone, a.repo, cmds, a.lock, a.timeout, a.keep_going,
                                                             a.carry, a.head)
                green(clone, a, rc, unknown, carried, hosts, counts)
        return report(clone, a, rc, unknown, round(time.monotonic() - start), carried, hosts, counts)
    finally:
        shutil.rmtree(clone, ignore_errors=True)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, interrupted)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("prove-pr: interrupted, every check it started sent SIGTERM, its clone deleted, no status")
        sys.exit(130)
