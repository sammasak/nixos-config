#!/usr/bin/env python3
"""`just deploy HOST` and `just dry-activate HOST` against stub git, nix, ssh, sudo, systemd-run and systemctl on PATH.
deploy starts the host's deploy unit (modules/homelab/deploy-units.nix) through sudo and waits, its exit status the
unit's. deploy-rs's --dry-activate exits 0 whatever the dry activation did, so dry-activate reruns
switch-to-configuration dry-activate over ssh and exits non-zero, with its output, when that or the closure diff fails,
and 0 when both pass; deploy-rs and the toplevel's evaluation run as this user in a system unit in
system-nixwork.slice under the deploy units' caps, never `systemd-run --user`, whose unit stays in user.slice, and only
with the deploy lane held. Every private (sammasak) input of flake.lock is git over ssh, so a deploy as the user
fetches a new pin with that user's key; a github: input would need the root-only nix access token."""
import json
import os
import pwd
import pathlib
import shutil
import subprocess
import tempfile
import time

from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent


STUBS = {
    "bin/systemd-run": 'echo "systemd-run $*" >> "$LOG"; while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done; shift; exec "$@"',
    # `nix run … deploy-rs -- … --dry-activate` is deploy-rs, which prints success over a failed dry activation
    "bin/nix": """echo "nix $*" >> "$LOG"
case "$*" in
  "flake archive"*) echo "archive NIX_SSHOPTS=$NIX_SSHOPTS" >> "$LOG"; [ -z "${ARCHIVE_ERR:-}" ] || { echo "error: $ARCHIVE_ERR" >&2; exit 1; } ;;
  run*--dry-activate*) echo "Completed dry-activate!" ;;
  *toplevel*) printf '%s' "$FIX/top" ;;
  *hostname*) printf target ;;
  *diff-closures*) exit "${DIFF_RC:-0}" ;;
esac""",
    "bin/ssh": """echo "ssh $*" >> "$LOG"; while [ $# -gt 0 ] && [ "${1#deploy@}" = "$1" ]; do shift; done; [ $# -gt 0 ] || exit 2; shift
# STDIN_PROBE: a line on this ssh's stdin, which a real ssh forwards eagerly, is logged
[ -z "${STDIN_PROBE:-}" ] || ! IFS= read -r -t 1 line || echo "ssh read stdin: $line" >> "$LOG"
exec bash -c "$*"
""",
    "bin/gh": 'echo "gh $*" >> "$LOG"',
    "bin/sudo": 'echo "sudo $*" >> "$LOG"; exec "$@"',
    "bin/systemctl": 'echo "systemctl $*" >> "$LOG"; case "$*" in start*) exit "${START_RC:-0}" ;; esac',
    "top/bin/switch-to-configuration": 'echo "would restart: x.service"; [ "$1" = dry-activate ]; exit "${DRY_RC:-0}"',
}


def run(recipe, host="acer-swift", *args, stdin=None, lane=None, **env):
    """stdin: text on the recipe's stdin (default: the test's own); lane: the deploy lane file (default: a fresh one)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        for rel, body in STUBS.items():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp / rel).write_text("#!/usr/bin/env bash\n" + body + "\n")
            (tmp / rel).chmod(0o755)
        (tmp / "log").touch()
        proc = subprocess.Popen([shutil.which("just"), "--justfile", str(ROOT / "Justfile"), "--working-directory", str(tmp),
                                 recipe, host, *args], stdin=subprocess.PIPE if stdin is not None else None, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True,
                                env=dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", FIX=str(tmp),
                                         LOG=str(tmp / "log"), DEPLOY_LANE=str(lane or tmp / "lane"), **env))
        out = proc.communicate(stdin)[0]
        return proc.returncode, out, (tmp / "log").read_text()


USER = pwd.getpwuid(os.getuid()).pw_name
IN_SLICE = (f"sudo systemd-run --quiet --uid={USER} --slice=system-nixwork.slice --pipe --wait --collect "
           "--expand-environment=no -p MemoryMax=6G -p MemorySwapMax=0 -p OOMScoreAdjust=-500 --working-directory=")


def in_slice(log, command):
    """the log's sudo lines that run COMMAND in a system unit in system-nixwork.slice, with the caller's PATH and agent"""
    return [l for l in log.splitlines() if l.startswith(IN_SLICE) and "--setenv=PATH=" in l and "--setenv=NIX_SSHOPTS=" in l
            and "--setenv=SSH_AUTH_SOCK=" in l and l.endswith(" -- " + command)]


rc, out, log = run("deploy")
check(rc == 0 and "sudo systemctl start --wait deploy-acer-swift.service" in log.splitlines()
      and "deploy-rs" not in log and "nix " not in log,
      f"deploy: starts deploy-acer-swift.service through sudo and waits for it, no deploy-rs of its own (rc {rc}: {log!r})")
rc, out, log = run("deploy", START_RC="3")
check(rc == 3, f"deploy: a failed unit fails the recipe with systemctl's status (rc {rc})")
rc, out, log = run("deploy", host="lenovo")
check(rc == 0 and "sudo systemctl start --wait deploy-lenovo.service" in log.splitlines() and "deploy-rs" not in log,
      f"deploy: lenovo, the deployer, starts its own timer-less deploy-lenovo.service, which records (rc {rc}: {log!r})")
rc, out, log = run("deploy", host="nonesuch")
check(rc != 0 and "systemctl" not in log, f"deploy: a name that is not a deploy node is refused before systemctl (rc {rc})")

rc, out, log = run("dry-activate")
check(rc == 0 and "--dry-activate" in log, f"dry-activate: a passing dry activation exits 0 (rc {rc}: {out.strip()})")
check(len(in_slice(log, "nix run --inputs-from . deploy-rs -- .#acer-swift --skip-checks --dry-activate")) == 1
      and len(in_slice(log, "nix eval --raw .#nixosConfigurations.acer-swift.config.system.build.toplevel.outPath")) == 1
      and "systemd-run --user" not in log,
      f"dry-activate: deploy-rs and the toplevel's evaluation run in system-nixwork.slice under the caps ({log!r})")
check("ssh -o StrictHostKeyChecking=yes deploy@target sudo " in log and "/top/bin/switch-to-configuration dry-activate" in log
      and "diff-closures /run/current-system" in log,
      "dry-activate: it reruns on the node's hostname through the deploy user's sudo, then the closure diff")
check("would restart" not in out, "dry-activate: a passing rerun stays quiet: deploy-rs already printed its output")
rc, out, log = run("dry-activate", NIX_CONFIG="access-tokens = github.com=fixture", NIX_SSHOPTS="-o Port=2222")
check(rc == 0 and "NIX_CONFIG" not in log and "fixture" not in log and "--setenv=NIX_SSHOPTS=-o Port=2222" in log,
      "dry-activate: NIX_SSHOPTS reaches the unit (deploy-rs copies over ssh); NIX_CONFIG, the home of access-tokens, never "
      "does: sudo's argv is in the journal, and every private input is git+ssh")

typed = "typed meanwhile\n" * 200
for recipe, kw in (("dry-activate", {}),):
    rc, out, log = run(recipe, stdin=typed, STDIN_PROBE="1", **kw)
    read = [l for l in log.splitlines() if l.startswith("ssh read stdin")]
    check(rc == 0 and log.count("\nssh ") >= 2 and not read,
          f"{recipe}: no ssh reads the recipe's stdin, so a run in the background from a terminal is not stopped on "
          f"SIGTTIN ({len(read)} read, rc {rc})")

rc, out, log = run("dry-activate", DRY_RC="3")
check(rc != 0 and "Completed dry-activate!" in out and "dry activation of acer-swift failed (exit 3)" in out,
      f"dry-activate: a seeded failing dry activation exits non-zero though deploy-rs reported success (rc {rc}: {out.strip()})")
check("would restart: x.service" in out and "diff-closures" in log,
      "dry-activate: the failing run's output is printed and the closure diff still runs")

rc, out, log = run("dry-activate", DIFF_RC="1")
check(rc != 0 and "closure diff on acer-swift failed (exit 1)" in out,
      f"dry-activate: a failing closure diff fails the recipe (rc {rc}: {out.strip()[-200:]})")

SHA = "d5838fdb106cc3d1ffcaaf46ec9b91b6b60bf373"
rc, out, log = run("check-commit", SHA, "a", "b")
lines = log.splitlines()
archive = [i for i, l in enumerate(lines) if l.startswith("nix flake archive --to ssh-ng://deploy@acer-swift github:sammasak/nixos-config/" + SHA)]
build = [i for i, l in enumerate(lines) if l.startswith("ssh ") and "#checks.x86_64-linux." in l]
check(rc == 0 and len(archive) == 1 and len(build) == 2 and archive[0] < build[0]
      and "archive NIX_SSHOPTS=-o BatchMode=yes -o ConnectTimeout=5" in lines
      and sum("state=success" in l for l in lines if l.startswith("gh ")) == 2,
      f"check-commit: copies the commit's inputs to the builder in batch mode before it builds each check (rc {rc}: {log!r})")
rc, out, log = run("check-commit", SHA, "a", "b", ARCHIVE_ERR="Failed to fetch git repository")
gh = [l for l in log.splitlines() if l.startswith("gh ")]
check(rc == 1 and "ssh " not in log and len(gh) == 2 and all("state=error" in l and "Failed to fetch" in l for l in gh),
      f"check-commit: a failed archive posts error for every check and builds nothing (rc {rc}: {log!r})")

# the activation's user-unit warning (scripts/shadowed-user-units.sh), on homes in a temporary directory
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    units = tmp / "etc-systemd-user"
    units.mkdir()
    for n in ("pi-forward.service", "kept.service", "linked.service"):
        (units / n).write_text(f"[Service]\nExecStart=/nix/store/x-{n}\n")
    user = tmp / "home" / "lukas" / ".config" / "systemd" / "user"
    user.mkdir(parents=True)
    (user / "pi-forward.service").write_text("[Service]\nExecStart=/home/lukas/bin/forward\n")
    (user / "linked.service").symlink_to(units / "linked.service")
    (user / "kept.service.d").mkdir()
    (user / "own.service").write_text("[Service]\nExecStart=/bin/true\n")
    (units / "default.target").write_text("[Unit]\n")
    (user / "default.target.wants").mkdir()
    (user / "default.target.requires").mkdir()
    other = tmp / "home" / "other"
    other.mkdir()
    r = subprocess.run(["bash", str(ROOT / "scripts/shadowed-user-units.sh"), str(tmp / "home" / "lukas"), str(other),
                        str(tmp / "absent")], env=dict(os.environ, SYSTEM_USER_UNITS=str(units)), capture_output=True, text=True)
    lines = sorted(r.stderr.splitlines())
    check(r.returncode == 0 and len(lines) == 2 and "pi-forward.service shadows the NixOS user unit" in lines[1]
          and "kept.service.d overrides the NixOS user unit kept.service" in lines[0],
          f"activation: a home's own copy of a NixOS user unit, and a .d override, are warned; a link to the same file, "
          f"a unit NixOS lacks, .wants and .requires directories (merged, not shadowing) and a home without the "
          f"directory are not; it never fails ({r.returncode}, {lines})")
    report = tmp / "run" / "shadowed-user-units"
    report.parent.mkdir()
    env = dict(os.environ, SYSTEM_USER_UNITS=str(units), SHADOW_REPORT=str(report))
    r = subprocess.run(["bash", str(ROOT / "scripts/shadowed-user-units.sh"), str(tmp / "home" / "lukas"), str(other)],
                       env=env, capture_output=True, text=True)
    written = sorted(report.read_text().splitlines()) if report.exists() else []
    check(r.returncode == 0 and len(written) == 2 and [f"warning: {w}" for w in written] == lines
          and oct(report.stat().st_mode & 0o777) == "0o644" and [p.name for p in report.parent.iterdir()] == [report.name],
          f"activation: with SHADOW_REPORT the same findings go to the report, readable by all, no temporary left ({written})")
    r = subprocess.run(["bash", str(ROOT / "scripts/shadowed-user-units.sh"), str(other)], env=env, capture_output=True, text=True)
    check(r.returncode == 0 and report.exists() and report.read_text() == "",
          "activation: a clean scan replaces the report with an empty one, so a fixed home clears the check")
    r = subprocess.run(["bash", str(ROOT / "scripts/shadowed-user-units.sh"), str(tmp / "home" / "lukas")],
                       env=dict(env, SHADOW_REPORT=str(tmp / "nodir" / "r")), capture_output=True, text=True)
    check(r.returncode == 0 and "could not write" in r.stderr,
          f"seeded: an unwritable report is a warning and the activation still succeeds ({r.returncode}: {r.stderr.strip()[-120:]})")

nodes = json.loads((ROOT / "flake.lock").read_text())["nodes"]
private = {n: v for n, v in nodes.items() if "sammasak" in json.dumps(v.get("original", {}))}
check(private and all(v[k]["type"] == "git" and v[k]["url"].startswith("ssh://git@github.com/sammasak/")
                      for v in private.values() for k in ("original", "locked")),
      f"flake.lock: every private input is git+ssh, fetchable without the root-only token ({sorted(private)})")

# the deploy lane (/run/deploy/lane.lock on lenovo), which the deploy units take: dry-activate waits for it
with tempfile.TemporaryDirectory() as held:
    lane = pathlib.Path(held) / "lane"
    lane.touch()
    deploy = subprocess.Popen(["flock", str(lane), "sleep", "3"])
    time.sleep(0.5)
    t0 = time.monotonic()
    rc, out, log = run("dry-activate", lane=lane)
    took = time.monotonic() - t0
    deploy.wait()
    check(rc == 0 and took >= 2, f"dry-activate: a held deploy lane makes it wait, then run ({took:.1f}s, rc {rc})")

finish()
