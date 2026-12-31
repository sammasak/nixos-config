#!/usr/bin/env python3
"""The scheduled full gate on nixos-config's main as capped systemd units (modules/homelab/flake-check.nix).

flake-check due --repo URL --state DIR
    exit 0 when origin/main has moved past the last finished run, or that run was red and not yet retried, or (with
    --builders) it was green with hosts deferred and the builder window is now open; 1 skips (ExecCondition), and says
    why on stderr when git ls-remote failed. That last run gates only the deferred hosts, on the same head.
flake-check run --repo URL --state DIR --user NAME [--system S] [--devenv-task TASK...] [--in-window HOST...
                   --builders FILE] [--lock FILE [--lock-wait S] [--lock-yield Y]]
    one `systemd-run --wait --collect` unit at a time, the flock on FILE (the heavy-work lock) taken before the first
    unit and held across units (nixos-config#2073: taken per unit, each unit queued again behind every waiter) until
    it has been held Y seconds, 600 by default: then, between two units, it is let go for a second, so a waiter that
    queued meanwhile runs, and taken again before the next unit (nixos-config#2324 row 14: held 104 min, eight jobs
    starved); each take's wait goes to that unit's gate-step record's wait_seconds (a wait past S, 21600 by default,
    is step result=lock-timeout and a red gate), each in heavy.slice under MemoryMax=7G and no swap, as NAME:
    check-prepare (the worktree at main), check-<name> per flake check, check-toplevel-<host> per host (built when it
    is of S, else evaluated), check-devenv-<task> per devenv task; a check with an output reading `same-toplevel HOST
    PATH` fails step same-toplevel unless check-toplevel-HOST printed PATH (one toplevel per unit, not two in one
    evaluation); an --in-window host (one only its builder should build) whose builder window is shut (no FILE,
    the machines file nix's builders setting names) is built only when nothing would build here (`nix build --dry-run`):
    else its unit exits 3, recorded result=deferred, not red, and in state.json's green_deferred and the gate record's
    deferred count (a same-toplevel claim on it is deferred too); then the gate-step and gate records (mode=scheduled)
    and STATE/state.json in pkgs/daily-deploy's schema, both written as NAME when run as root. A red gate exits 0:
    state.json and the records carry it, so the service fails only when the host could not run the gate.
flake-check present --attr ATTR
    inside check-present-<name>, run unlocked before check-<name> under --lock: exit 0 printing ATTR's output paths
    when a dry run would build and fetch nothing (`nix build --dry-run --json`) and every output is in the store; the
    runner then lets the lock go if held, takes that as the check's pass, recorded lock=skipped, and runs no
    check-<name> (nixos-config#2267: a cache hit waits behind no build); exit 4 otherwise, a failed evaluation
    included, and check-<name> runs under the lock as before. A check-<name> that fails with "Shell did not start in
    time" or "Broken pipe" in the last lines of its stderr (the test driver lost its VM shell, nixos-config#2383) runs
    once more in the same lock hold; its gate-step record carries retried=1 and the second run's result.
flake-check host --tree DIR --host NAME --system S [--builders FILE]
    one host, inside its unit; with --builders, deferred (exit 3) when FILE is absent and its toplevel would build.
flake-check morning --repo URL --state DIR [--system S] [--max-jobs N] [--light-lock FILE] [--lock FILE] [--seed]
    the changed-only gate on origin/main, in the calling unit: the worktree at main, the checks' drvPaths evaluated
    under the light lock, each check whose drvPath has a pass in STATE/passes.tsv (drvPath, check, result, sha,
    seconds) reused, the rest built one at a time with --max-jobs N under the heavy lock and appended to the table;
    prints `gate=morning sha=SHA built=N reused=M result=pass|fail` and exits 0 on a red gate too;
    a failed ls-remote, clone or fetch prints `gate=morning sha=unknown built=0 reused=0 result=unknown` and exits 1;
    with no pass in the table it builds nothing, prints `gate=morning sha=SHA built=0 reused=0 result=unknown
    reason=no-baseline` and exits 0 (nixos-config#2546). With --seed it builds nothing: each check without a pass whose
    outputs are all valid in the local store (nix-store --check-validity, no build or substitution) gets a pass row,
    and it prints `gate=morning sha=SHA built=0 reused=N result=unknown reason=seeded`."""

from __future__ import annotations

import argparse
import collections
import contextlib
import fcntl
import json
import os
import pathlib
import pwd
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Collection, Iterator
from dataclasses import asdict, dataclass, field
from typing import IO

UNIT_PROPERTIES = (
    "--slice=heavy.slice",
    "-p", "MemoryMax=7G",
    "-p", "MemorySwapMax=0",
    "-p", "OOMScoreAdjust=600",
    "-p", "Nice=10",
    "-p", "RuntimeMaxSec=2h",
)
UNIT_CHARS = re.compile(r"[^A-Za-z0-9_.-]")
SAME_TOPLEVEL = re.compile(r"same-toplevel (\S+) (/nix/store/\S+)\n?")
BUILDS = re.compile(r"derivations? will be built")
WORK = re.compile(r"will be (built|fetched)")
LOST_SHELL = re.compile(r"Shell did not start in time|Broken pipe")
KEPT_LINES = 400
DEFERRED = 3
NEEDS_LOCK = 4
LOCK_WAIT = 21600
LOCK_TIMEOUT = -signal.SIGALRM
Lock = tuple[str, int]
LOCK_YIELD = 600
YIELD_GAP = 1.0
HELD: list[int] = []
HELD_SINCE: list[float] = []


@dataclass
class State:
    head: str = ""
    result: str = ""
    finished: float = 0.0
    seconds: float = 0.0
    step: str = ""
    check: str = ""
    green: str = ""
    behind_since: float = 0.0
    green_at: float = 0.0
    green_deferred: list[str] = field(default_factory=list)
    retried: bool = False
    failed: list[str] = field(default_factory=list)


@dataclass
class Unit:
    name: str
    step: str
    check: str
    argv: list[str]


def say(text: str) -> None:
    print(f"flake-check: {text}", file=sys.stderr, flush=True)


def load(path: pathlib.Path) -> State:
    try:
        raw = json.loads(path.read_text())
        return State(**{k: raw[k] for k in asdict(State()) if k in raw})
    except (OSError, ValueError, TypeError):
        return State()


def save(path: pathlib.Path, st: State, owner: pwd.struct_passwd | None) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(st), sort_keys=True) + "\n")
    if owner:
        os.chown(tmp, owner.pw_uid, owner.pw_gid)
    tmp.replace(path)


def main_head(repo: str) -> str:
    out = subprocess.run(["git", "ls-remote", repo, "refs/heads/main"], check=False, capture_output=True, text=True)
    if out.returncode != 0:
        why = out.stderr.strip().splitlines()[-1:] or [f"exit {out.returncode}"]
        raise SystemExit(f"flake-check: git ls-remote {repo} failed, no gate this time: {why[0]}")
    head = out.stdout.split()[0] if out.stdout.split() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise SystemExit(f"flake-check: no main head from {repo}")
    return head


def due(st: State, head: str, window: bool = False) -> bool:
    return head != st.head or (st.result == "fail" and not st.retried) or rerun(st, head, window)


def rerun(st: State, head: str, window: bool) -> bool:
    return window and head == st.head and st.result == "pass" and bool(st.green_deferred)


def window_open(builders: str | None) -> bool:
    return bool(builders) and pathlib.Path(str(builders)).exists()


def unit_name(kind: str, name: str) -> str:
    return f"check-{kind}{UNIT_CHARS.sub('_', name)}"


def expired(signum: int, frame: object) -> None:
    raise TimeoutError


def take(lock: Lock | None) -> float:
    """The seconds waited for the flock on lock, held until give_way or let_go lets it go: 0.0 while held, or
    without a lock; TimeoutError past its wait."""
    if not lock or HELD:
        return 0.0
    began = time.monotonic()
    fd = os.open(lock[0], os.O_RDONLY | os.O_CLOEXEC)
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(lock[1])
    fcntl.flock(fd, fcntl.LOCK_EX)
    signal.alarm(0)
    HELD.append(fd)
    HELD_SINCE[:] = [time.monotonic()]
    return time.monotonic() - began


def give_way(after: int) -> None:
    """Let the lock go for YIELD_GAP seconds once it has been held `after` seconds, so a waiter takes it; the next
    take() queues for it again."""
    if not HELD or time.monotonic() - HELD_SINCE[0] < after:
        return
    let_go()
    say(f"held the lock {after} s or more: letting waiters run before the next unit")
    time.sleep(YIELD_GAP)


def let_go() -> None:
    if HELD:
        fd = HELD.pop()
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def systemd_run(unit: Unit, user: str, tree: pathlib.Path, capture: bool,
                lock: Lock | None) -> tuple[subprocess.CompletedProcess[str], float]:
    argv = ["systemd-run", "--wait", "--collect", "--pipe", "-q", f"--unit={unit.name}", *UNIT_PROPERTIES,
            "-p", f"User={user}", f"--working-directory={tree}",
            "-E", f"HOME=/home/{user}", "-E", f"PATH={os.environ.get('PATH', '')}", "--", *unit.argv]
    try:
        waited = take(lock)
    except TimeoutError:
        assert lock
        say(f"{unit.name}: gave up after {lock[1]} s waiting for the lock {lock[0]}")
        return subprocess.CompletedProcess(argv, LOCK_TIMEOUT), float(lock[1])
    if not capture:
        return subprocess.run(argv, check=False, text=True), waited
    proc = subprocess.Popen(argv, text=True, errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    kept: collections.deque[str] = collections.deque(maxlen=KEPT_LINES)
    teed = threading.Thread(target=tee, args=(proc.stderr, kept))
    teed.start()
    stdout = proc.stdout.read() if proc.stdout else ""
    proc.wait()
    teed.join()
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, "".join(kept)), waited


def tee(stream: IO[str] | None, kept: collections.deque[str]) -> None:
    for line in stream or ():
        sys.stderr.write(line)
        sys.stderr.flush()
        kept.append(line)


def lost_shell(unit: Unit, out: subprocess.CompletedProcess[str]) -> bool:
    return unit.step == "nixos-flake-check" and out.returncode != 0 and bool(LOST_SHELL.search(out.stderr or ""))


def names(unit: Unit, user: str, tree: pathlib.Path, lock: Lock | None) -> list[str] | None:
    out, _ = systemd_run(unit, user, tree, True, lock)
    try:
        listed = json.loads(out.stdout) if out.returncode == 0 else None
    except ValueError:
        listed = None
    return [str(n) for n in listed] if isinstance(listed, list) else None


def record(owner: pwd.struct_passwd | None, kind: str, **fields: str) -> None:
    as_owner = ["setpriv", f"--reuid={owner.pw_uid}", f"--regid={owner.pw_gid}", "--init-groups"] if owner else []
    subprocess.run([*as_owner, "platform-record", kind, *(f"{k}={v}" for k, v in fields.items())], check=False)


def run(repo: str, state_dir: pathlib.Path, user: str, system: str, tasks: list[str], in_window: list[str],
        builders: str | None, lock: Lock | None, lock_yield: int = LOCK_YIELD) -> int:
    state_file, tree = state_dir / "state.json", state_dir / "tree"
    owner = pwd.getpwnam(user) if os.geteuid() == 0 else None
    head = main_head(repo)
    st = load(state_file)
    retry = head == st.head and st.result == "fail" and not st.retried
    again = rerun(st, head, window_open(builders))
    if not due(st, head, window_open(builders)):
        say(f"origin/main is {head[:12]}, gated already ({st.result}): nothing to run")
        return 0
    say(f"gate on origin/main {head[:12]}" + (" again, once: it was red" if retry else "")
        + (f", only the hosts deferred to the builder window, now open: {', '.join(st.green_deferred)}" if again
           else ""))
    start = time.monotonic()
    me = pathlib.Path(sys.argv[0]).resolve()
    prepare = Unit("check-prepare", "prepare", "", [str(me), "prepare", "--repo", repo, "--state", str(state_dir),
                                                       "--head", head])
    failed: list[tuple[str, str]] = []
    units: list[Unit] = []
    prepared, waited = systemd_run(prepare, user, state_dir, False, lock)
    queued = [waited]
    if prepared.returncode == LOCK_TIMEOUT:
        record(owner, "gate-step", gate="nixos-qa", step="prepare", check="", seconds="0", result="lock-timeout",
               head=head, wait_seconds=str(round(waited)))
    if prepared.returncode != 0:
        failed.append(("prepare", ""))
    else:
        checks = [] if again else names(Unit("check-list-checks", "list", "checks", [
            "nix", "eval", "--json", f".#checks.{system}", "--apply", "builtins.attrNames"]), user, tree, lock)
        hosts = list(st.green_deferred) if again else names(Unit("check-list-hosts", "list", "hosts", [
            "nix", "eval", "--json", ".#nixosConfigurations", "--apply", "builtins.attrNames"]), user, tree, lock)
        failed += [("list", what) for what, got in (("checks", checks), ("hosts", hosts)) if got is None]
        units += [Unit(unit_name("", c), "nixos-flake-check", c,
                       ["nix", "build", "--no-link", "--print-out-paths", f".#checks.{system}.{c}"])
                  for c in checks or []]
        units += [Unit(unit_name("toplevel-", h), "flake-check-host", h,
                       [str(me), "host", "--tree", str(tree), "--host", h, "--system", system,
                        *(["--builders", builders] if builders and h in in_window else [])]) for h in hosts or []]
        units += [Unit(unit_name("devenv-", t.removeprefix("nixos:")), t, "",
                       ["devenv", "tasks", "run", t]) for t in ([] if again else tasks)]
    printed: dict[tuple[str, str], list[str]] = {}
    deferred: list[str] = []
    for unit in units:
        give_way(lock_yield)
        t = time.monotonic()
        got = None
        if lock and unit.step == "nixos-flake-check":
            probe = Unit(unit_name("present-", unit.check), unit.step, unit.check,
                         [str(me), "present", "--attr", f".#checks.{system}.{unit.check}"])
            got, _ = systemd_run(probe, user, tree, True, None)
        skipped = got is not None and got.returncode == 0
        if got is not None and skipped:
            let_go()
            out, waited = got, 0.0
        else:
            out, waited = systemd_run(unit, user, tree, True, lock)
        retried = lost_shell(unit, out)
        if retried:
            say(f"{unit.name}: lost its VM shell, running it once more")
            out, _ = systemd_run(unit, user, tree, True, lock)
        print(out.stdout, end="", flush=True)
        ok = out.returncode == 0
        later = out.returncode == DEFERRED and unit.step == "flake-check-host"
        printed[unit.step, unit.check] = out.stdout.split() if ok else []
        record(owner, "gate-step", gate="nixos-qa", step=unit.step, check=unit.check,
               seconds=str(round(time.monotonic() - t - waited)),
               result="pass" if ok else "deferred" if later else "lock-timeout" if out.returncode == LOCK_TIMEOUT
               else "fail", head=head, wait_seconds=str(round(waited + (queued.pop() if queued else 0))),
               **({"lock": "skipped"} if skipped else {}), **({"retried": "1"} if retried else {}))
        if later:
            deferred.append(unit.check)
        elif not ok:
            failed.append((unit.step, unit.check))
    for (step, check), paths in printed.items():
        claims = [SAME_TOPLEVEL.fullmatch(pathlib.Path(p).read_text(errors="replace")[:4096]) for p in paths
                  if step == "nixos-flake-check" and pathlib.Path(p).is_file()]
        for claim in filter(None, claims):
            same = claim[2] in printed.get(("flake-check-host", claim[1]), [])
            later = not same and claim[1] in deferred
            record(owner, "gate-step", gate="nixos-qa", step="same-toplevel", check=check, seconds="0",
                   result="pass" if same else "deferred" if later else "fail", head=head)
            if not same and not later:
                failed.append(("same-toplevel", check))
    st.head, st.finished, st.seconds = head, time.time(), round(time.monotonic() - start)
    st.behind_since, st.retried = 0.0, retry
    if failed:
        st.result, (st.step, st.check) = "fail", failed[0]
        st.failed = ["\t".join(u) for u in failed]
    else:
        st.result, st.step, st.check, st.failed = "pass", "", "", []
        st.green, st.green_deferred = head, deferred
        st.green_at = st.green_at if again else st.finished - st.seconds
    save(state_file, st, owner)
    record(owner, "gate", gate="nixos-qa", seconds=str(st.seconds), result=st.result, sha=head[:12], mode="scheduled",
           deferred=str(len(deferred)), head=head, checkout="clean")
    say(f"{st.result} on {head[:12]} in {st.seconds:g} s, {len(units)} unit(s)"
        + (f", failed: {', '.join(s + (f' ({c})' if c else '') for s, c in failed)}" if failed else "")
        + (f", deferred to the builder window: {', '.join(deferred)}" if deferred else ""))
    return 0


def prepare(repo: str, state_dir: pathlib.Path, head: str) -> int:
    clone, tree = state_dir / "repo", state_dir / "tree"

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=clone, check=True)

    if not (clone / ".git").exists():
        subprocess.run(["git", "clone", "--quiet", "--no-checkout", repo, str(clone)], check=True)
    git("fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
    if tree.exists():
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=clone, check=False)
    git("worktree", "prune")
    git("worktree", "add", "--quiet", "--detach", str(tree), head)
    return 0


def present(attr: str) -> int:
    """Exit 0 printing attr's output paths when `nix build --dry-run --json` would build and fetch nothing and each
    output is in the store; else NEEDS_LOCK, a failed evaluation included, so the unit runs under the lock."""
    dry = subprocess.run(["nix", "build", "--dry-run", "--json", "--no-link", attr], check=False, capture_output=True,
                         text=True)
    try:
        outs = [p for d in json.loads(dry.stdout) for p in d["outputs"].values()] if dry.returncode == 0 else []
    except (ValueError, TypeError, KeyError, AttributeError):
        outs = []
    if WORK.search(dry.stderr) or not outs or not all(isinstance(p, str) and pathlib.Path(p).exists() for p in outs):
        return NEEDS_LOCK
    print("\n".join(outs))
    return 0


def host(tree: pathlib.Path, name: str, system: str, builders: str | None) -> int:
    attr = f"{tree}#nixosConfigurations.{name}"
    of = subprocess.run(["nix", "eval", "--raw", f"{attr}.pkgs.stdenv.hostPlatform.system"], check=False,
                        capture_output=True, text=True)
    if of.returncode != 0:
        print(of.stderr, file=sys.stderr)
        return 1
    toplevel = f"{attr}.config.system.build.toplevel"
    if of.stdout.strip() == system and builders and not pathlib.Path(builders).exists():
        dry = subprocess.run(["nix", "build", "--dry-run", "--no-link", toplevel], check=False, capture_output=True,
                             text=True)
        if dry.returncode != 0:
            print(dry.stderr, file=sys.stderr)
            return 1
        if BUILDS.search(dry.stderr):
            say(f"{name} would build here and its builder window is shut ({builders} absent): deferred")
            return DEFERRED
    argv = (["nix", "build", "--no-link", "--print-out-paths", toplevel] if of.stdout.strip() == system
            else ["nix", "eval", "--raw", f"{toplevel}.outPath"])
    return subprocess.run(argv, check=False).returncode


def passes(table: pathlib.Path) -> set[str]:
    try:
        rows = [line.split("\t") for line in table.read_text().splitlines()]
    except OSError:
        return set()
    return {r[0] for r in rows if len(r) == 5 and r[2] == "pass"}


def changed(drvs: dict[str, str], passed: Collection[str]) -> list[str]:
    return sorted(c for c, d in drvs.items() if d not in passed)


@contextlib.contextmanager
def flocked(path: str | None) -> Iterator[None]:
    if not path:
        yield
        return
    with open(path) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def valid(drv: str) -> bool:
    outs = subprocess.run(["nix-store", "--query", "--outputs", drv], check=False, capture_output=True, text=True)
    paths = outs.stdout.split()
    return (outs.returncode == 0 and bool(paths)
            and subprocess.run(["nix-store", "--check-validity", *paths], check=False,
                               capture_output=True).returncode == 0)


def morning(repo: str, state_dir: pathlib.Path, system: str, max_jobs: int, light: str | None,
            heavy: str | None, seed: bool = False) -> int:
    try:
        head = main_head(repo)
        prepare(repo, state_dir, head)
    except (SystemExit, subprocess.CalledProcessError):
        print("gate=morning sha=unknown built=0 reused=0 result=unknown", flush=True)
        raise
    tree, table = state_dir / "tree", state_dir / "passes.tsv"
    passed = passes(table)
    if not passed and not seed:
        print(f"gate=morning sha={head} built=0 reused=0 result=unknown reason=no-baseline", flush=True)
        return 0
    with flocked(light):
        out = subprocess.run(["nix", "eval", "--json", f".#checks.{system}", "--apply",
                              "builtins.mapAttrs (_: c: c.drvPath)"], cwd=tree, check=False, capture_output=True,
                             text=True)
    try:
        drvs = {str(k): str(v) for k, v in json.loads(out.stdout).items()} if out.returncode == 0 else None
    except (ValueError, AttributeError):
        drvs = None
    if drvs is None:
        print(out.stderr, file=sys.stderr)
        print(f"gate=morning sha={head} built=0 reused=0 result=fail", flush=True)
        return 0
    todo = changed(drvs, passed)
    if seed:
        seeded = [c for c in todo if valid(drvs[c])]
        with table.open("a") as f:
            f.writelines(f"{drvs[c]}\t{c}\tpass\t{head}\t0\n" for c in seeded)
        print(f"gate=morning sha={head} built=0 reused={len(seeded)} result=unknown reason=seeded", flush=True)
        return 0
    failed: list[str] = []
    with flocked(heavy if todo else None):
        for c in todo:
            t = time.monotonic()
            built = subprocess.run(["nix", "build", "--no-link", "--max-jobs", str(max_jobs), f"{drvs[c]}^*"],
                                   cwd=tree, check=False)
            result = "pass" if built.returncode == 0 else "fail"
            if built.returncode != 0:
                failed.append(c)
            with table.open("a") as f:
                f.write(f"{drvs[c]}\t{c}\t{result}\t{head}\t{round(time.monotonic() - t)}\n")
    if failed:
        say(f"failed: {', '.join(failed)}")
    print(f"gate=morning sha={head} built={len(todo)} reused={len(drvs) - len(todo)} "
          f"result={'fail' if failed else 'pass'}", flush=True)
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="flake-check")
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd in ("due", "run", "prepare"):
        s = sub.add_parser(cmd)
        s.add_argument("--repo", required=True)
        s.add_argument("--state", type=pathlib.Path, required=True)
        if cmd == "due":
            s.add_argument("--builders")
        if cmd == "run":
            s.add_argument("--user", required=True)
            s.add_argument("--system", default="x86_64-linux")
            s.add_argument("--devenv-task", action="append", default=[])
            s.add_argument("--in-window", action="append", default=[])
            s.add_argument("--lock")
            s.add_argument("--lock-wait", type=int, default=LOCK_WAIT)
            s.add_argument("--lock-yield", type=int, default=LOCK_YIELD)
            s.add_argument("--builders")
        if cmd == "prepare":
            s.add_argument("--head", required=True)
    pr = sub.add_parser("present")
    pr.add_argument("--attr", required=True)
    h = sub.add_parser("host")
    h.add_argument("--tree", type=pathlib.Path, required=True)
    h.add_argument("--host", required=True)
    h.add_argument("--system", required=True)
    h.add_argument("--builders")
    m = sub.add_parser("morning")
    m.add_argument("--repo", required=True)
    m.add_argument("--state", type=pathlib.Path, required=True)
    m.add_argument("--system", default="x86_64-linux")
    m.add_argument("--max-jobs", type=int, default=2)
    m.add_argument("--light-lock")
    m.add_argument("--lock")
    m.add_argument("--seed", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "due":
        return 0 if due(load(a.state / "state.json"), main_head(a.repo), window_open(a.builders)) else 1
    if a.cmd == "run":
        lock = (a.lock, a.lock_wait) if a.lock else None
        return run(a.repo, a.state, a.user, a.system, a.devenv_task, a.in_window, a.builders, lock, a.lock_yield)
    if a.cmd == "prepare":
        return prepare(a.repo, a.state, a.head)
    if a.cmd == "present":
        return present(a.attr)
    if a.cmd == "morning":
        return morning(a.repo, a.state, a.system, a.max_jobs, a.light_lock, a.lock, a.seed)
    return host(a.tree, a.host, a.system, a.builders)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
