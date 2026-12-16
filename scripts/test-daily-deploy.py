"""pkgs/daily-deploy against a throwaway origin, without Nix or a network: ssh, nix and just are stubs driven by a
world file, platform-record and nixwork_run.py are committed stubs. It deploys origin/main's current head by sha with
no green gate required, in the configured order; nothing when the scheduled gate failed on exactly that head (an
unreadable, empty, older or passing record does not block); skips a
host already on that head's system, one that does not answer ssh and, past the cutoff, the hosts with a power window;
stops at the first failed or rolled-back deploy and at the first failed check after one (failed units); records verified or
verify-failed through platform-record's deploy kind; never passes DEPLOY_UNGATED on; refuses lenovo in its order;
runs `just prebuild` right before the deploy of a host in `prebuild`, capped apart from the deploy's bound and msi's
power-off, skips it at once when msi is down or about to power off, and deploys the host whether it passed or not.
Then the wiring, from the gate probe: on lenovo by default, a user unit and an afternoon timer, off with the switch,
absent elsewhere."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gate_probe import check, finish  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROG = ROOT / "pkgs/daily-deploy/daily_deploy.py"
ORDER = ["acer-swift", "msi-ms7758", "asus-b460m", "black-pi"]
ZONE = "Europe/Stockholm"

SSH_STUB = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
t = pathlib.Path(os.environ["T"])
world = json.loads((t / "world.json").read_text())
target = next(a for a in sys.argv[1:] if a.startswith("deploy@"))[7:]
cmd = sys.argv[-1]
with (t / "calls").open("a") as f:
    f.write(json.dumps(["ssh", target, cmd]) + "\n")
if target in world["down"]:
    sys.exit(255)
if cmd.startswith("cat /var/lib/scheduled-gate/"):
    if world["gate"] is None:
        sys.exit(1)
    print(world["gate"])
elif cmd == "true":
    pass
elif cmd == "readlink -f /run/current-system":
    print(world["running"].get(target, "/nix/store/old-system"))
elif cmd.startswith("systemctl --failed"):
    print(world["failed"].get(target, ""), end="")
else:
    sys.exit(99)
'''

NIX_STUB = r'''#!/usr/bin/env bash
set -eu
echo "[\"nix\", \"$PWD\", \"$*\"]" >> "$T/calls"
attr=${@: -1}
case $attr in
  .#deploy.nodes.*.hostname) h=${attr#.#deploy.nodes.}; echo -n "${h%.hostname}" ;;
  *toplevel.outPath) h=${attr#.#nixosConfigurations.}; echo -n "/nix/store/top-${h%%.*}-$(git rev-parse --short=12 HEAD)" ;;
  *) exit 98 ;;
esac
'''

JUST_STUB = r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys
t = pathlib.Path(os.environ["T"])
world = json.loads((t / "world.json").read_text())
recipe, host = sys.argv[1], sys.argv[2]
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
with (t / "calls").open("a") as f:
    f.write(json.dumps(["just", host, head, "DEPLOY_UNGATED" in os.environ, recipe]) + "\n")
out = world[recipe].get(host, {"rc": 0, "text": f"{recipe} ok"})
import time
if out.get("grandchild"):
    trap = "trap '' TERM" if out["grandchild"] == "stubborn" else f"trap 'sleep 1; echo stopped > {t}/gc; exit 0' TERM"
    gc = subprocess.Popen(["bash", "-c", f"{trap}; echo $$ > {t}/gc.pid; while :; do sleep 0.1; done"])
time.sleep(out.get("sleep", 0))
print(out["text"])
sys.exit(out["rc"])
'''


def hermetic(text):
    """A stub's `#!/usr/bin/env` line resolved here, so it also runs where /usr/bin/env does not exist (a build sandbox)."""
    return text.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1).replace(
        "#!/usr/bin/env bash", f"#!{shutil.which('bash')}", 1)


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def at(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(2026, 12, 9, h, m, tzinfo=ZoneInfo(ZONE)).timestamp()


with tempfile.TemporaryDirectory() as tmp:
    t = pathlib.Path(tmp)
    bin_dir, origin, work = t / "bin", t / "origin.git", t / "work"
    bin_dir.mkdir()
    for name, text in (("ssh", SSH_STUB), ("nix", NIX_STUB), ("just", JUST_STUB)):
        (bin_dir / name).write_text(hermetic(text))
        (bin_dir / name).chmod(0o755)
    git("init", "--quiet", "--bare", "--initial-branch=main", str(origin), cwd=t)
    git("clone", "--quiet", str(origin), str(work), cwd=t)
    for rel, text in (("scripts/nixwork_run.py", '#!/usr/bin/env bash\nexec "$@"\n'),
                      ("pkgs/platform-record/platform_record.py",
                       '#!/usr/bin/env bash\necho "$*" >> "$T/records"\n'),
                      ("scripts/deferred-checks.py",
                       'import json, os, pathlib, sys\n'
                       'w = json.loads(pathlib.Path(os.environ["T"], "world.json").read_text())\n'
                       'pathlib.Path(os.environ["T"], "deferred-called").write_text(sys.argv[1])\n'
                       'sys.exit(w["deferredRc"])\n')):
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(hermetic(text))
        p.chmod(0o755)

    def commit(msg):
        (work / "f").write_text(msg)
        git("add", "-A", cwd=work)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-m", msg, cwd=work)
        git("push", "--quiet", "origin", "HEAD:main", cwd=work)
        return git("rev-parse", "HEAD", cwd=work)

    green = commit("one")
    newer = commit("two")
    state = t / "state"
    config = {"repo": str(origin), "state": str(state), "gateHost": "acer-swift",
              "gateState": "/var/lib/scheduled-gate/state.json", "order": ORDER, "never": ["lenovo"],
              "timezone": ZONE, "cutoff": "20:30", "windowed": {"msi-ms7758": "21:00", "asus-b460m": "21:00"},
              "prebuild": ["black-pi"], "prebuilder": "msi-ms7758", "prebuildTimeout": 300, "deployTimeout": 600}
    gate_pass = json.dumps({"head": green, "result": "pass", "green": green})

    def world(**over):
        w = {"gate": gate_pass, "down": [], "running": {}, "failed": {}, "deferredRc": 0,
             "deploy": {}, "prebuild": {}}
        w.update(over)
        return w

    def go(w, now="14:00", cfg=None, extra_env=None):
        for f in ("calls", "records", "deferred-called"):
            (t / f).unlink(missing_ok=True)
        (t / "world.json").write_text(json.dumps(w))
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "T": str(t),
               "DAILY_DEPLOY_CONFIG": json.dumps(cfg or config), **(extra_env or {})}
        r = subprocess.run([sys.executable, str(PROG), "--now", str(at(now))], env=env, capture_output=True,
                           text=True, timeout=120)
        calls = [json.loads(ln) for ln in (t / "calls").read_text().splitlines()] if (t / "calls").exists() else []
        records = (t / "records").read_text().splitlines() if (t / "records").exists() else []
        deploys = [c[1:] for c in calls if c[0] == "just" and c[4] == "deploy"]
        return r, calls, records, deploys

    r, calls, records, deploys = go(world(gate=json.dumps({"head": newer, "result": "fail", "green": green})))
    check(r.returncode == 0 and not deploys and f"failed on {newer[:12]}" in r.stderr,
          f"a gate that failed on exactly origin/main's head deploys nothing and says so ({deploys}; {r.stderr.strip()[-200:]})")
    r, calls, records, deploys = go(world(gate=json.dumps({"head": green, "result": "fail", "green": ""})))
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER and all(d[1] == newer for d in deploys),
          f"a fail on an older head does not block main ({deploys})")
    r, calls, records, deploys = go(world(gate=None))
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER and "not blocking" in r.stderr,
          f"no gate record (unreadable state) deploys main ({deploys}; {r.stderr.strip()[-200:]})")
    r, calls, records, deploys = go(world(gate=json.dumps({"head": "", "result": "", "green": ""})))
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER, f"an empty gate record deploys main ({deploys})")
    r, calls, records, deploys = go(world(gate="not json"))
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER and "does not parse" in r.stderr,
          f"an unparsable gate record deploys main ({deploys})")

    r, calls, records, deploys = go(world(), extra_env={"DEPLOY_UNGATED": "1"})
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER,
          f"with a pass on an older head every host is deployed in order acer, msi, asus, black-pi ({deploys}; {r.stderr.strip()[-300:]})")
    check(all(d[1] == newer for d in deploys) and green != newer,
          "it deploys origin/main's current head, not the older head the gate passed on")
    check(not any(d[2] for d in deploys), "DEPLOY_UNGATED in its environment never reaches just deploy")
    check(not (t / "deferred-called").exists(), "it never asks deferred-checks")
    check(len(records) == 4 and all("result=verified" in ln and f"sha={newer[:7]}" in ln for ln in records)
          and all(ln.startswith("deploy node=") for ln in records),
          f"each host's checks after its deploy are recorded as a platform deploy record, result=verified ({records})")
    justs = [(c[4], c[1]) for c in calls if c[0] == "just"]
    check(justs == [("deploy", h) for h in ORDER[:-1]] + [("prebuild", "black-pi"), ("deploy", "black-pi")]
          and not any(c[3] for c in calls if c[0] == "just") and "black-pi: its closure is prebuilt" in r.stderr,
          f"black-pi, and only black-pi, is prebuilt on msi right before its deploy, without DEPLOY_UNGATED ({justs})")
    off = "prebuild: msi-ms7758 is off, unreachable or cannot run aarch64-linux (not woken)"
    r, calls, records, deploys = go(world(prebuild={"black-pi": {"rc": 1, "text": off + "\nerror: recipe failed"}}))
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER and len(records) == 4
          and f"prebuild exited 1 ({off}): the deploy builds what the caches lack on black-pi" in r.stderr,
          f"a failed prebuild (msi off) is said with its reason and black-pi is still deployed, building on itself "
          f"({deploys}; {r.stderr.strip()[-300:]})")
    r, calls, records, deploys = go(world(running={"black-pi": f"/nix/store/top-black-pi-{newer[:12]}"}))
    check(r.returncode == 0 and not any(c[4] == "prebuild" for c in calls if c[0] == "just"),
          f"black-pi already on the head is not prebuilt ({[c for c in calls if c[0] == 'just']})")
    r, calls, records, deploys = go(world(prebuild={"black-pi": {"rc": 0, "text": "slow", "sleep": 5}}),
                                    cfg={**config, "prebuildTimeout": 2})
    check(r.returncode == 0 and [d[0] for d in deploys] == ORDER
          and "black-pi: just prebuild ran past 2 s" in r.stderr and "prebuild exited 124" in r.stderr
          and "black-pi: just deploy black-pi (bounded to 10 min" in r.stderr,
          f"a prebuild past its own cap is stopped as exit 124 and black-pi is still deployed with its whole bound "
          f"({deploys}; {r.stderr.strip()[-300:]})")
    real = {**config, "deployTimeout": 21600, "prebuildTimeout": 10800}
    r, calls, records, deploys = go(world(), cfg=real)
    check("black-pi: just prebuild black-pi (bounded to 180 min" in r.stderr
          and "black-pi: just deploy black-pi (bounded to 360 min" in r.stderr,
          f"with the module's numbers at 14:00 the prebuild is capped at 3 h and the deploy keeps its 6 h "
          f"({r.stderr.strip()[-400:]})")
    r, calls, records, deploys = go(world(), now="19:30", cfg=real)
    check(any(f"black-pi: just prebuild black-pi (bounded to {m} min" in r.stderr for m in (84, 85))
          and "black-pi: just deploy black-pi (bounded to 360 min" in r.stderr,
          f"at 19:30 the prebuild ends 5 min before msi's 21:00 power-off, the deploy still gets 6 h "
          f"({r.stderr.strip()[-400:]})")
    r, calls, records, deploys = go(world(), now="20:15", cfg=real)
    check([d[0] for d in deploys] == ORDER and not any(c[0] == "just" and c[4] == "prebuild" for c in calls)
          and "black-pi: no prebuild" in r.stderr,
          f"within the hour before msi's power-off no prebuild starts and black-pi deploys at once ({deploys})")
    r, calls, records, deploys = go(world(down=["msi-ms7758"]))
    probes = [c for c in calls if c[0] == "ssh" and c[1] == "msi-ms7758"]
    check([d[0] for d in deploys] == ["acer-swift", "asus-b460m", "black-pi"] and len(probes) == 1
          and not any(c[0] == "just" and c[4] == "prebuild" for c in calls) and "black-pi: no prebuild" in r.stderr,
          f"msi down earlier in the run: black-pi's prebuild is skipped without another ssh to msi, no evaluation "
          f"({probes}; {r.stderr.strip()[-300:]})")
    r, calls, records, deploys = go(world(), cfg={**config, "order": ["acer-swift", "black-pi"]})
    check(any(c[0] == "ssh" and c[1] == "msi-ms7758" and c[2] == "true" for c in calls)
          and any(c[0] == "just" and c[4] == "prebuild" for c in calls),
          f"msi not in the run's order is probed with ssh before the prebuild ({[c for c in calls if c[1] == 'msi-ms7758']})")

    r, calls, records, deploys = go(world(failed={"acer-swift": "foo.service loaded failed failed Foo\n"}))
    check(r.returncode == 1 and [d[0] for d in deploys] == ["acer-swift"] and "failed_units=1" in records[0]
          and "foo.service" in r.stderr, f"a failed unit after the deploy stops the run ({records})")
    r, calls, records, deploys = go(world(deploy={"msi-ms7758": {"rc": 1, "text": "deploy failed"}}))
    check(r.returncode == 1 and [d[0] for d in deploys] == ["acer-swift", "msi-ms7758"],
          f"a failed deploy stops the run: asus and black-pi are not deployed ({deploys})")
    r, calls, records, deploys = go(world(deploy={"acer-swift": {"rc": 0, "text": "deploy: rolled_back=1"}}))
    check(r.returncode == 1 and [d[0] for d in deploys] == ["acer-swift"] and not records,
          f"a rollback stops the run, even with exit 0 ({deploys})")

    recipe = (ROOT / "Justfile").read_text().splitlines()
    echo = "just deploy msi\n" + "\n".join(line for line in recipe if "rolled=0;" in line or "rolled_back" in line)
    check("rolled_back" in echo and "rolled=0;" in echo, "the echo fixture is built from the Justfile's rollback lines")
    r, calls, records, deploys = go(world(deploy={"msi-ms7758": {"rc": 0, "text": echo + "\ndeploy ok"}}))
    check(r.returncode == 0 and [d[0] for d in deploys] == ["acer-swift", "msi-ms7758", "asus-b460m", "black-pi"],
          f"the recipe's own echoed text is not a rollback: the run goes on ({deploys})")
    r, calls, records, deploys = go(world(deploy={"msi-ms7758": {"rc": 0, "text": echo + "\ndeploy: rolled_back=1"}}))
    check(r.returncode == 1 and [d[0] for d in deploys] == ["acer-swift", "msi-ms7758"],
          f"the recipe's rollback marker after the echo stops the run ({deploys})")

    r, calls, records, deploys = go(world(down=["msi-ms7758"]))
    check(r.returncode == 0 and [d[0] for d in deploys] == ["acer-swift", "asus-b460m", "black-pi"]
          and "does not answer ssh" in r.stderr, f"a host that is down is skipped, never woken; the rest go on ({deploys})")
    r, calls, records, deploys = go(world(running={"asus-b460m": f"/nix/store/top-asus-b460m-{newer[:12]}"}))
    check(r.returncode == 0 and [d[0] for d in deploys] == ["acer-swift", "msi-ms7758", "black-pi"]
          and "already runs" in r.stderr, f"a host already on that head's system is not deployed again ({deploys})")
    r, calls, records, deploys = go(world(), now="20:45")
    check(r.returncode == 0 and [d[0] for d in deploys] == ["acer-swift", "black-pi"]
          and not any(c[0] == "ssh" and c[1] in ("msi-ms7758", "asus-b460m") for c in calls),
          f"past 20:30 no deploy starts on msi or asus, not even an ssh to them ({deploys})")
    r, calls, records, deploys = go(world(), now="20:29")
    check([d[0] for d in deploys] == ORDER, f"before 20:30 they are still deployed ({deploys})")

    r, calls, records, deploys = go(world(), now="20:20", cfg={**config, "deployTimeout": 7200})
    check([d[0] for d in deploys] == ORDER and any(f"msi-ms7758: just deploy msi-ms7758 (bounded to {m} min" in r.stderr for m in (34, 35))
          and "black-pi: just deploy black-pi (bounded to 120 min" in r.stderr,
          f"msi's deploy at 20:20 is bounded to 5 min before its 21:00 power-off, black-pi's to deployTimeout ({r.stderr[-400:]})")
    r, calls, records, deploys = go(world(), now="20:56", cfg={**config, "cutoff": "20:59"})
    check(r.returncode == 0 and [d[0] for d in deploys] == ["acer-swift", "black-pi"] and "too soon for a deploy" in r.stderr,
          f"before the cutoff but within 5 min of the power-off, msi and asus are skipped ({deploys})")
    r, calls, records, deploys = go(world(deploy={"acer-swift": {"rc": 0, "text": "slow", "sleep": 5}}),
                                    cfg={**config, "deployTimeout": 2})
    check(r.returncode == 1 and [d[0] for d in deploys] == ["acer-swift"] and "exited 124" in r.stderr and not records,
          f"a deploy over its bound stops the run as exit 124 ({deploys}; {r.stderr.strip()[-200:]})")
    for f in ("gc", "gc.pid"):
        (t / f).unlink(missing_ok=True)
    r, calls, records, deploys = go(world(deploy={"acer-swift": {"rc": 0, "text": "slow", "sleep": 30,
                                                               "grandchild": "stops"}}),
                                    cfg={**config, "deployTimeout": 2, "stopWait": 20})
    check(r.returncode == 1 and (t / "gc").exists() and "was killed" not in r.stderr,
          f"on a timeout the run waits for the whole process group, a grandchild finishing its stop (nixwork_run "
          f"stopping its unit) included, before it ends ({(t / 'gc').exists()}; {r.stderr.strip()[-200:]})")
    (t / "gc.pid").unlink(missing_ok=True)
    r, calls, records, deploys = go(world(deploy={"acer-swift": {"rc": 0, "text": "slow", "sleep": 30,
                                                               "grandchild": "stubborn"}}),
                                    cfg={**config, "deployTimeout": 2, "stopWait": 2})
    pid = int((t / "gc.pid").read_text())
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    check(r.returncode == 1 and not alive and "was killed" in r.stderr and "nixwork-*" in r.stderr,
          f"a group member that ignores SIGTERM is killed after stopWait and the run names the unit to look for "
          f"(alive {alive}; {r.stderr.strip()[-200:]})")
    r, calls, records, deploys = go(world(), cfg={**config, "order": ["acer-swift", "lenovo"]})
    check(r.returncode == 1 and not calls and "never deployed" in r.stderr,
          f"lenovo in the order is refused before anything runs ({r.stderr.strip()[-200:]})")
    r, *_ = go(world(), cfg="not json")
    check(r.returncode == 2, f"a config that does not parse exits 2 ({r.returncode})")

    (state / "nixos-config" / "stray").write_text("x")
    git("-C", str(state / "nixos-config"), "add", "stray", cwd=t)
    r, calls, records, deploys = go(world())
    check(r.returncode == 1 and not deploys and "dirty" in r.stderr, "a dirty deploy checkout deploys nothing")

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
lenovo = P["lenovo"]
cfg = json.loads((lenovo.get("service") or {}).get("config") or "{}")
check(lenovo["enable"] is True and lenovo["service"] and lenovo["service"]["Type"] == "oneshot"
      and lenovo["service"]["unitConfig"].get("ConditionUser") == "lukas"
      and lenovo["service"]["ExecStart"].endswith("/bin/daily-deploy"),
      f"lenovo runs daily-deploy by default as a oneshot user unit of lukas ({lenovo['service']})")
check(lenovo["timer"] and lenovo["timer"]["timerConfig"].get("OnCalendar") == "*-*-* 08:50:00"
      and lenovo["timer"]["wantedBy"] == ["timers.target"],
      f"its timer fires once a day at 08:50 ({lenovo['timer']})")
check(cfg.get("order") == ORDER and "lenovo" in cfg.get("never", []) and cfg.get("cutoff") == "20:30"
      and set(cfg.get("windowed", {})) == {"msi-ms7758", "asus-b460m"} and cfg.get("timezone") == ZONE
      and cfg.get("gateState") == "/var/lib/scheduled-gate/state.json" and cfg.get("prebuild") == ["black-pi"]
      and cfg.get("prebuilder") == "msi-ms7758" and cfg.get("prebuildTimeout") == 10800,
      f"its settings: the order, lenovo never, the 20:30 cutoff for the windowed hosts, the gate's state, black-pi "
      f"prebuilt ({cfg})")
check(P["off"]["enable"] is False and P["off"]["service"] is None and P["off"]["timer"] is None,
      "homelab.dailyDeploy.enable = false removes the unit and the timer")
check(all(P[h]["service"] is None and P[h]["timer"] is None for h in ("acer-swift", "msi-ms7758")),
      "no other host has the unit")
check(P["failingLenovo"] == [], f"lenovo fails no assertion with it ({P['failingLenovo']})")
finish()
