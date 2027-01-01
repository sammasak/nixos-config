#!/usr/bin/env python3
"""The condition and record of a per-host deploy unit on the deployer (#1514 step 20; S1 wires it).

deploy-due --repo URL HOST
    exit 0 when HOST is due: origin/main's head is not the sha recorded at HOST's last good deploy, or STATE/HOST.booted
    names a pre-boot sha whose staged PRs' live checks are owed, and the scheduled
    gate on GATE_HOST did not fail on exactly that head (an unreadable gate state does not block); that head, the one
    checked, goes to STATE/HOST.rev for --run. Exit 1, the reason on stderr, when it is not due or git ls-remote fails.
deploy-due --repo URL --follow LEAD --github OWNER/NAME HOST
    the same with LEAD's last good deploy (STATE/LEAD.sha) in place of main's head, so a batch reaches LEAD first and
    the others only the sha LEAD took (#2320: acer first): not due without one, or while gh does not say it is ahead
    of HOST's own (compare HOST.sha...LEAD.sha), so no host is moved back to an older sha; no HOST.sha is due.
deploy-due --canary UNIT
    exit 1 when UNIT is failed (a later host waits for the canary's next good deploy), else 0.
deploy-due --first-failure HOST
    the ExecCondition of deploy-HOST's failure pager: exit 0, page, when the pager has not finished since STATE/HOST.sha
    was written (its InactiveEnterTimestamp, kept across runs, 0 since boot) or that is unreadable; else exit 1, so a
    failure streak pages once, at its first failure after a good deploy, and once more after the deployer boots (#1876).
deploy-due --healthy HOST
    exit 0 when HOST is `running` and has no unit switch-to-configuration would count as failed (failed, or in
    auto-restart after a non-zero exit, which leaves is-system-running at `running`), or is `degraded` only by failed
    nixpkgs-weekly@, nixpkgs-weekly-pull@, nixpkgs-weekly-lane or input-bump-lane units, which
    switch-to-configuration resets before it switches and whose failure the lane already pages (#1686), or by another
    host's failed deploy-OTHER.service on the deployer, which says nothing of HOST (#1875); else exit 1, a
    skip, with one deploy record result=skipped (reason: HOST's state, or auto-restart), since a switch there exits 4
    and deploy-rs rolls it back (17 Dec 13:09). An unreadable state is a skip too.
deploy-due --reachable TARGET
    exit 0 when `ssh deploy@TARGET true` succeeds, else 1 with "down or asleep: skipped": an ExecCondition skips on 1 to
    254, and ssh's 255 would fail the unit instead (and page).
deploy-due --idle TARGET [--unit UNIT]
    exit 0 when TARGET is idle, else 1 with what keeps it busy. Idle, read in one `ssh deploy@TARGET`: no guest running
    (`machinectl list` empty: pausing or stopping them is the coordinator's step), no claude or pi process on the host
    or in a guest (/proc/*/comm, untruncated, as nix's .claude-wrapped or .pi-wrapped too), and no holder of
    /run/work-locks/heavy-work.lock (a /proc/locks line on its device and inode that is not a -> waiter); and UNIT here
    (the host's deploy) neither active nor activating. A failed ssh, a failed part or a reading without all its parts is
    busy, never idle.
deploy-due --pending HOST --target TARGET
    exit 0 when TARGET's booted kernel or systemd (/run/booted-system's links) is not its next boot's
    (/nix/var/nix/profiles/system's, through deploy-rs's activatable wrapper), all read in one `ssh deploy@TARGET`: a
    staged deploy waits for a reboot. When both agree it booted the staged deploy (a reboot or a wake), so
    STATE/HOST.boot goes, its pre-boot sha to STATE/HOST.booted, and it exits 1; a reading without all four exits 1
    and keeps it.
deploy-due --repo URL --head HOST
    print main's head as `git ls-remote` gives it now: what a due check of HOST without --follow checks and hands to
    --run.
deploy-due --run HOST --flake BASE --target TARGET [--build-on target|local] [--refuse-heavy] -- PREFIX...
    run PREFIX (the lane's flock and nix) with `run --inputs-from BASE?rev=SHA deploy-rs -- BASE?rev=SHA#HOST
    --skip-checks`, SHA from STATE/HOST.rev: the head the due check resolved with `git ls-remote` (fresh, never nix's
    fetcher cache, which serves `?ref=main` up to tarball-ttl old) and checked against the gate, as an immutable rev;
    exit 1 without a rev there. First, through PREFIX, the heavy builds to STATE/HOST.heavy: the derivations of HOST's
    toplevel at SHA, from one evaluation here, that are not preferLocalBuild and whose requested outputs neither the
    building store has (path-info) nor one of its substituters with a signature by a key it trusts (the narinfo's Sig
    key names, asked as User-Agent deploy-due: Cloudflare answers Python-urllib's default with 403, error code 1010),
    walked from the toplevel down only through derivations that build; "unknown" when a query fails. The
    building store is TARGET's (ssh-ng://deploy@TARGET) with HOST's substituters and keys, or with --build-on local
    (deploy-rs without remoteBuild) this host's, with its own (nix config show). `nix build --dry-run --store
    ssh-ng://` cannot give this: the target lacks the new .drv files, so it answers "don't know how to build" for the
    toplevel alone. That evaluation's toplevel drvPath goes to STATE/HOST.drv as "SHA DRV", none when it fails.
    --refuse-heavy exits 1 instead of deploying when the count is above 0 or unknown.
deploy-due --needs HOST --flake BASE --target TARGET [--build-on target|local] [--unit UNIT] [--node NODE]... -- PREFIX
    exit 0 without asking anything more when the building store (as for --run) already holds the output of
    deploy.nodes.HOST.profiles.system.path at STATE/HOST.rev, deploy-rs's activatable wrapper of the toplevel: then
    nothing builds, light derivations included, and no builder is needed (#2320: black-pi deploys a built closure
    while msi is off). Else, an unreadable store or evaluation included, exit 1 unless UNIT here is active and then each
    NODE answers ssh, in that order, so a closed builder window never contacts its builder; with UNIT inactive and
    --build-on local, exit 0 without asking a NODE when the --run walk from the profile's derivation (from the same
    evaluation) counts at most 12 derivations to build here and none heavy, each count logged, leaving
    STATE/HOST.emulate ("SHA SYSTEM") so that only then --run passes deploy-rs `-- --option extra-platforms SYSTEM`.
    PREFIX is the lane's flock and nix, as with --run, so the query never shares the deploy slice with a running deploy.
    Then when the candidate's systemd (its closure's `systemd` link, evaluated, so a remote-built
    host needs no local build) is not TARGET's /run/current-system/systemd, or its `kernel` link not
    /run/booted-system/kernel, deploy-rs gets --boot and nothing reboots: a live switch of PID 1 across systemd
    versions can fail both ways (17 Dec), and a reboot kills the guests' sessions, so the owner or coordinator picks
    the moment. A staged deploy writes STATE/HOST.boot ("OLD -> NEW: change", OLD the sha before the first staged
    deploy: the earlier .boot's, else STATE/HOST.booted's, else STATE/HOST.sha's, unknown without one), which pages
    "reboot pending" (the unit's OnSuccess) and makes --record say mode=boot; a live one moves its OLD to
    STATE/HOST.booted and removes it. When SHA is STATE/HOST.sha and STATE/HOST.booted names a sha, the rev already
    runs since its boot: after the count it deploys nothing and exits 0, so --live and --record follow. An unreadable
    link on either side exits 1 and deploys nothing.
deploy-due --repo URL --record HOST
    one platform `deploy` record (result=ok; prev, the first 7 of STATE/HOST.sha before it, none without one, so
    prev..sha is the batch it deployed, as in --healthy's and --record-failure's records; seconds since
    deploy-HOST.service's ExecStart began, so the deploy lane's wait counts and its conditions do not) for the rev
    --run deployed (STATE/HOST.rev), then that rev to STATE/HOST.sha;
    exit 1, writing no sha, when no rev was written, or the record fails or the journal refuses it
    (PLATFORM_RECORD_REQUIRE_JOURNAL=1), so the unit fails and the next run tries again. The record carries
    heavy_builds from STATE/HOST.heavy, "unknown" without one, and mode=boot while STATE/HOST.boot exists, else
    mode=switch, and live: fail, unknown or pass, the worst of the STATE/HOST.live entries for that rev, none
    without one. Before the sha, STATE/HOST.top gets "REV DRV PREV PREVDRV": DRV from STATE/HOST.drv when that names
    this rev and a store .drv, else unknown, and PREV, PREVDRV the sha STATE/HOST.sha held (kept as it is when that
    was this rev already) and the drvPath the old STATE/HOST.top gave that sha, unknown when it gave none;
    STATE/HOST.drv goes with STATE/HOST.heavy. A live switch whose entries for the rev are each pass or unknown from
    the PR's own Live-check line (cause "line", which reading it again gives again), at least one entry, also writes
    the rev to STATE/HOST.verified, the start of the next --live range.
    The gate's ssh has a connect timeout only: the unit's TimeoutStartSec bounds it.
deploy-due --record-failure HOST
    the ExecStopPost of deploy-HOST: when systemd's $SERVICE_RESULT is neither success nor exec-condition (a skip),
    one deploy record result=fail (reason: that result, seconds, the sha of STATE/HOST.rev, "unknown" without one), so
    a failed or rolled-back deploy shows on the dashboards; always exit 0.
Each delivery move is one factory-transition line (pkgs/factory-machine's fire, by=timer, item=HOST@REV) on stderr and
through `platform-record transition`: --healthy's skip is merged skipped, a held --canary merged canary_held (HOST from
its deploy-HOST.service cgroup, unknown outside one), --record merged deployed (guard mode_boot when staged; none when
the rev was already STATE/HOST.sha) and, for a
live deploy with live checks, deployed live_pass, live_fail or live_unknown, --record-failure merged failed, and
--pending's removal of STATE/HOST.boot staged rebooted (REV from STATE/HOST.sha). A retry after a failed deploy is
counted from merged too. A record the journal refuses, or no platform-record on PATH, changes no exit.
deploy-due --live HOST --flake BASE --target TARGET --github OWNER/NAME -- NIX...
    before --record: the PRs first deployed, `Merge pull request #N from` and squash `... (#N)` first-parent subjects
    from the deployed rev in `gh api` compare from the range start below to STATE/HOST.rev (nothing without an earlier
    sha or with the same; a compare without the rev is unknown), each with whole `Live-check: NAME` lines (or
    `NAME. prose`) in its body, every one run and the PR's entry the worst of them (#2619), NAME
    [a-z0-9][a-z0-9-]*, only an attribute name: one evaluation of BASE?rev=REV#liveChecks.HOST names the checks there,
    and each named one builds and runs its mainProgram with TARGET
    under a 300 s timeout (DEPLOY_DUE_LIVE_TIMEOUT). Into STATE/HOST.live, merged by PR: {"N": {"sha", "check",
    "result", "at"}}, result pass (exit 0), fail (another exit or the timeout) or unknown (no build or no program); one
    whose body is unread, whose NAME is declared on no host or whose line starting Live-check: is not that form is
    unknown, the last two with cause "line", and so is every one while STATE/HOST.boot exists (the rev runs only
    after a reboot); one whose NAME
    only another host's liveChecks declares is read by this host's batch. Each PR of the range with no
    line starting Live-check: gets one batch entry, check "batch": every
    liveChecks.HOST check at REV run once, the worst of fail, unknown, pass (unknown while staged, and for a check
    whose name is not [a-z0-9][a-z0-9-]*, which never reaches nix), so a batch is read
    with no line per PR; no entry while liveChecks.HOST is empty. A "run" entry for the rev, unknown, is written first
    and dropped only when the step ends, so a failed gh or evaluation or the unit's timeout leaves live=unknown. The
    range starts at STATE/HOST.verified, the last rev --record saw settled, else at STATE/HOST.booted's pre-boot sha,
    else at STATE/HOST.sha: a batch that read fail, unknown but from a PR's line, or none, or ran staged, is read
    again with the next one,
    never cleared by moving past it. With no STATE/HOST.boot, --live removes STATE/HOST.booted once it has written
    its entries or found no range, so the PRs of a staged boot get their checks once after it; a failed gh or
    evaluation keeps it, and the next run is due again.
    Exit 0 but on a usage error, and the unit ignores its exit too (ExecStartPost=-): a live check never fails
    a deploy."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import io
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

import factory_machine

LOCK = "/run/work-locks/heavy-work.lock"
LOCAL_BUILDS = 12
AGENTS = {"claude", "pi", ".claude-wrapped", ".pi-wrapped"}
IDLE_READ = (f"machinectl list --no-legend || echo @@failed; echo @@; cat /proc/[0-9]*/comm 2>/dev/null; echo @@; "
             f"stat -L -c '%Hd %Ld %i' {LOCK} || echo @@failed; echo @@; cat /proc/locks || echo @@failed; echo @@end")
BOOTED = "/run/booted-system"
NEXT = "/nix/var/nix/profiles/system"
LINKS = 'c: [ "${c.systemd.package}" "${c.boot.kernelPackages.kernel}/${c.system.boot.loader.kernelFile}" ]'
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
STORE = "/nix/store/"
MERGE = re.compile(r"^Merge pull request #([0-9]+) from |.* \(#([0-9]+)\)$")
LIVE_LINE = re.compile(r"^Live-check:[ \t]*([a-z0-9][a-z0-9-]*)(?:\.(?:[ \t].*)?)?[ \t\r]*$", re.MULTILINE)
LIVE_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
LIVE_ANY = re.compile(r"^[ \t]*[*_]*[ \t]*live-check[*_ \t]*:.*$", re.MULTILINE | re.IGNORECASE)
LIVE_TIMEOUT = int(os.environ.get("DEPLOY_DUE_LIVE_TIMEOUT", "300"))
CGROUP = pathlib.Path(os.environ.get("DEPLOY_DUE_CGROUP", "/proc/self/cgroup"))


def say(text: str) -> None:
    print(f"deploy-due: {text}", file=sys.stderr, flush=True)


def rev_in(path: pathlib.Path) -> str:
    try:
        rev = path.read_text().strip()
    except OSError:
        return "unknown"
    return rev if re.fullmatch(r"[0-9a-f]{40}", rev) else "unknown"


def own_host() -> str:
    try:
        unit = re.search(r"/deploy-([^/\s]+)\.service$", CGROUP.read_text(), re.MULTILINE)
    except OSError:
        unit = None
    return unit[1] if unit else "unknown"


def moved(host: str, rev: str, state: str, event: str, *holds: str) -> None:
    line = io.StringIO()
    with contextlib.redirect_stderr(line):
        factory_machine.fire("delivery", state, event, holds, item=f"{host}@{rev}", by="timer")
    sys.stderr.write(line.getvalue())
    sys.stderr.flush()
    try:
        subprocess.run(["platform-record", "transition", *line.getvalue().split()[1:]], check=False)
    except OSError as e:
        say(f"could not run platform-record: {e!r}: the transition is only on stderr")


def main_head(repo: str) -> str | None:
    out = subprocess.run(["git", "ls-remote", repo, "refs/heads/main"], capture_output=True, text=True, check=False)
    head = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        say(f"git ls-remote {repo} gave no main head (exit {out.returncode}): {out.stderr.strip()[-200:]}")
        return None
    return head


def gate_red_on(gate_host: str, gate_state: str, head: str) -> bool:
    out = subprocess.run([*SSH, f"deploy@{gate_host}", f"cat {gate_state}"], capture_output=True, text=True,
                         check=False)
    try:
        st = json.loads(out.stdout) if out.returncode == 0 else None
        red = st is not None and str(st["head"]) == head and str(st["result"]) == "fail"
    except (ValueError, KeyError, TypeError):
        st, red = None, False
    if st is None:
        say(f"could not read the gate's state {gate_host}:{gate_state} (exit {out.returncode}): not blocking")
    return red


def busy(reading: str) -> list[str]:
    parts = reading.split("@@\n")
    if (len(parts) != 4 or "@@failed" in reading.split() or not reading.endswith("@@end\n") or not parts[1].split()
            or len(parts[2].split()) != 3):
        return [f"no complete reading of its guests, processes and {LOCK}"]
    why = [f"guest {line.split()[0]} running" for line in parts[0].splitlines() if line.strip()]
    agents = sum(1 for comm in parts[1].splitlines() if comm.strip() in AGENTS)
    if agents:
        why.append(f"{agents} claude or pi processes")
    major, minor, inode = (int(n) for n in parts[2].split())
    lock = f"{major:02x}:{minor:02x}:{inode}"
    if any(lock in line.split() and "->" not in line.split() for line in parts[3].splitlines()):
        why.append(f"{LOCK} held")
    return why


def idle(target: str, unit: str | None) -> int:
    out = subprocess.run([*SSH, f"deploy@{target}", IDLE_READ], capture_output=True, text=True, check=False)
    why = busy(out.stdout) if out.returncode == 0 else [f"ssh exited {out.returncode}: {out.stderr.strip()[-200:]}"]
    if unit:
        state = subprocess.run(["systemctl", "show", "-P", "ActiveState", unit], capture_output=True, text=True,
                               check=False).stdout.strip()
        if state not in ("inactive", "failed"):
            why.append(f"{unit} is {state or 'unreadable'}")
    if why:
        say(f"{target} is not idle: {'; '.join(why)}")
    return 1 if why else 0


def preboot(path: pathlib.Path) -> str | None:
    try:
        first = path.read_text().split()[:1]
    except OSError:
        return None
    return first[0] if first and re.fullmatch(r"[0-9a-f]{40}", first[0]) else None


def unstage(state: pathlib.Path, host: str) -> bool:
    bootf = state / f"{host}.boot"
    if not bootf.exists():
        return False
    old = preboot(bootf)
    if old:
        write(state, f"{host}.booted", old)
    bootf.unlink(missing_ok=True)
    return True


def pending(a: argparse.Namespace) -> int:
    read = f"readlink -e {BOOTED}/kernel {BOOTED}/systemd {NEXT}/kernel {NEXT}/systemd"
    out = subprocess.run([*SSH, f"deploy@{a.target}", read], capture_output=True, text=True, check=False)
    links = out.stdout.split() if out.returncode == 0 else []
    if len(links) != 4:
        say(f"could not read {a.target}'s booted and next-boot kernel and systemd ({links}): not rebooting")
        return 1
    if links[:2] == links[2:]:
        if unstage(a.state, a.pending):
            moved(a.pending, rev_in(a.state / f"{a.pending}.sha"), "staged", "rebooted")
        say(f"{a.target} booted its next-boot kernel and systemd: no reboot pending")
        return 1
    return 0


def followed(a: argparse.Namespace) -> str | None:
    lead = rev_in(a.state / f"{a.follow}.sha")
    if lead == "unknown":
        say(f"{a.follow} has no good deploy to follow: {a.host} not due")
        return None
    own = rev_in(a.state / f"{a.host}.sha")
    if own in ("unknown", lead):
        return lead
    try:
        status = gh(f"repos/{a.github}/compare/{own}...{lead}", "--jq", ".status").strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        say(f"could not compare {a.host}'s {own[:12]} with {a.follow}'s {lead[:12]}: {failure(e)}: not due")
        return None
    if status != "ahead":
        say(f"{a.follow}'s {lead[:12]} is {status or 'unreadable'} against {a.host}'s {own[:12]}, not ahead: not due")
        return None
    return lead


def due(a: argparse.Namespace) -> int:
    head = followed(a) if a.follow else main_head(a.repo)
    what = f"{a.follow}'s last good deploy" if a.follow else "main's head"
    if head is None:
        return 1
    sha = a.state / f"{a.host}.sha"
    owed = preboot(a.state / f"{a.host}.booted")
    if sha.exists() and sha.read_text().strip() == head and not owed:
        say(f"{a.host} already runs {what} {head[:12]}: not due")
        return 1
    if gate_red_on(a.gate_host, a.gate_state, head):
        say(f"the scheduled gate failed on {what} {head[:12]}: not due")
        return 1
    write(a.state, f"{a.host}.rev", head)
    return 0


def first_failure(a: argparse.Namespace) -> int:
    out = subprocess.run(["systemctl", "show", "-P", "InactiveEnterTimestampMonotonic",
                          f"deploy-{a.first_failure}-failed.service"], capture_output=True, text=True, check=False)
    ended, sha = out.stdout.strip(), a.state / f"{a.first_failure}.sha"
    if not ended.isdigit() or int(ended) == 0:
        return 0
    if time.time() - (time.monotonic() - int(ended) / 1e6) < (sha.stat().st_mtime if sha.exists() else 0):
        return 0
    say(f"already paged this failure streak of deploy-{a.first_failure}: no good deploy since the last page")
    return 1


def seconds(unit: str) -> str:
    out = subprocess.run(["systemctl", "show", "-P", "ExecMainStartTimestampMonotonic", unit], capture_output=True,
                         text=True, check=False)
    start = out.stdout.strip()
    return str(round(time.monotonic() - int(start) / 1e6)) if start.isdigit() and int(start) > 0 else "unknown"


def last_good(state: pathlib.Path, host: str) -> str:
    was = rev_in(state / f"{host}.sha")
    return "none" if was == "unknown" else was[:7]


def write(state: pathlib.Path, name: str, sha: str) -> None:
    state.mkdir(parents=True, exist_ok=True)
    (state / f".{name}").write_text(sha + "\n")
    (state / f".{name}").replace(state / name)


def deployed(state: pathlib.Path, host: str) -> str | None:
    revf = state / f"{host}.rev"
    rev = revf.read_text().strip() if revf.exists() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", rev):
        say(f"no rev in {revf} from the due check: refusing")
        return None
    return rev


def nix(prefix: list[str], *argv: str) -> str:
    return subprocess.run([*prefix, *argv], capture_output=True, text=True, check=True,
                          env={**os.environ, "NIX_SSHOPTS": " ".join(SSH[1:])}).stdout


def present(prefix: list[str], store: list[str], paths: list[str]) -> set[str]:
    info = json.loads(nix(prefix, "path-info", "--json", "--json-format", "1", *store, *paths))
    return {p for p, v in info.items() if v is not None}


def in_cache(cache: str, keys: set[str], path: str) -> bool:
    url = f"{cache.rstrip('/')}/{path.removeprefix(STORE).split('-', 1)[0]}.narinfo"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "deploy-due"}), timeout=20) as r:
            info = r.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    return any(line.split(":", 2)[1].strip() in keys for line in info.splitlines() if line.startswith("Sig:"))


def light(drv: dict[str, object]) -> bool:
    env = drv.get("env")
    env = env if isinstance(env, dict) else {}
    attrs = drv.get("structuredAttrs") or (json.loads(env["__json"]) if "__json" in env else {})
    return env.get("preferLocalBuild") == "1" or (isinstance(attrs, dict) and attrs.get("preferLocalBuild") is True)


HOST_VIEW = ("c: { drv = c.system.build.toplevel.drvPath; caches = c.nix.settings.substituters ++ "
             "(c.nix.settings.extra-substituters or [ ]); keys = c.nix.settings.trusted-public-keys ++ "
             "(c.nix.settings.extra-trusted-public-keys or [ ]); }")


def heavy_builds(prefix: list[str], view: dict[str, Any], target: str, local: bool) -> tuple[int, int]:
    top: str = view["drv"]
    if local:
        caches = nix(prefix, "config", "show", "substituters").split()
        keys = nix(prefix, "config", "show", "trusted-public-keys").split()
    else:
        caches, keys = view["caches"], view["keys"]
    names = {k.split(":", 1)[0] for k in keys}
    store = [] if local else ["--store", f"ssh-ng://deploy@{target}"]
    asked: dict[str, set[str]] = {}
    built: set[str] = set()
    frontier: dict[str, set[str] | None] = {top: None}
    heavy = 0
    while frontier:
        drvs = {STORE + k.removeprefix(STORE): v for k, v in
                json.loads(nix(prefix, "derivation", "show", *frontier))["derivations"].items()}
        outs = {d: [o.get("path") for n, o in v["outputs"].items() if n in (frontier[d] or v["outputs"])]
                for d, v in drvs.items()}
        wanted = [STORE + p.removeprefix(STORE) for ps in outs.values() for p in ps if p]
        missing = set(wanted) - present(prefix, store, wanted)
        with concurrent.futures.ThreadPoolExecutor(16) as pool:
            for cache in caches:
                hits = dict(zip(missing, pool.map(lambda p, c=cache: in_cache(c, names, p), missing), strict=True))
                missing -= {p for p, hit in hits.items() if hit}
        frontier = {}
        for d, v in drvs.items():
            if d in built or all(p and STORE + p.removeprefix(STORE) not in missing for p in outs[d]):
                continue
            built.add(d)
            heavy += not light(v)
            for i, dep in v["inputs"]["drvs"].items():
                i = STORE + i.removeprefix(STORE)
                new = set(dep["outputs"]) - asked.setdefault(i, set())
                if new and i not in built:
                    asked[i] |= new
                    frontier[i] = (frontier.get(i) or set()) | new
    return heavy, len(built)


def count(a: argparse.Namespace, prefix: list[str], flake: str, head: str) -> str:
    (a.state / f"{a.run}.drv").unlink(missing_ok=True)
    try:
        view = json.loads(nix(prefix, "eval", "--json", f"{flake}#nixosConfigurations.{a.run}.config", "--apply",
                              HOST_VIEW))
        write(a.state, f"{a.run}.drv", f"{head} {view['drv']}")
        n = str(heavy_builds(prefix, view, a.target, a.build_on == "local")[0])
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError) as e:
        detail = e.stderr.strip()[-300:] if isinstance(e, subprocess.CalledProcessError) else repr(e)
        say(f"could not count the heavy builds of {a.run} on {a.target}: {detail}")
        n = "unknown"
    write(a.state, f"{a.run}.heavy", n)
    return n


def links(a: argparse.Namespace, prefix: list[str], flake: str) -> tuple[list[str], list[str]] | None:
    want = subprocess.run([*prefix, "eval", "--json", f"{flake}#nixosConfigurations.{a.run}.config", "--apply", LINKS],
                          capture_output=True, text=True, check=False)
    out = subprocess.run([*SSH, f"deploy@{a.target}", "readlink /run/current-system/systemd /run/booted-system/kernel"],
                         capture_output=True, text=True, check=False)
    have = out.stdout if out.returncode == 0 else None
    try:
        cand = [str(p) for p in json.loads(want.stdout)] if want.returncode == 0 else []
    except ValueError:
        cand = []
    live = have.split() if have else []
    if len(cand) != 2 or len(live) != 2:
        say(f"could not read the systemd and kernel links (candidate {cand}, {a.run} {live}): refusing")
        return None
    return cand, live


def healthy(a: argparse.Namespace) -> int:
    host = a.healthy
    state = subprocess.run([*SSH, f"deploy@{host}", "systemctl is-system-running"], capture_output=True, text=True,
                           check=False)
    listed = subprocess.run([*SSH, f"deploy@{host}",
                             "systemctl list-units --all --state=failed,auto-restart --no-legend --plain --full"],
                            capture_output=True, text=True, check=False)
    running = state.stdout.strip() or "unreadable"
    rows = [r.split() for r in listed.stdout.splitlines() if r.split()]
    bad = [r[0] for r in rows if len(r) > 2 and r[2] == "failed"
           and not re.fullmatch(r"nixpkgs-weekly(-lane|(-pull)?@[^.]+)\.service|input-bump-lane\.service", r[0])
           and not re.fullmatch(rf"deploy-(?!{re.escape(host)}\.)[^.]+(?<!-reboot)(?<!-reboot-pending)\.service", r[0])]
    waiting = [r[0] for r in rows if len(r) > 3 and r[2] != "failed" and r[3] == "auto-restart"]
    if waiting:
        shown = subprocess.run([*SSH, f"deploy@{host}", "systemctl show -p Id -p ExecMainStatus "
                                + " ".join(map(shlex.quote, waiting))], capture_output=True, text=True, check=False)
        status = {}
        for block in shown.stdout.split("\n\n"):
            props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
            status[props.get("Id", "")] = props.get("ExecMainStatus", "unknown")
        bad += [u for u in waiting if shown.returncode != 0 or status.get(u, "unknown") != "0"]
    if state.returncode == 255 or listed.returncode != 0:
        running = "unreadable"
    if not bad and (running == "running"
                    or running == "degraded" and any(len(r) > 2 and r[2] == "failed" for r in rows)):
        return 0
    reason = running if running != "running" else "auto-restart"
    say(f"{host} is {running} with {', '.join(bad) or 'no failed unit'}: skipped, since switch-to-configuration "
        f"would exit 4 and deploy-rs roll the deploy back")
    revf = a.state / f"{host}.rev"
    sha = revf.read_text().strip()[:7] if revf.exists() else "unknown"
    subprocess.run(["platform-record", "deploy", f"node={host}", "result=skipped", f"reason={reason}", "seconds=0",
                    f"sha={sha}", f"prev={last_good(a.state, host)}"], check=False)
    moved(host, rev_in(revf), "merged", "skipped")
    return 1


def needs(a: argparse.Namespace, prefix: list[str]) -> int:
    (a.state / f"{a.run}.emulate").unlink(missing_ok=True)
    head = deployed(a.state, a.run)
    if head is None:
        return 1
    store = [] if a.build_on == "local" else ["--store", f"ssh-ng://deploy@{a.target}"]
    profile: dict[str, str] = {}
    try:
        node = f"{a.flake}?rev={head}#deploy.nodes.{a.run}.profiles.system.path"
        view = "p: { out = p.outPath; drv = p.drvPath; inherit (p) system; }"
        profile = json.loads(nix(prefix, "eval", "--json", node, "--apply", view))
        built = profile["out"] in present(prefix, store, [profile["out"]])
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError) as e:
        detail = e.stderr.strip()[-300:] if isinstance(e, subprocess.CalledProcessError) else repr(e)
        say(f"could not tell whether {a.run} at {head[:12]} is built: {detail}")
        built, profile = False, {}
    if built:
        say(f"{a.run} at {head[:12]} is built: no builder needed")
        return 0
    if a.unit and subprocess.run(["systemctl", "is-active", "--quiet", a.unit], check=False).returncode != 0:
        heavy, total = "unknown", "unknown"
        if a.build_on == "local" and "drv" in profile:
            try:
                h, n = heavy_builds(prefix, profile, a.target, True)
                heavy, total = str(h), str(n)
            except (subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError) as e:
                detail = e.stderr.strip()[-300:] if isinstance(e, subprocess.CalledProcessError) else repr(e)
                say(f"could not count the builds of {a.run} at {head[:12]}: {detail}")
        if heavy == "0" and int(total) <= LOCAL_BUILDS:
            say(f"{a.run} at {head[:12]} would build {total} derivations, 0 heavy, at most {LOCAL_BUILDS}, and "
                f"{a.unit} is not active: building here, its builder not asked")
            write(a.state, f"{a.run}.emulate", f"{head} {profile['system']}")
            return 0
        say(f"{a.run} at {head[:12]} would build {total} derivations, {heavy} heavy, and {a.unit} is not active: "
            f"skipped, its builder not asked")
        return 1
    for node in a.node:
        if subprocess.run([*SSH, f"deploy@{node}", "true"], check=False).returncode != 0:
            say(f"{a.run} at {head[:12]} would build and {node} down or asleep: skipped")
            return 1
    return 0


def run(a: argparse.Namespace, prefix: list[str]) -> int:
    head = deployed(a.state, a.run)
    if head is None:
        return 1
    emulate = a.state / f"{a.run}.emulate"
    rev, _, system = (emulate.read_text().strip() if emulate.exists() else "").partition(" ")
    emulate.unlink(missing_ok=True)
    extra = ["--", "--option", "extra-platforms", system] if rev == head and system else []
    flake = f"{a.flake}?rev={head}"
    heavy = count(a, prefix, flake, head)
    say(f"{heavy} heavy builds for {a.run} on {a.target}")
    shaf, bootf = a.state / f"{a.run}.sha", a.state / f"{a.run}.boot"
    owed = preboot(a.state / f"{a.run}.booted")
    if owed and rev_in(shaf) == head and not bootf.exists():
        say(f"{a.run} runs {head[:12]} since its boot: nothing to deploy, the live checks from {owed[:12]} are owed")
        return 0
    if a.refuse_heavy and heavy != "0":
        say(f"--refuse-heavy: {heavy} heavy builds, not deploying {head[:12]} to {a.run}")
        return 1
    pair = links(a, prefix, flake)
    if pair is None:
        return 1
    boot = pair[0] != pair[1]
    change = f"systemd and kernel {' '.join(pair[1])} -> {' '.join(pair[0])}"
    staged = f" as its next boot, reboot pending: {change}" if boot else ""
    say(f"deploying {head[:12]} to {a.run}{staged}")
    rc = subprocess.run([*prefix, "run", "--inputs-from", flake, "deploy-rs", "--", f"{flake}#{a.run}",
                         "--skip-checks", *(["--boot"] if boot else []), *extra], check=False).returncode
    if rc == 0 and boot:
        write(a.state, f"{a.run}.boot", f"{preboot(bootf) or owed or rev_in(shaf)} -> {head[:12]}: {change}")
        (a.state / f"{a.run}.booted").unlink(missing_ok=True)
    elif rc == 0:
        unstage(a.state, a.run)
    return rc


def gh(*argv: str) -> str:
    return subprocess.run(["gh", "api", *argv], capture_output=True, text=True, check=True, timeout=120).stdout


def failure(e: Exception) -> str:
    return e.stderr.strip()[-300:] if isinstance(e, subprocess.CalledProcessError) and e.stderr else repr(e)


def named(github: str, old: str, new: str) -> dict[str, list[str] | None]:
    listed = gh("--paginate", f"repos/{github}/compare/{old}...{new}", "--jq",
                '.commits[] | [.sha, (.parents[0].sha // ""), (.commit.message | split("\\n")[0])] | tojson')
    commits = {sha: (parent, subject) for sha, parent, subject in map(json.loads, listed.splitlines())}
    if new not in commits:
        raise ValueError(f"{new[:12]} is not among the {len(commits)} commits compared")
    subjects: list[str] = []
    at = new
    while at in commits and len(subjects) < len(commits):
        at, subject = commits[at]
        subjects.append(subject)
    checks: dict[str, list[str] | None] = {}
    for pr in dict.fromkeys(m[1] or m[2] for m in map(MERGE.match, subjects) if m):
        try:
            body = gh(f"repos/{github}/pulls/{pr}", "--jq", ".body")
        except (subprocess.SubprocessError, OSError) as e:
            say(f"could not read the body of #{pr}: {failure(e)}: unknown")
            checks[pr] = None
            continue
        checks[pr] = list(dict.fromkeys(m[1] if (m := LIVE_LINE.fullmatch(line[0])) else line[0]
                                        for line in LIVE_ANY.finditer(body)))
    return checks


def verdict(prefix: list[str], attr: str, program: object, target: str) -> str:
    try:
        out = nix(prefix, "build", "--no-link", "--print-out-paths", attr).split()
    except (subprocess.CalledProcessError, OSError) as e:
        say(f"could not build {attr}: {failure(e)}")
        return "unknown"
    if not out or not isinstance(program, str) or not re.fullmatch(r"[A-Za-z0-9._+-]+", program):
        say(f"{attr} has no program to run")
        return "unknown"
    try:
        rc = subprocess.run([f"{out[0]}/bin/{program}", target], timeout=LIVE_TIMEOUT, check=False).returncode
    except subprocess.TimeoutExpired:
        say(f"{attr} ran past {LIVE_TIMEOUT} s: fail")
        return "fail"
    except OSError as e:
        say(f"could not run {attr}: {e!r}")
        return "unknown"
    say(f"{attr} exited {rc}")
    return "pass" if rc == 0 else "fail"


def entries(state: pathlib.Path, host: str) -> dict[str, object]:
    f = state / f"{host}.live"
    try:
        got = json.loads(f.read_text()) if f.exists() else {}
    except ValueError:
        got = {}
    return got if isinstance(got, dict) else {}


def live(a: argparse.Namespace, prefix: list[str]) -> int:
    host, shaf, verf = a.live, a.state / f"{a.live}.sha", a.state / f"{a.live}.verified"
    new = deployed(a.state, host)
    staged, bootedf = (a.state / f"{host}.boot").exists(), a.state / f"{host}.booted"
    owed = None if staged or new is None else preboot(bootedf)
    if owed:
        say(f"{host} booted its staged deploy: live checks from its pre-boot sha {owed[:12]}")
    old = rev_in(verf) if rev_in(verf) != "unknown" else owed or (shaf.read_text().strip() if shaf.exists() else "")
    if new is None or not re.fullmatch(r"[0-9a-f]{40}", old) or old == new:
        say(f"no earlier good deploy of {host} before this rev: no live checks")
        if owed:
            bootedf.unlink(missing_ok=True)
        return 0
    mark = {"sha": new, "check": "", "result": "unknown", "at": int(time.time())}
    write(a.state, f"{host}.live", json.dumps({**entries(a.state, host), "run": mark}, sort_keys=True))
    try:
        checks = named(a.github, old, new)
    except (subprocess.SubprocessError, OSError, ValueError, TypeError) as e:
        say(f"could not list the PRs from {old[:12]} to {new[:12]}: {failure(e)}: no live checks recorded")
        return 0
    flake = f"{a.flake}?rev={new}"
    try:
        programs, anywhere = json.loads(nix(
            prefix, "eval", "--json", f"{flake}#liveChecks", "--apply",
            f"l: [ (builtins.mapAttrs (_: d: d.meta.mainProgram or null) (l.{json.dumps(host)} or {{ }})) "
            f"(builtins.concatMap builtins.attrNames (builtins.attrValues l)) ]")) if checks else ({}, [])
    except (subprocess.CalledProcessError, OSError, ValueError, TypeError) as e:
        say(f"could not evaluate liveChecks.{host} at {new[:12]}: {failure(e)}: no live checks recorded")
        return 0
    bare = [pr for pr, names in checks.items() if names == []]
    other = [pr for pr, names in checks.items()
             if names and all(name in anywhere and name not in programs for name in names)]
    lines = {pr: names if names is None else [n for n in names if n not in anywhere or n in programs]
             for pr, names in checks.items() if names != [] and pr not in other}
    results: dict[str, object] = {}
    for pr, names in lines.items():
        read: list[tuple[str, bool]] = []
        for name in [None] if names is None else names:
            known = name is not None and LIVE_NAME.fullmatch(name) and isinstance(programs, dict) and name in programs
            if name is not None and not known:
                say(f"#{pr} names Live-check {name[:80]!r}, not in liveChecks.{host} at {new[:12]}: unknown")
            if known and staged:
                say(f"{host} runs {new[:12]} only after its next boot: #{pr} {name} unknown")
            read.append((verdict(prefix, f"{flake}#liveChecks.{host}.{name}", programs[name], a.target)
                        if known and not staged else "unknown", name is not None and not known))
        result = next(r for r in ("fail", "unknown", "pass") if r in {r for r, _ in read})
        results[pr] = {"sha": new, "check": ",".join(n for n in names or [] if n in programs), "at": int(time.time()),
                       "result": result, **({"cause": "line"} if result == "unknown"
                                            and all(line for r, line in read if r == "unknown") else {})}
    if (bare := bare + other) and isinstance(programs, dict) and programs:
        ran = {"unknown"} if staged else {verdict(prefix, f"{flake}#liveChecks.{host}.{name}", program, a.target)
                                          if LIVE_NAME.fullmatch(name) else "unknown"
                                          for name, program in sorted(programs.items())}
        batch = next((r for r in ("fail", "unknown", "pass") if r in ran), "unknown")
        say(f"the batch's {len(programs)} checks of liveChecks.{host} at {new[:12]}: {batch} for #{', #'.join(bare)}")
        results |= {pr: {"sha": new, "check": "batch", "at": int(time.time()), "result": batch} for pr in bare}
    say(f"{len(results)} live entries for {host} at {new[:12]}: {len(lines)} PRs naming a check, {len(bare)} "
        f"read by the batch, {len(other)} of them naming a check another host declares, not liveChecks.{host}, "
        f"{sum(e.get('cause') == 'line' for e in results.values() if isinstance(e, dict))} unknown from their "
        f"Live-check line, which does not hold the next range")
    got = {**entries(a.state, host), **results}
    got.pop("run", None)
    write(a.state, f"{host}.live", json.dumps(got, sort_keys=True))
    if owed:
        bootedf.unlink(missing_ok=True)
    return 0


def worst(state: pathlib.Path, host: str, head: str) -> tuple[str, bool]:
    got = [e for e in entries(state, host).values() if isinstance(e, dict) and e.get("sha") == head]
    return (next((r for r in ("fail", "unknown", "pass") if r in {e.get("result") for e in got}), "none"),
            bool(got) and all(e.get("result") == "pass" or (e.get("result"), e.get("cause")) == ("unknown", "line")
                              for e in got))


def record(a: argparse.Namespace) -> int:
    head = deployed(a.state, a.record)
    if head is None:
        return 1
    heavyf = a.state / f"{a.record}.heavy"
    heavy = heavyf.read_text().strip() if heavyf.exists() else "unknown"
    boot, (checked, settled) = (a.state / f"{a.record}.boot").exists(), worst(a.state, a.record, head)
    rec = subprocess.run(["platform-record", "deploy", f"node={a.record}", "result=ok",
                          f"seconds={seconds(f'deploy-{a.record}.service')}", f"sha={head[:7]}",
                          f"prev={last_good(a.state, a.record)}", f"heavy_builds={heavy}",
                          f"mode={'boot' if boot else 'switch'}", f"live={checked}"],
                         env={**os.environ, "PLATFORM_RECORD_REQUIRE_JOURNAL": "1"}, check=False)
    if rec.returncode != 0:
        say(f"platform-record exited {rec.returncode}: no deploy record, so no sha either; the next run deploys again")
        return 1
    drvf = a.state / f"{a.record}.drv"
    kept = drvf.read_text().split() if drvf.exists() else []
    drv = kept[1] if len(kept) == 2 and kept[0] == head and re.fullmatch(r"/nix/store/[^ ]+\.drv", kept[1]) else ""
    shaf, topf = a.state / f"{a.record}.sha", a.state / f"{a.record}.top"
    was = shaf.read_text().strip() if shaf.exists() else ""
    was = was if re.fullmatch(r"[0-9a-f]{40}", was) else "none"
    had = topf.read_text().split() if topf.exists() else []
    prev = had[1] if len(had) >= 2 and had[0] == was and re.fullmatch(r"/nix/store/[^ ]+\.drv", had[1]) else ""
    if was != head:
        write(a.state, f"{a.record}.top", f"{head} {drv or 'unknown'} {was} {prev or 'unknown'}")
    write(a.state, f"{a.record}.sha", head)
    if settled and not boot:
        write(a.state, f"{a.record}.verified", head)
    (a.state / f"{a.record}.rev").unlink()
    heavyf.unlink(missing_ok=True)
    drvf.unlink(missing_ok=True)
    if was != head:
        moved(a.record, head, "merged", "deployed", *(["mode_boot"] if boot else []))
    if not boot and checked != "none":
        moved(a.record, head, "deployed", f"live_{checked}")
    return 0


def record_failure(a: argparse.Namespace) -> int:
    host, result = a.record_failure, os.environ.get("SERVICE_RESULT", "unknown")
    if result in ("success", "exec-condition"):
        return 0
    revf = a.state / f"{host}.rev"
    sha = revf.read_text().strip()[:7] if revf.exists() else "unknown"
    say(f"deploy-{host}.service ended with {result}: recording result=fail for {sha}")
    subprocess.run(["platform-record", "deploy", f"node={host}", "result=fail", f"reason={result}",
                    f"seconds={seconds(f'deploy-{host}.service')}", f"sha={sha}", f"prev={last_good(a.state, host)}"],
                   check=False)
    moved(host, rev_in(revf), "merged", "failed")
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="deploy-due")
    p.add_argument("--repo")
    p.add_argument("--gate-host", default="acer-swift")
    p.add_argument("--gate-state", default="/var/lib/scheduled-gate/state.json")
    p.add_argument("--state", type=pathlib.Path, default=pathlib.Path("/var/lib/deploy"))
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--canary", metavar="UNIT")
    mode.add_argument("--first-failure", metavar="HOST")
    mode.add_argument("--reachable", metavar="TARGET")
    mode.add_argument("--idle", metavar="TARGET")
    mode.add_argument("--pending", metavar="HOST")
    mode.add_argument("--healthy", metavar="HOST")
    mode.add_argument("--record", metavar="HOST")
    mode.add_argument("--record-failure", metavar="HOST")
    mode.add_argument("--head", metavar="HOST")
    mode.add_argument("--run", metavar="HOST")
    mode.add_argument("--live", metavar="HOST")
    mode.add_argument("--needs", metavar="HOST")
    mode.add_argument("host", nargs="?")
    p.add_argument("--unit", help="with --idle: a unit here that must be neither active nor activating; with --needs: "
                   "one that must be active when HOST's deploy would build")
    p.add_argument("--node", action="append", default=[],
                   help="with --needs: a node that must answer ssh when HOST's deploy would build")
    p.add_argument("--flake", help="with --run or --live: the flake URL without ?ref or ?rev")
    p.add_argument("--target", help="with --run, --live or --pending: the host deploy-rs logs in to")
    p.add_argument("--github", help="with --live or --follow: the OWNER/NAME whose PRs and commits gh reads")
    p.add_argument("--follow", metavar="LEAD", help="with HOST: deploy LEAD's last good sha, not main's head")
    p.add_argument("--build-on", choices=["target", "local"], default="target",
                   help="with --run: where deploy-rs builds (remoteBuild, or this host), whose store the count asks")
    p.add_argument("--refuse-heavy", action="store_true", help="with --run: no deploy above 0 heavy builds or unknown")
    prefix = argv[argv.index("--") + 1:] if "--" in argv else []
    a = p.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    if a.reachable:
        up = subprocess.run([*SSH, f"deploy@{a.reachable}", "true"], check=False).returncode == 0
        if not up:
            say(f"{a.reachable} down or asleep: skipped")
        return 0 if up else 1
    if a.idle:
        return idle(a.idle, a.unit)
    if a.pending:
        if not a.target:
            p.error("--pending needs --target TARGET")
        return pending(a)
    if a.healthy:
        return healthy(a)
    if a.needs:
        if not a.flake or not a.target or not prefix:
            p.error("--needs needs --flake BASE, --target TARGET and nix after --")
        a.run = a.needs
        return needs(a, prefix)
    if a.run:
        if not a.flake or not a.target or not prefix:
            p.error("--run needs --flake BASE, --target TARGET and the command after --")
        return run(a, prefix)
    if a.live:
        if not a.flake or not a.target or not a.github or not prefix:
            p.error("--live needs --flake BASE, --target TARGET, --github OWNER/NAME and nix after --")
        return live(a, prefix)
    if a.first_failure:
        return first_failure(a)
    if a.record_failure:
        return record_failure(a)
    if a.canary:
        failed = subprocess.run(["systemctl", "is-failed", "--quiet", a.canary], check=False).returncode == 0
        if failed:
            say(f"{a.canary} is failed: not due until its next good deploy")
            host = own_host()
            moved(host, rev_in(a.state / f"{host}.rev"), "merged", "canary_held")
        return 1 if failed else 0
    if not a.repo:
        p.error("--repo is required with HOST, --head or --record")
    if a.head:
        head = main_head(a.repo)
        if head is not None:
            print(head)
        return 0 if head else 1
    if a.record:
        return record(a)
    if a.follow and not a.github:
        p.error("--follow needs --github OWNER/NAME")
    return due(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
