#!/usr/bin/env python3
"""The PR-plus-main proof for a merge comment (nixos-config#1863): a fresh clone of sammasak/REPO, each PR in order
merged onto origin/main by `git merge-tree --write-tree` and `git commit-tree`, the checks run once on the final tree,
each under the heavy-work lock, and for nixos-config nixos:push-eval first, then a `--rebuild` build of each check
that a changed test file (a flake-modules check or test module, a tests/*.nix, a scripts/test-*) maps to, every one
when it maps to several (#1888; a cache hit is not a run, each run bounded by --timeout once it holds the lock, an unmapped test file is
printed), and the glue ratchet. It prints main, then per PR its head, synthetic merge and tree, then each check with its
rc, and for nixos-config a last line `verdict: PASS`, `FAIL` or `UNKNOWN` (rc 0, a test file it could not run). herman
builds in a persistent per-host CARGO_TARGET_DIR, so the next proof is warm. It never pushes or merges and deletes only
its own clone, by its literal path.

With --pin (nixos-config, one PR, #1899) it prints the rule 2 pin-bump merge comment instead: the input moved by the
PR's one `?rev=` and its lock node, or by a flake.lock-only change of one root input's node when
flake.nix pins no rev for it (#1916) (the weekly lane's refusal rule), the ancestry and first-parent facts in a clone of
the sammasak input, each PR merged in the first-parent range with its newest grade on its own head or prose-only, and
the consumer eval on the PR head (default acer-swift's drvPath; it serves herman and carries the other tools).

Usage: prove-pr.py [--check CMD]... [--remote URL] [--workdir DIR] [--lock FILE] [--timeout S] [--pin] REPO N...
On a verdict (exit 0 or 1) for one PR it posts a prove/pr-plus-main commit status on its head (#1929), success or
failure, described `main=<sha12> tree=<sha12> <seconds>s`; an UNKNOWN verdict posts failure, described
`UNKNOWN main=...`, never success; a stack posts none, its tree is no single head's, nor does a host without gh. A
failed post is printed and leaves rc as the checks set it. Its last
line is `prove-pr: rc=N main=<sha12> seconds=S`.

Exit 0 all green, 1 a check failed or a pin fact is false, 2 bad usage, not a pin bump or its caller holds the lock,
8 a PR conflicts (named), 9 the clone, a fetch or a gh read failed.
"""

import argparse
import fcntl
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERMAN = ["devenv shell -- cargo test -p herman-app -p herman-ui --lib", "devenv tasks run herman:web-dist",
          "devenv tasks run herman:bundle-freshness"]
PUSH_EVAL = "devenv tasks run nixos:push-eval"
SUMMARY = {"herman": re.compile(r"^test result|wasm\.gz|gz ")}
IDENT = ["-c", "user.name=proof", "-c", "user.email=proof@localhost"]
VOLATILE = ("rev", "narHash", "lastModified", "revCount")
CHECK_NAMES = "nix eval --json .#checks.x86_64-linux --apply builtins.attrNames"
TEST_FILE = re.compile(r"flake-modules/[^/]+-(?:check|checks|test)\.nix|tests/[^/]+\.nix|scripts/test[-_][^/]+")
GENERATED = re.compile(r"mapAttrs'|nameValuePair|genAttrs|listToAttrs|^\s*\"[^\"\n]*\$\{[^\"\n]*\"\s*=", re.M)
CONSUMER = "nix eval --raw .#nixosConfigurations.acer-swift.config.system.build.toplevel.drvPath"
GRADE = re.compile(r"Grade: (\d+)/10 \(head ([0-9a-f]{7,40})\)")
PROSE = re.compile(r"(?!(?:.*/)?(?:\.claude|skills|agents)/|(?:.*/)?(?:CLAUDE|AGENTS)\.md$)"
                   r"(?:README\.md|CHANGELOG\.md|docs/.*\.md|dashboards/.*\.json)")
_spec = importlib.util.spec_from_file_location(
    "lane", Path(__file__).resolve().parent.parent / "pkgs/nixpkgs-weekly-lane/nixpkgs_weekly_lane.py")
assert _spec is not None and _spec.loader is not None
lane = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lane)


def git(clone: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(clone), *IDENT, *args], capture_output=True, text=True)


def stack(clone: Path, prs: list[int]) -> int:
    fetch = git(clone, "fetch", "-q", "origin", *(f"refs/pull/{n}/head:refs/prove/{n}" for n in prs))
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
            return 8
        t = tree.stdout.split()[0]
        running = git(clone, "commit-tree", t, "-p", running, "-p", head, "-m", f"proof #{n}").stdout.strip()
        print(f"#{n} head={head} merge={running} tree={t}")
    return git(clone, "checkout", "-q", running).returncode and 9


def rebuild(name: str, timeout: int) -> str:
    c = f".#checks.x86_64-linux.{name}"
    return f"timeout -k 30 {timeout} bash -c " + shlex.quote(
        f"if nix path-info {c} >/dev/null 2>&1; then nix build --no-link --rebuild {c}; else nix build --no-link {c}; fi")


def defined(text: str, names: list[str]) -> list[tuple[int, str]]:
    return [(i, m.group(1)) for i, ln in enumerate(text.splitlines())
            if (m := re.match(r'\s*"?([A-Za-z0-9_-]+)"?\s*=', ln)) and m.group(1) in names]


def mapped(clone: Path, path: str, names: list[str]) -> set[str]:
    if path.startswith("flake-modules/"):
        text = (clone / path).read_text()
        generated = {f"{path} (generated checks)"} if GENERATED.search(text) else set()
        return {n for _, n in defined(text, names)} | generated
    stem = re.fullmatch(r"scripts/test-(.+)\.py", path)
    refs = re.compile(re.escape(path) + (rf'|\btest "{re.escape(stem.group(1))}"' if stem else ""))
    found: set[str] = set()
    for module in sorted((clone / "flake-modules").glob("*.nix")):
        lines = module.read_text().splitlines()
        defs = defined("\n".join(lines), names)
        for i, ln in enumerate(lines):
            if refs.search(ln) and not ln.lstrip().startswith("#"):
                found.add(next((n for j, n in reversed(defs) if j <= i and inside(lines, j, i)),
                               f"{module.relative_to(clone)}:{i + 1} (no named check)"))
    return found


def inside(lines: list[str], start: int, at: int) -> bool:
    indent = len(lines[start]) - len(lines[start].lstrip())
    return all(len(ln) - len(ln.lstrip()) > indent or len(ln) - len(ln.lstrip()) == indent and ln.lstrip()[0] in "]})'"
               for ln in lines[start + 1:at + 1] if ln.strip())


def test_checks(clone: Path, lock: str, timeout: int) -> tuple[list[str], int, list[str]]:
    changed = [f for f in git(clone, "diff", "--name-only", "origin/main", "HEAD").stdout.split()
               if TEST_FILE.fullmatch(f) or re.fullmatch(r"flake-modules/[^/]+\.nix", f) and (clone / f).is_file()
               and "checks" in (clone / f).read_text()]
    unknown = [f for f in changed if not (clone / f).is_file()]
    for f in unknown:
        print(f"unmapped: {f} (deleted)")
        changed.remove(f)
    if not changed:
        return [], 0, unknown
    p = subprocess.run(["flock", "-o", lock, "bash", "-c", CHECK_NAMES], cwd=clone, capture_output=True, text=True)
    if p.returncode:
        print(f"[{CHECK_NAMES}] rc={p.returncode}")
        print("\n".join(p.stderr.splitlines()[-8:]))
        return [], 1, unknown
    names = json.loads(p.stdout)
    found: list[str] = []
    for f in changed:
        hit = sorted(mapped(clone, f, names))
        if hit and all(h in names for h in hit):
            print(f"test {f} -> {', '.join(f'checks.x86_64-linux.{h}' for h in hit)}")
            found += [h for h in hit if h not in found]
        else:
            print(f"unmapped: {f}" + (f" (maps to {len(hit)} checks: {', '.join(hit)})" if hit else ""))
            unknown.append(f)
    return [rebuild(n, timeout) for n in found], 0, unknown


def checks(clone: Path, repo: str, cmds: list[str], lock: str, timeout: int) -> tuple[int, list[str]]:
    env = dict(os.environ)
    if repo == "herman":
        env |= {"CARGO_PROFILE_DEV_DEBUG": "0",
                "CARGO_TARGET_DIR": str(Path.home() / ".cache" / "prove-pr" / "herman-target")}
    failed, unknown, extra, given = 0, list[str](), list[str](), [f"[{c}]" for c in cmds if c != PUSH_EVAL]
    if repo == "nixos-config":
        extra, failed, unknown = test_checks(clone, lock, timeout)
        cmds = [*cmds, *extra]
    for cmd in cmds:
        p = subprocess.run(["flock", "-o", lock, "bash", "-c", cmd], cwd=clone, env=env, capture_output=True,
                           text=True)
        lines = (p.stdout + p.stderr).splitlines()
        print(f"[{cmd}] rc={p.returncode}" + (f" (timed out after {timeout} s)" if p.returncode == 124 and cmd in extra else ""))
        if repo in SUMMARY:
            print("\n".join([ln for ln in lines if SUMMARY[repo].search(ln)][-3:]))
        if p.returncode:
            failed = 1
            print("\n".join(lines[-8:]))
    if repo == "nixos-config":
        p = subprocess.run(["python3", "scripts/lint_ratchet.py", "glue"], cwd=clone, capture_output=True, text=True)
        print(((p.stdout + p.stderr).strip().splitlines() or [""])[-1])
        print(f"ratchet rc={p.returncode}")
        failed |= p.returncode != 0
        print("verdict: " + ("FAIL" if failed else f"UNKNOWN, not run: {', '.join(unknown)}; --check ran: "
                             f"{' '.join(given) or 'none'}" if unknown else "PASS"))
    return failed, unknown


def gh(*args: str) -> object:
    p = subprocess.run(["gh", *args], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"gh {' '.join(args)} exited {p.returncode}: {p.stderr.strip()[-300:]}")
    return json.loads(p.stdout)


def graded(slug: str, sha: str) -> list[str]:
    pulls = gh("api", f"repos/{slug}/commits/{sha}/pulls")
    merged = [pr for pr in pulls if pr.get("merged_at")] if isinstance(pulls, list) else []
    if not merged:
        return [f"  - {sha[:12]} reached main without a PR: REFUSED"]
    rows = []
    for pr in merged:
        n, head = pr["number"], pr["head"]["sha"]
        view = gh("pr", "view", str(n), "-R", slug, "--json", "comments,files")
        assert isinstance(view, dict)
        files = [f["path"] for f in view["files"]]
        grades = [m for c in view["comments"] for m in GRADE.finditer(c["body"]) if head.startswith(m.group(2))]
        if grades and int(grades[-1].group(1)) >= 9:
            rows.append(f"  - #{n} {grades[-1].group(0)}")
        elif files and all(PROSE.fullmatch(f) for f in files):
            rows.append(f"  - #{n} prose-only")
        else:
            rows.append(f"  - #{n} " + (f"{grades[-1].group(0)}: below 9, REFUSED" if grades else
                                        f"no grade found on head {head[:12]}: REFUSED"))
    return rows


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
        p = subprocess.run(["flock", "-o", lock, "bash", "-c", cmd], cwd=clone, capture_output=True, text=True)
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


def report(clone: Path, a: argparse.Namespace, rc: int, unknown: list[str], seconds: int) -> int:
    main = git(clone, "rev-parse", "origin/main").stdout.strip()[:12]
    if rc in (0, 1) and len(a.prs) > 1:
        print("status: none posted, a stack's tree is no single PR's")
    elif rc in (0, 1) and not shutil.which("gh"):
        print("status: none posted, no gh on this host; rc is the checks' own")
    elif rc in (0, 1):
        state = "failure" if rc or unknown else "success"
        top = f"refs/prove/{a.prs[0]}" if a.pin else "HEAD"
        tree = git(clone, "rev-parse", f"{top}^{{tree}}").stdout.strip()[:12]
        for n in a.prs:
            head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
            p = subprocess.run(["gh", "api", "--silent", f"repos/sammasak/{a.repo}/statuses/{head}", "-f",
                                f"state={state}", "-f", "context=prove/pr-plus-main", "-f",
                                f"description={'UNKNOWN ' if unknown else ''}main={main} tree={tree} {seconds}s"],
                               capture_output=True, text=True)
            print(f"status prove/pr-plus-main {state} on {head[:12]} rc={p.returncode}"
                  + (f"\n{p.stderr.strip()[-300:]}" if p.returncode else ""))
    print(f"prove-pr: rc={rc} main={main} seconds={seconds}")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--check", action="append", default=[],
                    help="a check command; herman defaults to its three; nixos-config runs push-eval first")
    ap.add_argument("--remote", help="default git@github.com:sammasak/REPO.git")
    ap.add_argument("--workdir", default=str(Path.home() / "scratch"))
    ap.add_argument("--lock", default="/run/work-locks/heavy-work.lock")
    ap.add_argument("--timeout", type=int, default=1500, help="seconds for each test check once it holds the lock")
    ap.add_argument("--pin", action="store_true", help="nixos-config, one PR: print the pin-bump merge comment")
    ap.add_argument("repo")
    ap.add_argument("prs", nargs="+", type=int)
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", a.repo):
        print(f"prove-pr: {a.repo!r} is not a repository name", file=sys.stderr)
        return 2
    if a.pin and (a.repo != "nixos-config" or len(a.prs) != 1):
        print("prove-pr: --pin takes nixos-config and one PR", file=sys.stderr)
        return 2
    cmds = [PUSH_EVAL, *a.check] if a.repo == "nixos-config" else a.check or (HERMAN if a.repo == "herman" else [])
    if not cmds:
        print(f"prove-pr: no --check for {a.repo}", file=sys.stderr)
        return 2
    if (holder := held_by_ancestor(a.lock)) is not None:
        print(f"prove-pr: {a.lock} is held by its own caller, pid {holder}; run it without the outer flock, it locks "
              "per check", file=sys.stderr)
        return 2
    start = time.monotonic()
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
        if a.pin:
            try:
                rc, unknown = pin(clone, a.prs[0], a.check, a.lock), list[str]()
            except (RuntimeError, OSError) as e:
                print(f"prove-pr: {e}", file=sys.stderr)
                return 9
        else:
            rc, unknown = stack(clone, a.prs), list[str]()
            if not rc:
                rc, unknown = checks(clone, a.repo, cmds, a.lock, a.timeout)
        return report(clone, a, rc, unknown, round(time.monotonic() - start))
    finally:
        shutil.rmtree(clone, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
