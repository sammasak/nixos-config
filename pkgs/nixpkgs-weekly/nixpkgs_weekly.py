#!/usr/bin/env python3
"""nixpkgs-weekly build SHA: every host's toplevel at one immutable commit, a manifest of each host's drvPath and
outPath, and an out-link per toplevel and per toplevel .drv (rooted right after its host's evaluation, so an auto-GC
before the build cannot delete it: msi, 21 Dec) as this state directory's only GC roots. A sha with a manifest is not
built again. Each host is evaluated in its own nix process with GC_MAXIMUM_HEAP_SIZE=5000M, which bounds the evaluator's
heap inside the unit's MemoryMax 7G (msi, 18 Dec: the one-process flake check OOM-killed at 186 s; per host, peaks
lenovo 1.1G, msi 1.4G, asus 1.8G, black-pi 0.7G, and acer 3.4G, out of memory under a 3000M cap); the flake checks are
not run here: the push checks and the scheduled gate run them.
nixpkgs-weekly window WAKE... OFF: exit 0 inside the power window from OnCalendar WAKE to OFF, else 1 (an ExecCondition
skip): OFF elapses before the first WAKE does, by systemd-analyze.
nixpkgs-weekly pull SHA --from CACHE: the same toplevels, evaluated here, copied from the cache that built them, with a
manifest and out-links the same way; a path this evaluation names that the cache lacks fails the pull."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
TOPLEVEL = "t: { drv = t.drvPath; out = t.outPath; }"
HEAP = {"GC_MAXIMUM_HEAP_SIZE": "5000M"}


def nix(*argv: str) -> str:
    return subprocess.run(["nix", *argv], check=True, capture_output=True, text=True,
                          env={**os.environ, **HEAP}).stdout


def toplevels(flake: str, roots: Path | None = None) -> list[dict[str, str]]:
    hosts: list[str] = json.loads(nix("eval", "--json", f"{flake}#nixosConfigurations",
                                      "--apply", "builtins.attrNames"))
    out = []
    for host in hosts:
        paths = json.loads(nix("eval", "--json",
                               f"{flake}#nixosConfigurations.{host}.config.system.build.toplevel",
                               "--apply", TOPLEVEL))
        if roots is not None:
            nix("build", "--out-link", str(roots / f"{host}.drv"), paths["drv"])
        out.append({"host": host, "drvPath": paths["drv"], "outPath": paths["out"]})
    return out


def next_elapse(spec: str) -> str | None:
    out = subprocess.run(["systemd-analyze", "calendar", spec], capture_output=True, text=True, check=False).stdout
    m = re.search(r"\(in UTC\): \w+ (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC", out)
    return m.group(1) if m else None


def window(wakes: list[str], off: str) -> int:
    at_off, at_wakes = next_elapse(off), [a for w in wakes if (a := next_elapse(w)) is not None]
    if at_off is None or len(at_wakes) < len(wakes) or at_off >= min(at_wakes):
        print(f"nixpkgs-weekly: outside the power window {', '.join(wakes)} to {off} (next off {at_off}, "
              f"next wake {min(at_wakes, default=None)}): skipped", file=sys.stderr)
        return 1
    return 0


def keep_only(state: Path, sha: str) -> None:
    for old in state.iterdir():
        if old.name != sha and SHA.fullmatch(old.name) and old.is_dir():
            shutil.rmtree(old)


def build(sha: str, state: Path, flake_base: str) -> int:
    run = state / sha
    manifest = run / "manifest.json"
    if manifest.exists():
        print(f"nixpkgs-weekly: {manifest} exists: nothing to build")
        return 0
    flake = f"{flake_base}/{sha}"
    run.mkdir(parents=True, exist_ok=True)
    hosts = toplevels(flake, run)
    built = subprocess.run(["nix", "build", "--keep-going", "--no-link", "--print-build-logs",
                            *(h["drvPath"] + "^*" for h in hosts)], check=False)
    if built.returncode != 0:
        print(f"nixpkgs-weekly: a toplevel at {sha} did not build, no manifest", file=sys.stderr)
        return 1
    for h in hosts:
        nix("build", "--out-link", str(run / h["host"]), h["drvPath"] + "^*")
    tmp = run / "manifest.json.tmp"
    tmp.write_text(json.dumps({"sha": sha, "flake": flake, "hosts": hosts}, indent=2) + "\n")
    os.replace(tmp, manifest)
    keep_only(state, sha)
    print(f"nixpkgs-weekly: {manifest}, {len(hosts)} toplevels")
    return 0


def pull(sha: str, state: Path, flake_base: str, cache: str) -> int:
    run = state / sha
    manifest = run / "manifest.json"
    if manifest.exists():
        print(f"nixpkgs-weekly: {manifest} exists: nothing to pull")
        return 0
    flake = f"{flake_base}/{sha}"
    hosts = toplevels(flake)
    nix("copy", "--from", cache, *(h["outPath"] for h in hosts))
    run.mkdir(parents=True, exist_ok=True)
    for h in hosts:
        nix("build", "--out-link", str(run / h["host"]), h["outPath"])
    tmp = run / "manifest.json.tmp"
    tmp.write_text(json.dumps({"sha": sha, "flake": flake, "from": cache, "hosts": hosts}, indent=2) + "\n")
    os.replace(tmp, manifest)
    keep_only(state, sha)
    print(f"nixpkgs-weekly: {manifest}, {len(hosts)} toplevels from {cache}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="nixpkgs-weekly")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("sha")
    b.add_argument("--state", type=Path, required=True)
    b.add_argument("--flake-base", required=True)
    c = sub.add_parser("pull")
    c.add_argument("sha")
    c.add_argument("--state", type=Path, required=True)
    c.add_argument("--flake-base", required=True)
    c.add_argument("--from", dest="cache", required=True)
    w = sub.add_parser("window")
    w.add_argument("wake", nargs="+")
    w.add_argument("off")
    a = p.parse_args()
    if a.cmd == "window":
        return window(a.wake, a.off)
    if not SHA.fullmatch(a.sha):
        p.error(f"{a.sha!r} is not a full commit sha")
    try:
        if a.cmd == "pull":
            return pull(a.sha, a.state, a.flake_base, a.cache)
        return build(a.sha, a.state, a.flake_base)
    except subprocess.CalledProcessError as e:
        print(f"nixpkgs-weekly: {' '.join(e.cmd)} exited {e.returncode}: {e.stderr}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
