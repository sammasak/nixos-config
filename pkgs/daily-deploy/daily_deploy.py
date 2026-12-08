#!/usr/bin/env python3
"""The daily gated deploy from lenovo (modules/homelab/daily-deploy.nix): read the scheduled gate's last finished run
on acer and, only when it passed, deploy that exact head, never a newer one, with `just deploy HOST` per host in the
configured order, from its own clean checkout at that head. A host already running that head's toplevel is left
alone, a host that does not answer ssh is skipped and never woken, and a host with a power window gets no deploy
started after the cutoff. The run stops at the first failed deploy, rollback or failed check after it. After each
deploy it checks the host's failed units and, on the pool hosts, exec-pool-migrate and the slot probe's second run
after the activation, and records that verdict as a platform `deploy` record (result=verified or verify-failed).

Usage: DAILY_DEPLOY_CONFIG=JSON daily-deploy [--now EPOCH]"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
PROBE_UNIT = "exec-pool-slot-probe.service"
MIGRATE_UNIT = "exec-pool-migrate.service"
PROBE_TEXTFILE = "/run/node-exporter-textfile/exec-pool-slot-probe.prom"


@dataclass
class Config:
    repo: str
    state: pathlib.Path
    gate_host: str
    gate_state: str
    order: list[str]
    timezone: str
    cutoff: str
    windowed: dict[str, str]
    checks: dict[str, dict[str, str]]
    deploy_timeout: int
    probe_wait: int
    probe_interval: int
    stop_wait: int
    never: list[str] = field(default_factory=list)


class Refused(Exception):
    pass


def say(text: str) -> None:
    print(f"daily-deploy: {text}", file=sys.stderr, flush=True)


def load_config(text: str) -> Config:
    raw = json.loads(text)
    cfg = Config(
        repo=str(raw["repo"]),
        state=pathlib.Path(raw["state"]),
        gate_host=str(raw["gateHost"]),
        gate_state=str(raw["gateState"]),
        order=[str(h) for h in raw["order"]],
        timezone=str(raw["timezone"]),
        cutoff=str(raw["cutoff"]),
        windowed={str(k): str(v) for k, v in raw["windowed"].items()},
        checks={str(k): {str(a): str(b) for a, b in v.items()} for k, v in raw["checks"].items()},
        deploy_timeout=int(raw["deployTimeout"]),
        probe_wait=int(raw["probeWait"]),
        probe_interval=int(raw["probeInterval"]),
        stop_wait=int(raw.get("stopWait", 120)),
        never=[str(h) for h in raw.get("never", [])],
    )
    banned = sorted(set(cfg.order) & set(cfg.never))
    if banned:
        raise Refused(f"{', '.join(banned)} is never deployed by this timer")
    return cfg


def run(cmd: list[str], cwd: pathlib.Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "DEPLOY_UNGATED"}
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout} s")


def ssh(target: str, command: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return run([*SSH, f"deploy@{target}", command], timeout=timeout)


def gate_green(cfg: Config) -> tuple[str, list[str]] | None:
    """The head the last finished scheduled gate passed on and the checks it deferred to their owner host, or None
    when it is red or has not passed; Refused when its state cannot be read."""
    out = ssh(cfg.gate_host, f"cat {cfg.gate_state}")
    if out.returncode != 0:
        raise Refused(f"could not read the scheduled gate's state on {cfg.gate_host} (exit {out.returncode})")
    try:
        st = json.loads(out.stdout)
        head, result, green = str(st["head"]), str(st["result"]), str(st["green"])
        deferred = [str(u) for u in st.get("green_deferred", [])]
    except (ValueError, KeyError, TypeError) as e:
        raise Refused(f"the scheduled gate's state on {cfg.gate_host} does not parse") from e
    if result != "pass" or head != green or len(green) != 40:
        say(f"the last scheduled gate ran on {head[:12] or 'none'} with result {result or 'none'}: nothing deployed")
        return None
    return green, deferred


def checkout(cfg: Config, sha: str) -> pathlib.Path:
    tree = cfg.state / "nixos-config"
    clone = ["git", "clone", "--quiet", cfg.repo, str(tree)]
    if not (tree / ".git").exists() and run(clone, timeout=600).returncode != 0:
        raise Refused(f"could not clone {cfg.repo}")
    if run(["git", "status", "--porcelain"], cwd=tree).stdout.strip():
        raise Refused(f"the deploy checkout {tree} is dirty")
    if run(["git", "fetch", "--quiet", "origin"], cwd=tree, timeout=300).returncode != 0:
        raise Refused("git fetch origin failed")
    if run(["git", "merge-base", "--is-ancestor", sha, "origin/main"], cwd=tree).returncode != 0:
        raise Refused(f"{sha[:12]} is not on origin/main")
    run(["git", "checkout", "--quiet", "--detach", sha], cwd=tree)
    if run(["git", "rev-parse", "HEAD"], cwd=tree).stdout.strip() != sha or run(
            ["git", "status", "--porcelain"], cwd=tree).stdout.strip():
        raise Refused(f"the deploy checkout is not clean at {sha[:12]}")
    return tree


def clock(cfg: Config, now: float, hhmm: str) -> float:
    zone = ZoneInfo(cfg.timezone)
    day = datetime.fromtimestamp(now, zone)
    hour, minute = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


def record(tree: pathlib.Path, host: str, result: str, seconds: int, failed_units: str, sha: str) -> None:
    run(["pkgs/platform-record/platform_record.py", "deploy", f"node={host}", f"result={result}",
         f"seconds={seconds}", "rolled_back=0", "units_restarted=0", f"failed_units={failed_units}",
         f"sha={sha[:7]}"], cwd=tree)


def unit_props(target: str, unit: str, props: list[str]) -> dict[str, str]:
    out = ssh(target, f"systemctl show --timestamp=unix {' '.join('-p ' + p for p in props)} {unit}")
    if out.returncode != 0:
        return {}
    return dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)


def stamp(value: str) -> float:
    return float(value[1:]) if value.startswith("@") else 0.0


def window_left(cfg: Config, host: str, now: float) -> float | None:
    """Seconds until host powers off today, None for a host without a power window."""
    return clock(cfg, now, cfg.windowed[host]) - now if host in cfg.windowed else None


def second_probe(target: str, since: float, wait: float, interval: int) -> str | None:
    """None once the second slot probe run that started after `since` ended in success with every check up, else why
    not, waiting up to `wait` seconds."""
    props = ["InvocationID", "ExecMainStartTimestamp", "ExecMainExitTimestamp", "ActiveState", "Result"]
    seen: list[str] = []
    deadline = time.monotonic() + wait
    while True:
        p = unit_props(target, PROBE_UNIT, props)
        start, end = stamp(p.get("ExecMainStartTimestamp", "")), stamp(p.get("ExecMainExitTimestamp", ""))
        inv = p.get("InvocationID", "")
        if inv and start >= since and inv not in seen:
            seen.append(inv)
        if len(seen) >= 2 and inv == seen[1] and end >= start and p.get("ActiveState") in ("inactive", "failed"):
            if p.get("Result") != "success":
                return f"the second slot probe run after the activation ended {p.get('Result')}"
            text = ssh(target, f"cat {PROBE_TEXTFILE}")
            down = [ln for ln in text.stdout.splitlines() if ln.startswith("exec_pool_slot_probe_ok{")
                    and ln.rsplit(" ", 1)[-1] != "1"]
            if text.returncode != 0:
                return f"could not read {PROBE_TEXTFILE}"
            return f"slot probe checks down: {'; '.join(down)}" if down else None
        if time.monotonic() >= deadline:
            return f"no second slot probe run ended within {round(wait)} s ({len(seen)} seen since the activation)"
        time.sleep(interval)


def verify(cfg: Config, host: str, target: str, since: float, now: float) -> tuple[list[str], str, str | None]:
    """What is wrong on host after its deploy, its failed unit count, and why the probe went unchecked (None when it
    was checked or is not required)."""
    wrong: list[str] = []
    skipped: str | None = None
    out = ssh(target, "systemctl --failed --no-legend --plain")
    failed = "unknown"
    if out.returncode != 0:
        wrong.append("could not list its failed units")
    else:
        units = [ln.split()[0] for ln in out.stdout.splitlines() if ln.strip()]
        failed = str(len(units))
        if units:
            wrong.append(f"failed units: {' '.join(units)}")
    checks = cfg.checks.get(host, {})
    migrate = checks.get("migrate")
    if migrate:
        p = unit_props(target, MIGRATE_UNIT, ["LoadState", "ActiveState", "Result"])
        if p.get("LoadState") == "loaded":
            if (p.get("ActiveState"), p.get("Result")) != ("active", "success"):
                wrong.append(f"{MIGRATE_UNIT} is {p.get('ActiveState')}/{p.get('Result')}")
        elif migrate == "required":
            wrong.append(f"{MIGRATE_UNIT} is not loaded ({p.get('LoadState', 'unread')})")
    if checks.get("probe") == "required":
        left = window_left(cfg, host, now)
        wait = float(cfg.probe_wait) if left is None else min(float(cfg.probe_wait), left - 60)
        if wait > 0:
            why = second_probe(target, since, wait, cfg.probe_interval)
            if why:
                wrong.append(why)
        else:
            skipped = f"{host} powers off at {cfg.windowed[host]} before a second slot probe run"
    return wrong, failed, skipped


def group_gone(proc: subprocess.Popen[bytes], wait: float) -> bool:
    """Whether every process of proc's group has exited within `wait` seconds, proc reaped."""
    deadline = time.monotonic() + wait
    while True:
        proc.poll()
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def deploy_all(cfg: Config, started: float) -> int:
    offset = started - time.time()
    green = gate_green(cfg)
    if green is None:
        return 0
    sha, deferred = green
    tree = checkout(cfg, sha)
    if deferred:
        owed = run(["python3", "scripts/deferred-checks.py", sha], cwd=tree, timeout=300)
        if owed.returncode != 0:
            say(f"the gate on {sha[:12]} deferred {len(deferred)} check(s) to their owner host and "
                f"scripts/deferred-checks.py exits {owed.returncode}: nothing deployed")
            return 0 if owed.returncode == 1 else 1
    say(f"the scheduled gate passed on {sha[:12]}: deploying it to {', '.join(cfg.order)}")
    for host in cfg.order:
        now = time.time() + offset
        if host in cfg.windowed and now >= clock(cfg, now, cfg.cutoff):
            say(f"{host}: skipped, it is past {cfg.cutoff} and {host} powers off at {cfg.windowed[host]}")
            continue
        node = run(["nix", "eval", "--raw", f".#deploy.nodes.{host}.hostname"], cwd=tree, timeout=900)
        if node.returncode != 0 or not node.stdout.strip():
            say(f"{host}: could not evaluate its deploy hostname: stopping")
            return 1
        target = node.stdout.strip()
        if ssh(target, "true").returncode != 0:
            say(f"{host}: skipped, {target} does not answer ssh (asleep or down; never woken)")
            continue
        top = run(["scripts/nixwork_run.py", "nix", "eval", "--raw",
                   f".#nixosConfigurations.{host}.config.system.build.toplevel.outPath"], cwd=tree, timeout=1800)
        running = ssh(target, "readlink -f /run/current-system")
        if top.returncode == 0 and running.returncode == 0 and top.stdout.strip() == running.stdout.strip():
            say(f"{host}: already runs {sha[:12]}'s system, nothing to deploy")
            continue
        now = time.time() + offset
        if host in cfg.windowed and now >= clock(cfg, now, cfg.cutoff):
            say(f"{host}: skipped, it is past {cfg.cutoff} and {host} powers off at {cfg.windowed[host]}")
            continue
        left = window_left(cfg, host, now)
        bound = cfg.deploy_timeout if left is None else min(cfg.deploy_timeout, int(left) - 300)
        if left is not None and bound < 60:
            say(f"{host}: skipped, {host} powers off at {cfg.windowed[host]}, too soon for a deploy")
            continue
        log = cfg.state / f"{host}-{datetime.now(ZoneInfo(cfg.timezone)).strftime('%Y%m%dT%H%M%S')}.log"
        say(f"{host}: just deploy {host} (bounded to {bound // 60} min, log {log})")
        with log.open("w") as f:
            proc = subprocess.Popen(["just", "deploy", host], cwd=tree, stdin=subprocess.DEVNULL, stdout=f,
                                    stderr=subprocess.STDOUT, start_new_session=True,
                                    env={k: v for k, v in os.environ.items() if k != "DEPLOY_UNGATED"})
            try:
                rc = proc.wait(timeout=bound)
            except subprocess.TimeoutExpired:
                rc = 124
                say(f"{host}: just deploy ran past {bound} s: SIGTERM to its process group, which stops its nixwork "
                    "unit (deploy-rs) and clears the pool drain")
                os.killpg(proc.pid, signal.SIGTERM)
                if not group_gone(proc, cfg.stop_wait):
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    group_gone(proc, 10)
                    say(f"{host}: its process group outlived SIGTERM by {cfg.stop_wait} s and was killed; a nixwork-* "
                        "unit may remain: ssh deploy@127.0.0.1 sudo systemctl list-units 'nixwork-*'")
        text = log.read_text(errors="replace")
        if rc != 0 or "rolled back to previous generation" in text:
            for line in text.splitlines()[-15:]:
                say(f"{host}: | {line[:300]}")
            say(f"{host}: just deploy exited {rc}" + (", rolled back" if "rolled back" in text else "")
                + ": stopping, no further host is deployed")
            return 1
        start = time.monotonic()
        activated = ssh(target, "stat -c %Y /run/current-system")
        since = float(activated.stdout.strip()) if activated.returncode == 0 and activated.stdout.strip().isdigit() \
            else time.time()
        wrong, failed, skipped = verify(cfg, host, target, since, time.time() + offset)
        result = "verify-failed" if wrong else "verify-skipped" if skipped else "verified"
        record(tree, host, result, round(time.monotonic() - start), failed, sha)
        if skipped and not wrong:
            say(f"{host}: deployed {sha[:12]}; {skipped}, so the probe is unchecked (verify-skipped), going on")
            continue
        if wrong:
            say(f"{host}: deployed, but {'; '.join(wrong)}: stopping, no further host is deployed")
            return 1
        say(f"{host}: deployed {sha[:12]} and verified")
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="daily-deploy")
    p.add_argument("--now", type=float)
    a = p.parse_args(argv)
    try:
        cfg = load_config(os.environ.get("DAILY_DEPLOY_CONFIG", ""))
    except (ValueError, KeyError, TypeError) as e:
        say(f"DAILY_DEPLOY_CONFIG does not parse: {e}")
        return 2
    except Refused as e:
        say(f"refused: {e}")
        return 1
    try:
        cfg.state.mkdir(parents=True, exist_ok=True)
        with (cfg.state / "run.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                say("another daily deploy is running: nothing done")
                return 1
            return deploy_all(cfg, a.now if a.now is not None else time.time())
    except OSError as e:
        say(f"stopped: {e}")
        return 1
    except Refused as e:
        say(f"refused: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
