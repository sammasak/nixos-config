#!/usr/bin/env python3
"""nixpkgs-weekly build SHA: every host's toplevel and the flake checks at one immutable commit, a manifest of each
host's drvPath and outPath, and an out-link per toplevel as this state directory's only GC roots. A sha with a
manifest is not built again; red checks write none, so a rerun builds (cached) and checks again.
nixpkgs-weekly window WAKE OFF: exit 0 inside the power window from OnCalendar WAKE to OFF, else 1 (an ExecCondition
skip): OFF elapses before WAKE does, by systemd-analyze.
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
PURE = ["--option", "allow-import-from-derivation", "false"]
TOPLEVEL = "t: { drvPath = t.drvPath; outPath = t.outPath; }"


def nix(*argv: str) -> str:
    return subprocess.run(["nix", *argv], check=True, capture_output=True, text=True).stdout


def toplevels(flake: str) -> list[dict[str, str]]:
    hosts: list[str] = json.loads(nix("eval", "--json", *PURE, f"{flake}#nixosConfigurations",
                                      "--apply", "builtins.attrNames"))
    out = []
    for host in hosts:
        paths = json.loads(nix("eval", "--json", *PURE,
                               f"{flake}#nixosConfigurations.{host}.config.system.build.toplevel",
                               "--apply", TOPLEVEL))
        out.append({"host": host, "drvPath": paths["drvPath"], "outPath": paths["outPath"]})
    return out


def next_elapse(spec: str) -> str | None:
    out = subprocess.run(["systemd-analyze", "calendar", spec], capture_output=True, text=True, check=False).stdout
    m = re.search(r"\(in UTC\): \w+ (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC", out)
    return m.group(1) if m else None


def window(wake: str, off: str) -> int:
    at_off, at_wake = next_elapse(off), next_elapse(wake)
    if at_off is None or at_wake is None or at_off >= at_wake:
        print(f"nixpkgs-weekly: outside the power window {wake} to {off} (next off {at_off}, next wake {at_wake}): "
              "skipped", file=sys.stderr)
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
        print(f"nixpkgs-weekly: {manifest} exists, checks pass: nothing to build")
        return 0
    flake = f"{flake_base}/{sha}"
    hosts = toplevels(flake)
    built = subprocess.run(["nix", "build", "--keep-going", "--no-link", "--print-build-logs",
                            *(h["drvPath"] + "^*" for h in hosts)], check=False)
    if built.returncode != 0:
        print(f"nixpkgs-weekly: a toplevel at {sha} did not build, no manifest", file=sys.stderr)
        return 1
    run.mkdir(parents=True, exist_ok=True)
    for h in hosts:
        nix("build", "--out-link", str(run / h["host"]), h["drvPath"] + "^*")
    checks = subprocess.run(["nix", "flake", "check", *PURE, "--keep-going", "--print-build-logs", flake], check=False)
    if checks.returncode != 0:
        print(f"nixpkgs-weekly: the flake checks at {sha} failed, no manifest; the roots stay", file=sys.stderr)
        return 1
    tmp = run / "manifest.json.tmp"
    tmp.write_text(json.dumps({"sha": sha, "flake": flake, "checks": "pass", "hosts": hosts}, indent=2) + "\n")
    os.replace(tmp, manifest)
    keep_only(state, sha)
    print(f"nixpkgs-weekly: {manifest}, {len(hosts)} toplevels, checks pass")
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
    w.add_argument("wake")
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
