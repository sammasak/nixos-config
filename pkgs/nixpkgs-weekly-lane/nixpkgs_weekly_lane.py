#!/usr/bin/env python3
"""The weekly nixpkgs lane on the deployer (#1195 slice 3): one run from lock to PR, no hand step.

nixpkgs-weekly-lane --repo-dir DIR --repo OWNER/NAME --update CMD --builder TARGET --puller TARGET --cache URL
                    --targets JSON [--inputs NAME... --start-window "[Ddd-Ddd ]HH:MM-HH:MM"]
1. `gh auth status`, before anything is pushed: no login, no run.
2. CMD (nixos-config-flake-update, #1645) pushes pool/nixpkgs-<ISO week> with the nixpkgs node moved; its sha is the
   branch head by `git ls-remote`. No branch (the lock is current): exit 0, nothing else runs.
   With --inputs (app repos pinned by `rev=` in origin/main's flake.nix, #1688) the run bumps at most one pin. Started
   outside --start-window it exits 0 before any call. Otherwise it walks the inputs from today's ordinal modulo their
   count and takes the first due pin: its ref (HEAD without one) has moved by `git ls-remote`, and pool/NAME-<rev12>
   has no PR at its head. A branch with no PR (a run failed after its push) is resumed at its tip, with no new push,
   once that tip pins NAME at the new rev; any other tip is refused, exit 1. Then it checks with `ssh true` that the
   builder and the puller answer (no answer: exit 0).
   It writes flake.nix with only that input's line moved and runs `CMD NAME BASE FILE BRANCH`, which locks, commits
   and pushes that branch at origin/main's BASE. No branch after that: exit 1. Steps 3 to 5 then run unchanged.
3. `nix flake archive --to ssh-ng://deploy@TARGET github:OWNER/NAME/SHA` here, to the builder then the puller, so
   each has the flake's private git+ssh inputs (llm-gateway, skills, factum...) by narHash without a GitHub credential
   of its own; a failed archive starts nothing. Then `sudo systemctl start --wait nixpkgs-weekly@SHA` on the builder
   (slice 1) over ssh deploy@TARGET, then nixpkgs-weekly-pull@SHA on the puller (slice 2); a failed build skips the
   pull. A build unit that exits 0 with no manifest (its power-window condition skipped it) ends the run: exit 1, no
   pull, no PR. The puller's manifest must name the builder's drvPath for every host, else the run failed.
4. The builder's manifest, and per host from the builder's store (the new toplevel) and the host's (its running one,
   when it answers): the kernel and systemd the toplevel references, closure size and its change, NixOS release,
   NVIDIA, grub, lego and postgresql in the closure, the predicted deploy mode (live, or boot when the kernel differs
   from /run/booted-system/kernel's or systemd from /run/current-system/systemd's), and presence on CACHE.
5. The PR from the branch, or its body replaced when it exists. Class Routine only when the build and pull passed,
   every toplevel answers on CACHE, kernel and systemd moved at patch level at most and no release, NVIDIA,
   postgresql or grub major changed; else Review. Eval warnings are not recorded (the manifest has none), so a
   Routine PR still needs its reviewer.
Exit 1 when a step fails or the PR cannot be opened; the PR, when it opens, says which step failed."""

from __future__ import annotations

import argparse
import datetime
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
STATE = "/var/lib/nixpkgs-weekly"
TRIES = 3
FAILED = "Lane run failed: attempt"
WATCH = {"nvidia": r"nvidia-x11-(\d[\w.]*)", "grub": r"grub-(\d[\w.~]*)", "lego": r"lego-(\d[\w.]*)",
         "postgresql": r"postgresql-(\d[\w.]*)"}


def say(text: str) -> None:
    print(f"nixpkgs-weekly-lane: {text}", file=sys.stderr, flush=True)


def sh(*argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    out = subprocess.run(argv, capture_output=True, text=True, check=False)
    if check and out.returncode != 0:
        raise RuntimeError(f"{' '.join(argv[:6])} exited {out.returncode}: {out.stderr.strip()[-400:]}")
    return out


def remote(target: str, command: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return sh(*SSH, f"deploy@{target}", command, check=check)


def info(store: str, paths: list[str], *flags: str) -> dict[str, Any]:
    out = sh("nix", "path-info", "--json", "--json-format", "1", *flags, "--store", store, *paths, check=False)
    try:
        return {p: v for p, v in json.loads(out.stdout).items() if v is not None}
    except ValueError:
        return {}


def name(path: str) -> str:
    return path.split("/")[-1].split("-", 1)[-1]


def ref(refs: list[str], pkg: str) -> str | None:
    return next((r for r in refs if re.fullmatch(rf"{pkg}-\d[\w.\-]*", name(r))), None)


def version(path: str | None) -> str:
    return re.sub(r"^[a-z]+-", "", name(path)) if path else "?"


def watch(closure: list[str]) -> dict[str, str]:
    found = {}
    for key, pattern in WATCH.items():
        hits = sorted({m.group(1) for p in closure if (m := re.fullmatch(pattern, name(p)))})
        found[key] = ", ".join(hits) or "none"
    return found


def major(v: str, parts: int) -> str:
    return ".".join(v.split(".")[:parts])


def host_row(host: dict[str, str], builder: str, target: str | None, cache: str) -> dict[str, Any]:
    out = host["outPath"]
    new = info(f"ssh-ng://deploy@{builder}", [out], "-S").get(out, {})
    closure = list(info(f"ssh-ng://deploy@{builder}", [out], "-r"))
    kernel, systemd = ref(new.get("references", []), "linux"), ref(new.get("references", []), "systemd")
    row: dict[str, Any] = {
        "host": host["host"], "drv": host["drvPath"], "out": out, "kernel": version(kernel),
        "systemd": version(systemd), "release": re.sub(r"^nixos-system-.+?-(\d+\.\d+)\..*", r"\1", name(out)),
        "size": new.get("closureSize"), "cached": bool(info(cache, [out])), "watch": watch(closure),
        "old": None, "mode": "unknown"}
    up = remote(target, "readlink -f /run/current-system /run/booted-system/kernel /run/current-system/systemd",
                check=False) if target else None
    links = up.stdout.split() if up and up.returncode == 0 else []
    if len(links) == 3 and kernel and systemd:
        store = f"ssh-ng://deploy@{target}"
        old = info(store, [links[0]], "-S").get(links[0], {})
        row["old"] = {"kernel": version(ref(old.get("references", []), "linux")),
                      "systemd": version(ref(old.get("references", []), "systemd")),
                      "size": old.get("closureSize"), "watch": watch(list(info(store, [links[0]], "-r")))}
        same = links[1].startswith(kernel + "/") and links[2] == systemd
        row["mode"] = "live" if same else "boot"
    return row


def routine(rows: list[dict[str, Any]]) -> list[str]:
    why = [f"{r['host']}: not on the cache" for r in rows if not r["cached"]]
    for r in rows:
        o = r["old"]
        if o is None:
            why.append(f"{r['host']}: running system unread")
            continue
        for key, parts in (("kernel", 2), ("systemd", 1)):
            if major(o[key], parts) != major(r[key], parts):
                why.append(f"{r['host']}: {key} {o[key]} -> {r[key]}")
        for key, parts in (("nvidia", 1), ("postgresql", 1), ("grub", 1)):
            if {major(v, parts) for v in o["watch"][key].split(", ")} != {major(v, parts) for v in
                                                                           r["watch"][key].split(", ")}:
                why.append(f"{r['host']}: {key} {o['watch'][key]} -> {r['watch'][key]}")
    return why


def mib(n: int | None) -> str:
    return f"{n / 2**20:.0f}" if isinstance(n, int) else "?"


def body(sha: str, what: str, steps: list[str], rows: list[dict[str, Any]], failure: str | None) -> str:
    review = [failure] if failure else routine(rows)
    lines = [f"{what}, branch head `{sha}`, opened by nixpkgs-weekly-lane (#1195).", "",
             f"**Class: {'Review' if review else 'Routine'}**" + (": " + "; ".join(review) if review else ""), "",
             *[f"- {s}" for s in steps], "- eval warnings: not recorded", ""]
    if rows:
        lines += ["| host | drvPath | outPath | cache | kernel | systemd | release | closure MiB (change) | mode |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            o = r["old"] or {}
            delta = (f"{(r['size'] - o['size']) / 2**20:+.0f}" if isinstance(r["size"], int)
                     and isinstance(o.get("size"), int) else "?")
            lines.append(f"| {r['host']} | `{r['drv'].split('/')[-1]}` | `{r['out'].split('/')[-1]}` | "
                         f"{'yes' if r['cached'] else 'NO'} | "
                         f"{o.get('kernel', '?')} -> {r['kernel']} | {o.get('systemd', '?')} -> {r['systemd']} | "
                         f"{r['release']} | {mib(r['size'])} ({delta}) | {r['mode']} |")
        lines += ["", "| host | " + " | ".join(WATCH) + " |", "|---|" + "---|" * len(WATCH)]
        for r in rows:
            old = (r["old"] or {}).get("watch", {})
            lines.append(f"| {r['host']} | " + " | ".join(
                r["watch"][k] if old.get(k) in (None, r["watch"][k]) else f"{old[k]} -> {r['watch'][k]}"
                for k in WATCH) + " |")
    return "\n".join(lines) + "\n"


def pin(text: str, input_name: str) -> tuple[str, str, str, int] | None:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        m = re.fullmatch(rf'\s*{re.escape(input_name)}\.url\s*=\s*"git\+([^"?]+)\?([^"]*)";', line)
        if m:
            query = dict(kv.split("=", 1) for kv in m.group(2).split("&") if "=" in kv)
            if not re.fullmatch(r"[0-9a-f]{40}", query.get("rev", "")):
                return None
            want = query.get("ref", "HEAD")
            want = want if want == "HEAD" or want.startswith("refs/") else f"refs/heads/{want}"
            return m.group(1), want, query["rev"], i
    return None


def moved(text: str, line: int, old: str, new: str) -> str:
    lines = text.split("\n")
    lines[line] = lines[line].replace(f"rev={old}", f"rev={new}")
    return "\n".join(lines)


def tip(repo_dir: str, remote_url: str, ref: str) -> str | None:
    rows = [r.split("\t") for r in sh("git", "-C", repo_dir, "ls-remote", "--", remote_url, ref).stdout.splitlines()]
    sha = next((r[0] for r in rows if len(r) == 2 and r[1] == ref), None)
    if sha is not None and not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError(f"{remote_url} answered {sha!r} for {ref}, not a sha")
    return sha


def lookup(a: argparse.Namespace, branch: str) -> tuple[str | None, int] | None:
    prs = json.loads(sh("gh", "pr", "list", "--repo", a.repo, "--head", branch, "--state", "all",
                        "--json", "number,state,headRefOid,body").stdout)
    done = [p for p in prs if p["state"] != "OPEN"]
    if done:
        say(f"{branch}: PR #{done[0]['number']} is {done[0]['state'].lower()}: handled")
        return None
    if not prs:
        return None, 0
    m = re.search(rf"^{FAILED} (\d+) of {TRIES}$", prs[0]["body"], re.M)
    if not m:
        say(f"{branch}: PR #{prs[0]['number']} is open at {prs[0]['headRefOid'][:12]}: handled")
        return None
    if int(m.group(1)) >= TRIES:
        say(f"{branch}: PR #{prs[0]['number']} failed {m.group(1)} times: handled, left to its reviewer")
        return None
    return str(prs[0]["number"]), int(m.group(1))


def due(a: argparse.Namespace, text: str) -> tuple[str, str, str, str, int, tuple[str | None, int]] | None:
    k = datetime.date.today().toordinal() % len(a.inputs)
    for input_name in a.inputs[k:] + a.inputs[:k]:
        pinned = pin(text, input_name)
        if pinned is None:
            raise RuntimeError(f"{input_name} is not pinned by rev in origin/main's flake.nix: nothing to bump")
        url, upstream_ref, old, line = pinned
        new = tip(a.repo_dir, url, upstream_ref) or ""
        if not new:
            raise RuntimeError(f"{url} has no {upstream_ref}: nothing to bump")
        if new == old:
            say(f"{input_name} is current at {old[:12]} ({upstream_ref})")
            continue
        got = lookup(a, f"lane/{input_name}-{new[:12]}")
        if got is not None:
            return input_name, upstream_ref, old, new, line, got
    return None


def roots(text: str) -> dict[str, Any]:
    lock = json.loads(text)
    nodes = lock["nodes"]
    return {k: nodes.get(v) if isinstance(v, str) else v for k, v in nodes[lock["root"]]["inputs"].items()}


def refusal(repo_dir: str, base: str, sha: str, input_name: str, new: str) -> str | None:
    def git(*argv: str) -> str:
        return sh("git", "-C", repo_dir, *argv).stdout

    parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
    if len(parents) != 1:
        return f"has {len(parents)} parents, not one"
    if sh("git", "-C", repo_dir, "merge-base", "--is-ancestor", parents[0], base, check=False).returncode != 0:
        return f"has its parent {parents[0][:12]} off origin/main"
    files = sorted(git("diff", "--no-renames", "--name-only", parents[0], sha).split())
    want = ["flake.lock", "flake.nix"] if new else ["flake.lock"]
    if files != want:
        return f"changes {', '.join(files) or 'nothing'}, not only {' and '.join(want)}"
    if new:
        before = git("show", f"{parents[0]}:flake.nix")
        pinned = pin(before, input_name)
        if pinned is None or git("show", f"{sha}:flake.nix") != moved(before, pinned[3], pinned[2], new):
            return f"has a flake.nix other than its parent's with only {input_name}'s rev moved to {new[:12]}"
    old_lock, new_lock = (roots(git("show", f"{c}:flake.lock")) for c in (parents[0], sha))
    if old_lock.keys() != new_lock.keys() or any(old_lock[k] != new_lock[k] for k in old_lock if k != input_name):
        return f"moves a root input's lock other than {input_name}'s"
    node = new_lock.get(input_name)
    if new and not (isinstance(node, dict) and node.get("locked", {}).get("rev") == new):
        return f"does not lock {input_name} at {new[:12]}"
    return None


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def in_window(window: str) -> bool:
    days, _, hours = window.rpartition(" ")
    first, _, last = (days or "Mon-Sun").partition("-")
    lo, hi = (datetime.time.fromisoformat(t) for t in hours.split("-"))
    now = datetime.datetime.now()
    return DAYS.index(first) <= now.weekday() <= DAYS.index(last or first) and lo <= now.time() <= hi


def lock_date(repo_dir: str, rev: str) -> str:
    out = sh("git", "-C", repo_dir, "show", f"{rev}:flake.lock", check=False)
    try:
        node = json.loads(out.stdout)["nodes"]["nixpkgs"]["locked"]
        when = datetime.datetime.fromtimestamp(node["lastModified"], datetime.UTC).date()
        return f"{when} ({node['rev'][:8]})"
    except (ValueError, KeyError, TypeError):
        return "?"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="nixpkgs-weekly-lane")
    for arg in ("--repo-dir", "--repo", "--update", "--builder", "--puller", "--cache", "--targets"):
        p.add_argument(arg, required=True)
    p.add_argument("--inputs", nargs="+")
    p.add_argument("--start-window", default="00:00-23:59")
    a = p.parse_args(argv)
    targets: dict[str, str] = json.loads(a.targets)
    if a.inputs and not in_window(a.start_window):
        say(f"started outside {a.start_window}, too late for the builder's power window: no call made")
        return 0
    auth = sh("gh", "auth", "status", "--hostname", "github.com", check=False)
    if auth.returncode != 0:
        say(f"gh is not signed in for this user: {auth.stderr.strip()[-300:]}; nothing pushed")
        return 1
    sh("git", "-C", a.repo_dir, "fetch", "-q", "origin", "main")
    base = sh("git", "-C", a.repo_dir, "rev-parse", "origin/main").stdout.strip()
    new = ""
    if not a.inputs:
        week = datetime.date.today().isocalendar()
        branch, input_name = f"lane/nixpkgs-{week.year}-W{week.week:02d}", "nixpkgs"
        got = lookup(a, branch)
        if got is None:
            return 0
        sh(a.update, input_name, base, "", branch)
    else:
        text = sh("git", "-C", a.repo_dir, "show", f"{base}:flake.nix").stdout
        picked = due(a, text)
        if picked is None:
            say("every pin is current or handled, nothing to build")
            return 0
        input_name, upstream_ref, old, new, line, got = picked
        for target in (a.builder, a.puller):
            if remote(target, "true", check=False).returncode != 0:
                say(f"{target} down or asleep: skipped before the {input_name} bump")
                return 0
        branch = f"lane/{input_name}-{new[:12]}"
        with tempfile.NamedTemporaryFile("w", suffix="-flake.nix") as f:
            f.write(moved(text, line, old, new))
            f.flush()
            sh(a.update, input_name, base, f.name, branch)
    sha = tip(a.repo_dir, "origin", f"refs/heads/{branch}")
    if sha is None:
        say(f"the update pushed no {branch}" if a.inputs else f"no {branch}: the nixpkgs lock is current, nothing to build")
        return 1 if a.inputs else 0
    sh("git", "-C", a.repo_dir, "fetch", "-q", "origin", "main", f"refs/heads/{branch}")
    why = refusal(a.repo_dir, base, sha, input_name, new)
    if why:
        say(f"{branch} at {sha[:12]} {why}: refusing to archive, build or open a PR from it")
        return 1
    if not a.inputs:
        lock = f"nixpkgs {lock_date(a.repo_dir, 'origin/main')} -> {lock_date(a.repo_dir, sha)}"
        title, what = f"flake: weekly {lock}", f"Weekly nixpkgs bump, {lock}"
    else:
        lock = f"{input_name} {old[:8]} -> {new[:8]}"
        title, what = f"flake: {lock}", f"Pin bump, {lock} ({upstream_ref})"
    steps: list[str] = []
    failure: str | None = None
    rows: list[dict[str, Any]] = []
    manifest: dict[str, Any] = {}
    units: tuple[tuple[str, str], ...] = ((a.builder, f"nixpkgs-weekly@{sha}.service"),
                                          (a.puller, f"nixpkgs-weekly-pull@{sha}.service"))
    lane_unit = "input-bump-lane" if a.inputs else "nixpkgs-weekly-lane"
    for target in (a.builder, a.puller):
        for attempt in range(1, TRIES + 1):
            archive = sh("nix", "flake", "archive", "--to", f"ssh-ng://deploy@{target}", f"github:{a.repo}/{sha}",
                         check=False)
            if archive.returncode == 0:
                break
            say(f"nix flake archive to {target}, try {attempt} of {TRIES}, exited {archive.returncode}:\n"
                f"{archive.stderr.strip()}")
        if archive.returncode != 0:
            failure = (f"nix flake archive of {sha[:12]} to {target} failed {TRIES} times (exit {archive.returncode}): "
                       f"`journalctl -u {lane_unit}` on {socket.gethostname()}")
            steps.append(failure)
            units = ()
            break
        steps.append(f"flake and inputs archived to {target}")
    for target, unit in units:
        start = time.monotonic()
        rc = remote(target, f"sudo systemctl start --wait {unit}", check=False).returncode
        took = f"{(time.monotonic() - start) / 60:.0f} min"
        if rc != 0:
            tail = remote(target, f"sudo journalctl -u {unit} -n 30 -o cat --no-pager", check=False).stdout
            say(f"{unit} on {target} exited {rc}, its journal's last lines:\n{tail.strip()}")
            failure = f"{unit} on {target} failed (exit {rc}, {took}): `journalctl -u {unit}` on {target}"
            steps.append(failure)
            break
        steps.append(f"{unit} on {target}: ok, {took}")
        if target == a.builder:
            read = remote(a.builder, f"cat {STATE}/{sha}/manifest.json", check=False)
            if read.returncode != 0:
                say(f"{unit} on {target} exited 0 but wrote no manifest (its power-window condition skipped it?): "
                    "no pull, no PR")
                return 1
            manifest = json.loads(read.stdout)
    if failure is None:
        read = remote(a.puller, f"cat {STATE}/{sha}/manifest.json", check=False)
        pulled = {h["host"]: h["drvPath"] for h in json.loads(read.stdout or "{}").get("hosts", [])}
        built = {h["host"]: h["drvPath"] for h in manifest["hosts"]}
        differ = sorted(h for h in built.keys() | pulled.keys() if built.get(h) != pulled.get(h))
        if differ:
            failure = f"{a.puller}'s drvPaths differ from {a.builder}'s: {', '.join(differ)}"
            steps.append(failure)
        else:
            steps.append(f"{a.puller} evaluated the same {len(built)} drvPaths as {a.builder}")
    if failure is None:
        steps.append("checks: not run on the builder; this PR's push checks and the scheduled gate on main run them")
        rows = [host_row(h, a.builder, targets.get(h["host"]), a.cache) for h in manifest["hosts"]]
    text = body(sha, what, steps, rows, failure) + (f"\n{FAILED} {got[1] + 1} of {TRIES}\n" if failure else "")
    now = tip(a.repo_dir, "origin", f"refs/heads/{branch}")
    if now != sha:
        say(f"{branch} moved from {sha[:12]} to {now} while it was built: no PR opened or edited")
        return 1
    number = got[0]
    if number:
        sh("gh", "pr", "edit", number, "--repo", a.repo, "--body", text)
    else:
        made = sh("gh", "pr", "create", "--repo", a.repo, "--base", "main", "--head", branch,
                  "--title", title, "--body", text).stdout
        number = re.findall(r"/pull/(\d+)", made)[-1]
    head_oid = json.loads(sh("gh", "pr", "view", number, "--repo", a.repo, "--json", "headRefOid").stdout)["headRefOid"]
    if head_oid != sha:
        moved_off = (f"the branch moved to `{head_oid}` after `{sha}` was validated: the build reported here is of "
                     f"{sha} only")
        sh("gh", "pr", "edit", number, "--repo", a.repo, "--body", body(sha, what, steps, rows, moved_off))
        say(f"PR #{number}: {moved_off}")
        return 1
    say(f"{'updated' if got[0] else 'opened'} PR #{number} for {branch} at {sha[:12]}"
        + (f": {failure}" if failure else ""))
    return 1 if failure else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as e:
        say(str(e))
        sys.exit(1)
