#!/usr/bin/env python3
"""The scheduled full gate on nixos-config's main as capped systemd units (modules/homelab/flake-check.nix).

flake-check due --repo URL --state DIR
    exit 0 when origin/main has moved past the last finished run, or that run was red and not yet retried; 1 skips
    (ExecCondition), and says why on stderr when git ls-remote failed.
flake-check run --repo URL --state DIR --user NAME [--system S] [--devenv-task TASK...]
    one `systemd-run --wait --collect` unit at a time, each in heavy.slice under MemoryMax=7G and no swap, as NAME:
    check-prepare (the worktree at main), check-<name> per flake check, check-toplevel-<host> per host (built when it
    is of S, else evaluated), check-devenv-<task> per devenv task; a check whose output reads `same-toplevel HOST
    PATH` fails step same-toplevel unless check-toplevel-HOST printed PATH (one toplevel per unit, not two in one
    evaluation); then the gate-step and gate records (mode=scheduled)
    and STATE/state.json in pkgs/daily-deploy's schema, both written as NAME when run as root. A red gate exits 0:
    state.json and the records carry it, so the service fails only when the host could not run the gate.
flake-check host --tree DIR --host NAME --system S
    one host, inside its unit."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import pwd
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field

UNIT_PROPERTIES = (
    "--slice=heavy.slice",
    "-p", "MemoryMax=7G",
    "-p", "MemorySwapMax=0",
    "-p", "OOMScoreAdjust=600",
    "-p", "Nice=10",
    "-p", "RuntimeMaxSec=3h",
)
UNIT_CHARS = re.compile(r"[^A-Za-z0-9_.-]")
SAME_TOPLEVEL = re.compile(r"same-toplevel (\S+) (/nix/store/\S+)\n?")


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


def due(st: State, head: str) -> bool:
    return head != st.head or (st.result == "fail" and not st.retried)


def unit_name(kind: str, name: str) -> str:
    return f"check-{kind}{UNIT_CHARS.sub('_', name)}"


def systemd_run(unit: Unit, user: str, tree: pathlib.Path, capture: bool) -> subprocess.CompletedProcess[str]:
    argv = ["systemd-run", "--wait", "--collect", "--pipe", "-q", f"--unit={unit.name}", *UNIT_PROPERTIES,
            "-p", f"User={user}", f"--working-directory={tree}",
            "-E", f"HOME=/home/{user}", "-E", f"PATH={os.environ.get('PATH', '')}", "--", *unit.argv]
    return subprocess.run(argv, check=False, text=True, stdout=subprocess.PIPE if capture else None)


def names(unit: Unit, user: str, tree: pathlib.Path) -> list[str] | None:
    out = systemd_run(unit, user, tree, capture=True)
    try:
        listed = json.loads(out.stdout) if out.returncode == 0 else None
    except ValueError:
        listed = None
    return [str(n) for n in listed] if isinstance(listed, list) else None


def record(owner: pwd.struct_passwd | None, kind: str, **fields: str) -> None:
    as_owner = ["setpriv", f"--reuid={owner.pw_uid}", f"--regid={owner.pw_gid}", "--init-groups"] if owner else []
    subprocess.run([*as_owner, "platform-record", kind, *(f"{k}={v}" for k, v in fields.items())], check=False)


def run(repo: str, state_dir: pathlib.Path, user: str, system: str, tasks: list[str]) -> int:
    state_file, tree = state_dir / "state.json", state_dir / "tree"
    owner = pwd.getpwnam(user) if os.geteuid() == 0 else None
    head = main_head(repo)
    st = load(state_file)
    retry = head == st.head and st.result == "fail" and not st.retried
    if not due(st, head):
        say(f"origin/main is {head[:12]}, gated already ({st.result}): nothing to run")
        return 0
    say(f"gate on origin/main {head[:12]}" + (" again, once: it was red" if retry else ""))
    start = time.monotonic()
    me = pathlib.Path(sys.argv[0]).resolve()
    prepare = Unit("check-prepare", "prepare", "", [str(me), "prepare", "--repo", repo, "--state", str(state_dir),
                                                       "--head", head])
    failed: list[tuple[str, str]] = []
    units: list[Unit] = []
    if systemd_run(prepare, user, state_dir, capture=False).returncode != 0:
        failed.append(("prepare", ""))
    else:
        checks = names(Unit("check-list-checks", "list", "checks", ["nix", "eval", "--json", f".#checks.{system}",
                                                                      "--apply", "builtins.attrNames"]), user, tree)
        hosts = names(Unit("check-list-hosts", "list", "hosts", ["nix", "eval", "--json", ".#nixosConfigurations",
                                                                   "--apply", "builtins.attrNames"]), user, tree)
        failed += [("list", what) for what, got in (("checks", checks), ("hosts", hosts)) if got is None]
        units += [Unit(unit_name("", c), "nixos-flake-check", c,
                       ["nix", "build", "--no-link", "--print-out-paths", f".#checks.{system}.{c}"])
                  for c in checks or []]
        units += [Unit(unit_name("toplevel-", h), "flake-check-host", h,
                       [str(me), "host", "--tree", str(tree), "--host", h, "--system", system]) for h in hosts or []]
        units += [Unit(unit_name("devenv-", t.removeprefix("nixos:")), t, "",
                       ["devenv", "tasks", "run", t]) for t in tasks]
    printed: dict[tuple[str, str], str] = {}
    for unit in units:
        t = time.monotonic()
        out = systemd_run(unit, user, tree, capture=True)
        print(out.stdout, end="", flush=True)
        ok = out.returncode == 0
        printed[unit.step, unit.check] = out.stdout.strip().splitlines()[-1] if ok and out.stdout.strip() else ""
        record(owner, "gate-step", gate="nixos-qa", step=unit.step, check=unit.check,
               seconds=str(round(time.monotonic() - t)), result="pass" if ok else "fail", head=head)
        if not ok:
            failed.append((unit.step, unit.check))
    for (step, check), path in printed.items():
        out_file = pathlib.Path(path)
        claim = (SAME_TOPLEVEL.fullmatch(out_file.read_text(errors="replace")[:4096])
                 if step == "nixos-flake-check" and path and out_file.is_file() else None)
        if claim:
            same = printed.get(("flake-check-host", claim[1])) == claim[2]
            record(owner, "gate-step", gate="nixos-qa", step="same-toplevel", check=check, seconds="0",
                   result="pass" if same else "fail", head=head)
            if not same:
                failed.append(("same-toplevel", check))
    st.head, st.finished, st.seconds = head, time.time(), round(time.monotonic() - start)
    st.behind_since, st.retried = 0.0, retry
    if failed:
        st.result, (st.step, st.check) = "fail", failed[0]
        st.failed = ["\t".join(u) for u in failed]
    else:
        st.result, st.step, st.check, st.failed = "pass", "", "", []
        st.green, st.green_at, st.green_deferred = head, st.finished - st.seconds, []
    save(state_file, st, owner)
    record(owner, "gate", gate="nixos-qa", seconds=str(st.seconds), result=st.result, sha=head[:12], mode="scheduled",
           deferred="0", head=head, checkout="clean")
    say(f"{st.result} on {head[:12]} in {st.seconds:g} s, {len(units)} unit(s)"
        + (f", failed: {', '.join(s + (f' ({c})' if c else '') for s, c in failed)}" if failed else ""))
    return 0


def prepare(repo: str, state_dir: pathlib.Path, head: str) -> int:
    clone, tree = state_dir / "repo", state_dir / "tree"

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=clone, check=True)

    if not (clone / ".git").exists():
        subprocess.run(["git", "clone", "--quiet", "--no-checkout", repo, str(clone)], check=True)
    git("fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
    subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=clone, check=False)
    git("worktree", "prune")
    git("worktree", "add", "--quiet", "--detach", str(tree), head)
    return 0


def host(tree: pathlib.Path, name: str, system: str) -> int:
    attr = f"{tree}#nixosConfigurations.{name}"
    of = subprocess.run(["nix", "eval", "--raw", f"{attr}.pkgs.stdenv.hostPlatform.system"], check=False,
                        capture_output=True, text=True)
    if of.returncode != 0:
        print(of.stderr, file=sys.stderr)
        return 1
    toplevel = f"{attr}.config.system.build.toplevel"
    argv = (["nix", "build", "--no-link", "--print-out-paths", toplevel] if of.stdout.strip() == system
            else ["nix", "eval", "--raw", f"{toplevel}.outPath"])
    return subprocess.run(argv, check=False).returncode


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="flake-check")
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd in ("due", "run", "prepare"):
        s = sub.add_parser(cmd)
        s.add_argument("--repo", required=True)
        s.add_argument("--state", type=pathlib.Path, required=True)
        if cmd == "run":
            s.add_argument("--user", required=True)
            s.add_argument("--system", default="x86_64-linux")
            s.add_argument("--devenv-task", action="append", default=[])
        if cmd == "prepare":
            s.add_argument("--head", required=True)
    h = sub.add_parser("host")
    h.add_argument("--tree", type=pathlib.Path, required=True)
    h.add_argument("--host", required=True)
    h.add_argument("--system", required=True)
    a = p.parse_args(argv)
    if a.cmd == "due":
        return 0 if due(load(a.state / "state.json"), main_head(a.repo)) else 1
    if a.cmd == "run":
        return run(a.repo, a.state, a.user, a.system, a.devenv_task)
    if a.cmd == "prepare":
        return prepare(a.repo, a.state, a.head)
    return host(a.tree, a.host, a.system)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
