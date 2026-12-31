"""pkgs/deploy-due on fake git, ssh and systemctl, without Nix or systemd, and the real platform-record:
a host is due unless main's head is its recorded sha or the gate failed on exactly that head; an unreadable gate state
does not block; a failed git ls-remote is not due and says why; the canary blocks while its unit is failed;
--first-failure pages only when the pager has not run since the last good deploy (one page per failure streak); --head
prints main's head; --run deploys it as ?rev= (a stub nix) and keeps it in STATE/HOST.rev, live while the target
runs the candidate's systemd and kernel (fake store paths), else with --boot, staged in STATE/HOST.boot and never
rebooting; --record says mode=boot while it is staged; --record writes that rev,
not main's later head, as the sha and one deploy record to the journal as platform-deploy, refuses without a rev, and
a record the journal refuses writes no sha and exits 1 (#1633); --healthy skips a target that is not running or has a
unit switch-to-configuration counts as failed (an auto-restart after a non-zero exit included) and records the skip;
no record carries the constant rolled_back, units_restarted or failed_units (#1927); --record-failure writes one
result=fail record with the rev's sha and prev, the last good deploy's, for a failed unit ($SERVICE_RESULT), none for success or exec-condition.
--live on a fake gh (merge subjects, PR bodies) and a fixture liveChecks: a Live-check exiting 0 is pass, 1 fail and no
pass, an unbuildable one unknown; a PR without a line starting Live-check: gets the batch's entry,
the worst of every check of the host run once (pass, fail, unknown for a name nix is never handed, none without
checks, unknown while staged, #2320), a name declared on another host only gets the batch's entry, or none on a
host with no checks (#2404), a name declared on no host, a Live-check: line that does not parse (a hostile
name, a capital, a placeholder, a near miss: indented, lowercase, bold) or an unread body is unknown, none reaches nix; other PRs' entries are kept; a
staged boot runs nothing and is unknown; a failed gh or evaluation leaves an unknown run entry, no earlier sha records
nothing, all exit 0; --record says live=fail, unknown, pass or none (#1972).
--run first counts the heavy builds on a fake derivation graph (nix derivation show's v4 JSON), from one evaluation, a fake target store (path-info over ssh-ng) and
narinfos from a local HTTP cache: preferLocalBuild ones (env or structured attrs) and those whose requested outputs the
target or a cache has, signed by a trusted key, are not counted, nor is anything below a cached derivation; an output
of a shared dependency first requested by a later parent is checked too; --build-on local asks this host's store and
its own substituters and keys, never the target's; a failing cache makes the count unknown; every cache answers
Python-urllib's default User-Agent with nix-community.cachix.org's real 403 (Cloudflare error code 1010, 18 Dec);
--refuse-heavy refuses above 0 or unknown; --record carries heavy_builds. --needs passes when the store (this host's
with --build-on local, else the target's over ssh-ng) already holds deploy.nodes.HOST.profiles.system.path at the due
rev, and otherwise, or when that path does not evaluate, asks the builder window and its nodes (#2354); with the window
closed and --build-on local, the walk from that evaluation passes at most 12 builds and none heavy (#2600), and only
that pass makes the next --run give deploy-rs `-- --option extra-platforms` with the profile's system.
--idle runs its real read through sh on a fake /proc root (comms read in an acer guest) with machinectl stubbed: busy
for a guest in machinectl list, a process named claude, pi, .claude-wrapped or .pi-wrapped, a holder of the lock in
/proc/locks, or the host's deploy unit running; a failing part, a failed ssh or a missing lock is busy. --pending compares the booted and next-boot kernel and
systemd links: pending while one differs; when both agree the .boot goes; half a reading keeps it; neither reboots.
A staged boot (#2151): the .boot keeps the pre-boot sha, a second staged deploy keeps the first's; after the boot
(--pending, or a live deploy after a wake) it moves to STATE/HOST.booted, the next due check is due on the same head,
--run deploys nothing, --live compares from the pre-boot sha and runs the checks once, --record fires no second
merged deployed, and the host is not due again.
Run: python3 scripts/test-deploy-due.py DEPLOY_DUE PLATFORM_RECORD_PY"""

import http.server
import json
import os
import re
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from gate_probe import check, finish

HEAD, OTHER = "a" * 40, "b" * 40


def compare(*subjects: str, side: tuple[str, ...] = (), tip: str = HEAD) -> str:
    shas = [*(f"{i + 1:040x}" for i in range(len(subjects) - 1)), tip]
    main = [[sha, parent, subject] for sha, parent, subject in zip(shas, [OTHER, *shas], subjects)]
    branch = [[f"c{i:039x}", shas[0], subject] for i, subject in enumerate(side)]
    return "\n".join(json.dumps(c) for c in [*branch, *main])
CONST = re.compile(r"\b(rolled_back|units_restarted|failed_units)=")
SYSTEMD, KERNEL = "/nix/store/" + "1" * 32 + "-systemd-262.2", "/nix/store/" + "2" * 32 + "-linux-7.3.9/bzImage"
OLD_SYSTEMD, OLD_KERNEL = "/nix/store/" + "3" * 32 + "-systemd-261.4", "/nix/store/" + "4" * 32 + "-linux-7.2.10/bzImage"
FAKE = r'''import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
if name == "git":
    if os.environ.get("FAKE_LS_REMOTE_FAIL"):
        print("fatal: unable to access 'https://example.invalid/r.git/'", file=sys.stderr)
        sys.exit(128)
    print(os.environ["FAKE_HEAD"] + "\trefs/heads/main")
elif name == "ssh":
    if args[-1] == "true":
        with open(os.environ["FAKE_NIX"] + ".reach", "a") as f:
            f.write(args[-2] + "\n")
        sys.exit(int(os.environ.get("FAKE_SSH_RC", "0")))
    if args[-1].startswith("machinectl list"):
        with open(os.environ["FAKE_NIX"] + ".idle", "w") as f:
            f.write("\n".join(args))
        if os.environ.get("FAKE_IDLE_RC"):
            sys.exit(int(os.environ["FAKE_IDLE_RC"]))
        import subprocess
        cmd = args[-1].replace("/run/work-locks/heavy-work.lock", os.environ["FAKE_LOCKFILE"])
        cmd = cmd.replace("/proc/", os.environ["FAKE_PROC"] + "/")
        sys.exit(subprocess.run(["sh", "-c", cmd]).returncode)
    if args[-1] == "systemctl is-system-running":
        if os.environ.get("FAKE_SSH_RC"):
            sys.exit(int(os.environ["FAKE_SSH_RC"]))
        system = os.environ.get("FAKE_SYSTEM", "running")
        print(system)
        sys.exit(0 if system == "running" else 1)
    if args[-1].startswith("systemctl list-units "):
        if os.environ.get("FAKE_SSH_RC"):
            sys.exit(int(os.environ["FAKE_SSH_RC"]))
        print("\n".join(os.environ.get("FAKE_UNITS", "").split(";")))
        sys.exit(0)
    if args[-1].startswith("systemctl show -p Id -p ExecMainStatus "):
        print("\n\n".join(f"ExecMainStatus={c}\nId={u}" for u, c in
                          (x.split(":") for x in os.environ.get("FAKE_STATUS", "").split(";") if x)))
        sys.exit(0)
    if args[-1].startswith("readlink "):
        with open(os.environ["FAKE_NIX"] + ".readlink", "w") as f:
            f.write(args[-1])
        if "FAKE_LINKS" not in os.environ:
            sys.exit(255)
        print("\n".join(os.environ["FAKE_LINKS"].split()))
        sys.exit(0)
    if "reboot" in args[-1] or "kexec" in args[-1] or "poweroff" in args[-1]:
        open(os.environ["FAKE_REBOOTED"], "w").close()
        sys.exit(255)
    state = os.environ.get("FAKE_STATE")
    if state is None:
        sys.exit(255)
    print(state)
elif name == "machinectl":
    sys.stdout.write(os.environ.get("FAKE_MACHINES", ""))
    sys.exit(int(os.environ.get("FAKE_MACHINECTL_RC", "0")))
elif name == "systemctl":
    if args[:2] == ["is-active", "--quiet"]:
        sys.exit(0 if args[2] in os.environ.get("FAKE_ACTIVE_UNITS", "").split() else 3)
    if args[:3] == ["show", "-P", "ActiveState"]:
        print(os.environ.get("FAKE_ACTIVE", "inactive"))
        sys.exit(0)
    if args[:2] == ["is-failed", "--quiet"]:
        sys.exit(0 if args[2] in os.environ.get("FAKE_FAILED", "").split() else 1)
    if args[:2] == ["show", "-P"]:
        print(os.environ.get("FAKE_START_USEC", "0"))
elif name == "nix" and args[0] == "run":
    with open(os.environ["FAKE_NIX"], "w") as f:
        f.write("\n".join(args))
    sys.exit(int(os.environ.get("FAKE_NIX_RC", "0")))
elif name == "gh":
    with open(os.environ["FAKE_NIX"] + ".gh", "a") as f:
        f.write(json.dumps(args) + "\n")
    fail = os.environ.get("FAKE_GH_FAIL")
    if fail and any(fail in a for a in args):
        print("HTTP 502: Bad Gateway", file=sys.stderr)
        sys.exit(1)
    if "--paginate" in args:
        print(os.environ.get("FAKE_GH_SUBJECTS", ""))
    else:
        print(json.loads(os.environ.get("FAKE_GH_BODIES", "{}")).get(args[1].rsplit("/", 1)[1], ""))
elif name == "nix" and any("#liveChecks" in a for a in args):
    with open(os.environ["FAKE_NIX"] + ".live", "a") as f:
        f.write(json.dumps(args) + "\n")
    live = json.loads(os.environ.get("FAKE_LIVE", "null"))
    if live is None:
        print("error: flake does not provide attribute 'liveChecks'", file=sys.stderr)
        sys.exit(1)
    if args[0] == "eval" and "FAKE_LIVE_RAW" in os.environ:
        print(os.environ["FAKE_LIVE_RAW"])
    elif args[0] == "eval":
        print(json.dumps([{n: prog for n, (prog, _) in live.items()},
                          [*live, *json.loads(os.environ.get("FAKE_LIVE_ELSEWHERE", "[]"))]]))
    elif live[args[-1].rsplit(".", 1)[1]][1] is None:
        print("error: builder for '/nix/store/x-broken.drv' failed with exit code 1", file=sys.stderr)
        sys.exit(1)
    else:
        print(live[args[-1].rsplit(".", 1)[1]][1])
elif name == "nix" and args[0] == "eval" and "systemd.package" in args[-1]:
    if "FAKE_EVAL" not in os.environ:
        sys.exit(1)
    print(os.environ["FAKE_EVAL"])
elif name == "nix":
    with open(os.environ["FAKE_NIX"] + ".calls", "a") as f:
        f.write(json.dumps([args, os.environ.get("NIX_SSHOPTS")]) + "\n")
    graph = json.load(open(os.environ["FAKE_GRAPH"]))
    if args[0] == "eval" and os.environ.get("FAKE_VIEW_FAIL"):
        print("error: attribute 'toplevel' missing", file=sys.stderr)
        sys.exit(1)
    if args[0] == "eval" and args[2].endswith("profiles.system.path"):
        print(json.dumps({"out": "/nix/store/" + graph.get("profile", "0p-profile"), "drv": "/nix/store/" + graph["top"],
                          "system": "aarch64-linux"}))
    elif args[0] == "eval":
        print(json.dumps({"drv": "/nix/store/" + graph["top"], "caches": graph["caches"], "keys": graph["keys"]}))
    elif args[:2] == ["config", "show"]:
        print(" ".join(graph["local_" + args[2].replace("-", "_")]))
    elif args[:2] == ["derivation", "show"]:
        names = [a.removeprefix("/nix/store/") for a in args[2:]]
        print(json.dumps({"version": 4, "derivations": {n: graph["drvs"][n] for n in names}}))
    elif args[0] == "path-info":
        paths = [a for a in args if a.startswith("/nix/store/")]
        have = graph["target"] if any(a.startswith("ssh-ng://") for a in args) else graph["local_store"]
        print(json.dumps({p: {"narSize": 1} if p.removeprefix("/nix/store/") in have else None for p in paths}))
elif name == "systemd-cat":
    if os.environ.get("FAKE_JOURNAL_FAIL"):
        sys.exit(1)
    line = " ".join(args) + "|" + sys.stdin.read()
    if "--identifier=platform-transition" in args:
        for path in (os.environ["FAKE_MOVES"], os.environ["FAKE_MOVES"] + ".all"):
            with open(path, "a") as f:
                f.write(line)
    else:
        with open(os.environ["FAKE_JOURNAL"], "a") as f:
            f.write(line)
'''


def drv(outs, inputs=(), env=None, **extra):
    return {"outputs": {o: {"path": p} for o, p in outs.items()}, "env": env or {},
            "inputs": {"drvs": {i: {"outputs": wanted} for i, wanted in inputs}, "srcs": []}, **extra}


GRAPH = {
    "top": "t-top.drv",
    "target": ["0b-b", "0x-gone"],
    "drvs": {
        "t-top.drv": drv({"out": "0t-top"}, [("a-a.drv", ["out"]), ("b-b.drv", ["out"]), ("c-c.drv", ["out"])],
                         {"preferLocalBuild": "1"}),
        "a-a.drv": drv({"out": "0a-a"}, [("d-d.drv", ["out"]), ("f-f.drv", ["out"])]),
        "b-b.drv": drv({"out": "0b-b", "dev": "0b-dev"}, [("e-e.drv", ["out"])]),
        "c-c.drv": drv({"out": "0c-c"}, [("e-e.drv", ["out"])]),
        "d-d.drv": drv({"out": "0d-d"}),
        "e-e.drv": drv({"out": "0e-e"}),
        "f-f.drv": drv({"out": "0f-f"}, [("g-g.drv", ["out"])], {"__json": json.dumps({"preferLocalBuild": True})}),
        "g-g.drv": drv({"out": "0g-g"}),
    },
}
CACHED = {"c1": {"0c": "c1-1"}, "c2": {"0d": "c2-1"}, "evil": {"0a": "evil-1", "0g": "evil-1"}}


CLOUDFLARE_1010 = (403, {"Content-Type": "text/plain; charset=UTF-8", "Server": "cloudflare"}, b"error code: 1010\n")


class Cache(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("User-Agent", "").startswith("Python-urllib/"):
            code, headers, body = CLOUDFLARE_1010
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
            return
        cache, name = self.path.strip("/").split("/")
        key = CACHED.get(cache, {}).get(name.removesuffix(".narinfo"))
        self.send_response(500 if cache == "broken" else 200 if key else 404)
        self.end_headers()
        if key:
            self.wfile.write(f"StorePath: /nix/store/x\nSig: {key}:c2lnbmF0dXJl\n".encode())

    def log_message(self, *args):
        pass


def main():
    due_exe, record_py = sys.argv[1:3]
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        bins = t / "bin"
        bins.mkdir()
        for n in ("git", "ssh", "systemctl", "systemd-cat", "nix", "machinectl", "gh"):
            (bins / n).write_text(f"#!{sys.executable}\n{FAKE}")
            (bins / n).chmod(0o755)
        (bins / "platform-record").write_text(f'#!/bin/sh\n[ -z "$FAKE_RECORD_FAIL" ] || exit 3\nexec {sys.executable} {record_py} "$@"\n')
        (bins / "platform-record").chmod(0o755)
        state, journal = t / "deploy", t / "journal"
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cache)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"

        def graph(name, **over):
            (t / name).write_text(json.dumps({**GRAPH, "caches": [f"{url}/evil", f"{url}/c1", f"{url}/c2"],
                                              "keys": ["c1-1:a2V5", "c2-1:a2V5"], "local_store": ["0a-a", "0b-b"],
                                              "local_substituters": [f"{url}/c1"], "local_trusted_public_keys":
                                              ["c1-1:a2V5"], **over}))
            return str(t / name)
        base = {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_HEAD": HEAD, "FAKE_JOURNAL": str(journal),
                "FAKE_MOVES": str(t / "moves"), "DEPLOY_DUE_CGROUP": str(t / "cgroup"),
                "FAKE_NIX": str(t / "nix-argv"), "FAKE_GRAPH": graph("graph.json"), "FAKE_REBOOTED": str(t / "rebooted"),
                "FAKE_EVAL": json.dumps([SYSTEMD, KERNEL]), "FAKE_LINKS": f"{SYSTEMD} {KERNEL}"}
        common = ["--repo", "https://example.invalid/r.git", "--state", str(state)]

        def run(*argv, **env):
            r = subprocess.run([due_exe, *argv], env={**base, **env}, capture_output=True, text=True, check=False)
            return r.returncode, r.stderr

        def moves():
            f = t / "moves"
            lines = f.read_text().splitlines() if f.exists() else []
            f.unlink(missing_ok=True)
            return [dict(kv.split("=", 1) for kv in line.split("|", 1)[1].split()) for line in lines
                    if line.startswith("--identifier=platform-transition --level-prefix=false|")]

        def moved(got, err, frm, event, to, item):
            want = {"machine": "delivery", "from": frm, "to": to, "event": event, "item": item, "by": "timer",
                    "result": "transition"}
            line = "factory-transition " + " ".join(f"{k}={v}" for k, v in want.items())
            return len(got) == 1 and got[0] == want and err.count("factory-transition ") == 1 and line in err

        red = json.dumps({"head": HEAD, "result": "fail"})
        rc, err = run(*common, "acer-swift", FAKE_STATE=red)
        check(rc == 1 and "gate failed on main's head" in err, f"the gate red on exactly main's head: not due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"}))
        check(rc == 0, f"the gate red on another head: due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 0, f"the gate green on main's head: due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift")
        check(rc == 0 and "could not read the gate's state" in err and "not blocking" in err,
              f"an unreadable gate state does not block, and says so ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE="not json")
        check(rc == 0 and "could not read the gate's state" in err, f"an unparsable gate state does not block ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_LS_REMOTE_FAIL="1", FAKE_STATE=red)
        check(rc == 1 and "git ls-remote" in err and "unable to access" in err and "Traceback" not in err,
              f"a failed git ls-remote: not due, and the reason on stderr, the journal ({rc}, {err!r})")

        out = subprocess.run([due_exe, *common, "--head", "acer-swift"], env=base, capture_output=True, text=True)
        check(out.returncode == 0 and out.stdout.strip() == HEAD, f"--head prints main's head from git ls-remote ({out!r})")
        flake = "git+ssh://git@example.invalid/o/r"
        rc, err = run("--state", str(state), "--run", "black-pi", "--flake", flake, "--target", "black-pi", "--",
                      str(bins / "nix"))
        check(rc == 1 and "no rev in" in err and not (t / "nix-argv").exists(),
              f"--run without a rev from the due check refuses and runs nothing ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 0 and (state / "acer-swift.rev").read_text().strip() == HEAD,
              f"a passing due check hands the head it checked to --run in STATE/HOST.rev ({rc}, {err!r})")
        rc, err = run("--state", str(state), "--run", "acer-swift", "--flake", flake, "--target", "acer-swift.lan", "--",
                      str(bins / "nix"), FAKE_HEAD=OTHER)
        argv = (t / "nix-argv").read_text().splitlines() if (t / "nix-argv").exists() else []
        calls = [json.loads(line) for line in (t / "nix-argv.calls").read_text().splitlines()]
        shown = [a for c, _ in calls if c[:2] == ["derivation", "show"] for a in c[2:]]
        check(rc == 0 and (state / "acer-swift.heavy").read_text().strip() == "2" and "2 heavy builds" in err,
              f"--run counts 2 heavy builds: a and g; not the preferLocalBuild top and f, nor b whose needed out the "
              f"target has, nor c and d that a cache has ({rc}, {err!r})")
        evals = [c for c, _ in calls if c[0] == "eval"]
        check("/nix/store/e-e.drv" not in shown and len(evals) == 1
              and evals[0][:3] == ["eval", "--json", f"{flake}?rev={HEAD}#nixosConfigurations.acer-swift.config"]
              and not any(c[:2] == ["config", "show"] for c, _ in calls),
              f"one evaluation of the deployed rev gives the toplevel, substituters and keys; the walk goes no deeper "
              f"than a cached or present derivation, and a narinfo signed by an untrusted key is no hit ({evals}, {shown})")
        stores = [c for c, ssh in calls if c[0] == "path-info"]
        check(stores and all("ssh-ng://deploy@acer-swift.lan" in c for c in stores)
              and all("StrictHostKeyChecking=yes" in (ssh or "") for c, ssh in calls if c[0] == "path-info"),
              f"the target's store is queried with path-info over ssh-ng as deploy, host key pinned ({stores})")
        check(rc == 0 and argv == ["run", "--inputs-from", f"{flake}?rev={HEAD}", "deploy-rs", "--",
                                   f"{flake}?rev={HEAD}#acer-swift", "--skip-checks"] and "ref=main" not in " ".join(argv),
              f"--run deploys the head the due check checked as an immutable ?rev=, never ?ref=main, though main moved "
              f"since ({rc}, {argv}, {err!r})")
        check(not (t / "rebooted").exists(), "--run: the target already runs the candidate's systemd and kernel: a live "
              "switch, no reboot")
        drvf = state / "acer-swift.drv"
        check(drvf.exists() and drvf.read_text().strip() == f"{HEAD} /nix/store/t-top.drv",
              f"--run keeps the deployed rev's toplevel drvPath from its one evaluation in STATE/HOST.drv "
              f"({drvf.read_text() if drvf.exists() else None!r})")

        def deploy(links, **env):
            (t / "nix-argv").unlink(missing_ok=True)
            rc, err = run("--state", str(state), "--run", "acer-swift", "--flake", flake, "--target", "acer-swift", "--",
                          str(bins / "nix"), FAKE_LINKS=" ".join(links), **env)
            argv = (t / "nix-argv").read_text().splitlines() if (t / "nix-argv").exists() else []
            marker = (state / "acer-swift.boot").read_text() if (state / "acer-swift.boot").exists() else None
            return rc, err, argv, marker

        rc, err, argv, marker = deploy([OLD_SYSTEMD, OLD_KERNEL], FAKE_NIX_RC="1")
        check(rc == 1 and argv[-1] == "--boot" and marker is None,
              f"--run: a failed --boot deploy stages nothing, so nothing pages ({rc}, {argv}, {marker!r}, {err!r})")
        rc, err, argv, marker = deploy([OLD_SYSTEMD, KERNEL])
        check(rc == 0 and argv[-2:] == ["--skip-checks", "--boot"] and marker is not None
              and f"{OLD_SYSTEMD} {KERNEL} -> {SYSTEMD} {KERNEL}" in marker and "reboot pending" in err,
              f"--run: another systemd than the target's current one: deploy-rs --boot and STATE/HOST.boot, which pages "
              f"reboot pending ({rc}, {argv}, {marker!r}, {err!r})")
        rc, err, argv, marker = deploy([SYSTEMD, OLD_KERNEL])
        check(rc == 0 and argv[-1] == "--boot" and marker is not None and OLD_KERNEL in marker,
              f"--run: another kernel than the booted one: --boot, staged ({rc}, {argv}, {marker!r})")
        rc, err, argv, marker = deploy([SYSTEMD, KERNEL])
        check(rc == 0 and argv[-1] == "--skip-checks" and marker is None,
              f"--run: once rebooted into the candidate's systemd and kernel: live again, the marker gone ({rc}, {argv})")
        check(not (t / "rebooted").exists(), "--run never reboots, powers off or kexecs the target in any of these")
        rc, err, argv, marker = deploy([])
        check(rc == 1 and "could not read the systemd and kernel links" in err and argv == [],
              f"--run: the target's links unreadable: refuses, deploys nothing ({rc}, {argv}, {err!r})")
        env_no_eval = {k: v for k, v in base.items() if k != "FAKE_EVAL"}
        r = subprocess.run([due_exe, "--state", str(state), "--run", "acer-swift", "--flake", flake, "--target",
                            "acer-swift", "--", str(bins / "nix")],
                           env=env_no_eval, capture_output=True, text=True, check=False)
        check(r.returncode == 1 and "could not read the systemd and kernel links" in r.stderr,
              f"--run: the candidate does not evaluate: refuses ({r.returncode}, {r.stderr!r})")
        rc, err = run(*common, "--run", "acer-swift", "--flake", flake)
        check(rc == 2 and "--run needs --flake BASE, --target TARGET and the command after --" in err,
              f"--run without its target or command is a usage error ({rc})")

        def refuse(name, **env):
            (state / "lenovo.rev").write_text(HEAD + "\n")
            (t / "nix-argv").unlink(missing_ok=True)
            rc, err = run("--state", str(state), "--run", "lenovo", "--flake", flake, "--target", "lenovo", *name,
                          "--", str(bins / "nix"), **env)
            return rc, err, (t / "nix-argv").exists(), (state / "lenovo.heavy").read_text().strip()
        (t / "nix-argv.calls").unlink()
        rc, err, ran, heavy = refuse(["--build-on", "local"])
        calls = [json.loads(line) for line in (t / "nix-argv.calls").read_text().splitlines()]
        infos = [c for c, _ in calls if c[0] == "path-info"]
        check(rc == 0 and ran and heavy == "0" and infos and not any("--store" in c for c in infos)
              and ["config", "show", "substituters"] in [c for c, _ in calls],
              f"--build-on local (no remoteBuild, black-pi): this host's store has a and b, its own cache c: 0, and "
              f"the target's store is never asked ({heavy}, {infos})")
        shared = graph("shared.json", top="t-top.drv", target=["0s-s"], drvs={
            "t-top.drv": drv({"out": "0t-top"}, [("x-x.drv", ["out"]), ("s-s.drv", ["out"])], {"preferLocalBuild": "1"}),
            "x-x.drv": drv({"out": "0x-x"}, [("s-s.drv", ["lib"])]),
            "s-s.drv": drv({"out": "0s-s", "lib": "0s-lib"}),
        })
        rc, err, ran, heavy = refuse([], FAKE_GRAPH=shared)
        check(rc == 0 and heavy == "2", f"a shared dependency whose out the target has, but whose lib a later parent "
                                        f"requests and nobody has, builds: x and s ({heavy}, {err!r})")
        rc, err, ran, heavy = refuse(["--refuse-heavy"])
        check(rc == 1 and not ran and heavy == "2" and "--refuse-heavy: 2 heavy builds" in err,
              f"--refuse-heavy above 0: exit 1, no deploy ({rc}, {err!r})")
        rc, err, ran, heavy = refuse(["--refuse-heavy"], FAKE_GRAPH=graph("cached.json", target=["0a-a", "0b-b", "0c-c"]))
        check(rc == 0 and ran and heavy == "0", f"--refuse-heavy at 0: deploys ({rc}, {err!r})")
        broken = graph("broken.json", caches=[f"{url}/broken"])
        rc, err, ran, heavy = refuse([], FAKE_GRAPH=broken)
        check(rc == 0 and ran and heavy == "unknown" and "could not count the heavy builds" in err,
              f"a cache answering 500: the count is unknown, and without the flag the deploy goes on ({rc}, {err!r})")
        rc, err, ran, heavy = refuse(["--refuse-heavy"], FAKE_GRAPH=broken)
        check(rc == 1 and not ran and heavy == "unknown", f"--refuse-heavy refuses an unknown count too ({rc}, {err!r})")
        had = (state / "lenovo.drv").exists()
        rc, err, ran, heavy = refuse([], FAKE_VIEW_FAIL="1")
        check(had and rc == 0 and ran and heavy == "unknown" and not (state / "lenovo.drv").exists(),
              f"a view that does not evaluate: the count is unknown and no STATE/HOST.drv is left ({had}, {rc}, {err!r})")

        def needed(*extra, **env):
            (state / "lenovo.rev").write_text(HEAD + "\n")
            for f in ("nix-argv.reach", "nix-argv.calls"):
                (t / f).unlink(missing_ok=True)
            rc, err = run("--state", str(state), "--needs", "lenovo", "--flake", flake, "--target", "lenovo", *extra,
                          "--unit", "nix-builder-window.service", "--node", "msi-ms7758", "--", str(bins / "nix"), **env)
            reach = (t / "nix-argv.reach").read_text().split() if (t / "nix-argv.reach").exists() else []
            f = t / "nix-argv.calls"
            calls = [c for c, _ in map(json.loads, f.read_text().splitlines())] if f.exists() else []
            return rc, err, reach, calls

        emu = ["--", "--option", "extra-platforms", "aarch64-linux"]

        def then_run():
            (t / "nix-argv").unlink(missing_ok=True)
            run("--state", str(state), "--run", "lenovo", "--flake", flake, "--target", "lenovo", "--build-on", "local",
                "--", str(bins / "nix"), FAKE_GRAPH=light)
            argv = (t / "nix-argv").read_text().splitlines() if (t / "nix-argv").exists() else []
            return argv, (state / "lenovo.emulate").exists()

        built = graph("needs-built.json", local_store=["0a-a", "0b-b", "0p-profile"])
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=built)
        check(rc == 0 and reach == [] and "is built: no builder needed" in err
              and [c[0] for c in calls] == ["eval", "path-info"]
              and calls[0][:3] == ["eval", "--json", f"{flake}?rev={HEAD}#deploy.nodes.lenovo.profiles.system.path"]
              and not any(a.startswith("ssh-ng://") for a in calls[1]),
              f"--needs with the deploy profile at the due rev in this store: exit 0, neither the window nor msi asked, "
              f"so black-pi deploys a built closure while msi is off (#2320) ({rc}, {reach}, {calls}, {err!r})")
        light = graph("needs-light.json", target=["0a-a", "0b-b", "0c-c"])
        argv, left = then_run()
        check(argv[-2:] == [f"{flake}?rev={HEAD}#lenovo", "--skip-checks"] and "extra-platforms" not in argv and not left,
              f"--run after --needs found it built: deploy-rs gets no extra-platforms ({argv})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=light)
        check(rc == 0 and reach == [] and "would build 1 derivations, 0 heavy, at most 12" in err
              and "building here" in err and [c[0] for c in calls].count("eval") == 1,
              f"--needs, window closed, every heavy build cached: the walk from the one evaluation counts 1 light "
              f"build, at most 12, so it builds here and msi is never contacted ({rc}, {reach}, {calls}, {err!r})")
        marker = (state / "lenovo.emulate").read_text().strip()
        argv, left = then_run()
        check(marker == f"{HEAD} aarch64-linux" and argv[-6:] == [f"{flake}?rev={HEAD}#lenovo", "--skip-checks", *emu] and not left,
              f"--run after the bounded pass, and only it, gives deploy-rs extra-platforms with the profile's system, "
              f"once ({marker!r}, {argv})")
        argv, left = then_run()
        check(argv and "extra-platforms" not in argv, f"a second --run without --needs gets no extra-platforms ({argv})")
        heavy_graph = graph("needs-heavy.json", local_store=[])
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=heavy_graph)
        check(rc == 1 and reach == [] and "would build 7 derivations, 5 heavy" in err and "skipped" in err,
              f"--needs, window closed, a heavy build: skipped and msi never contacted ({rc}, {reach}, {err!r})")
        check(not (state / "lenovo.emulate").exists(), "--needs that skips a heavy build leaves no STATE/HOST.emulate")

        def chain(name, k, **over):
            drvs = {f"l{i:02}-l.drv": drv({"out": f"0l{i:02}-l"}, [(f"l{i + 1:02}-l.drv", ["out"])] if i + 1 < k else [],
                                          {"preferLocalBuild": "1"}) for i in range(k)}
            return graph(name, top="l00-l.drv", drvs=drvs, local_store=[], **over)
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=chain("needs-12.json", 12))
        check(rc == 0 and reach == [] and "would build 12 derivations, 0 heavy, at most 12" in err,
              f"--needs, window closed, 12 light builds: builds here ({rc}, {reach}, {err!r})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=chain("needs-13.json", 13))
        check(rc == 1 and reach == [] and "would build 13 derivations, 0 heavy" in err and "skipped" in err,
              f"--needs, window closed, 13 light builds, above 12: skipped ({rc}, {reach}, {err!r})")
        check(not (state / "lenovo.emulate").exists(), "--needs that skips 13 builds leaves no STATE/HOST.emulate")
        rc, err, reach, calls = needed("--build-on", "local",
                                       FAKE_GRAPH=chain("needs-broken.json", 2, local_substituters=[f"{url}/broken"]))
        check(rc == 1 and reach == [] and "could not count the builds of lenovo" in err
              and "would build unknown derivations, unknown heavy" in err and "skipped" in err,
              f"--needs, window closed, a walk that fails: skipped ({rc}, {reach}, {err!r})")
        rc, err, reach, calls = needed(FAKE_GRAPH=light)
        check(rc == 1 and reach == [] and "would build unknown derivations" in err and "skipped" in err
              and not any(c[:2] == ["derivation", "show"] for c in calls),
              f"--needs, window closed, built on the target: no walk, skipped, so the target builds nothing "
              f"({rc}, {calls}, {err!r})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=heavy_graph,
                                       FAKE_ACTIVE_UNITS="nix-builder-window.service")
        check(rc == 0 and reach == ["deploy@msi-ms7758"] and not any(c[:2] == ["derivation", "show"] for c in calls),
              f"--needs, window open: no walk, msi asked as before ({rc}, {reach}, {calls}, {err!r})")
        argv, left = then_run()
        check(argv[-2:] == [f"{flake}?rev={HEAD}#lenovo", "--skip-checks"] and "extra-platforms" not in argv and not left,
              f"--run after --needs with the window open: deploy-rs gets no extra-platforms, msi builds ({argv})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=light,
                                       FAKE_ACTIVE_UNITS="nix-builder-window.service")
        check(rc == 0 and reach == ["deploy@msi-ms7758"],
              f"--needs, not built, window open: msi asked once and answering, exit 0 ({rc}, {reach}, {err!r})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=light,
                                       FAKE_ACTIVE_UNITS="nix-builder-window.service", FAKE_SSH_RC="255")
        check(rc == 1 and reach == ["deploy@msi-ms7758"] and "msi-ms7758 down or asleep" in err,
              f"--needs, not built, msi not answering: skipped ({rc}, {reach}, {err!r})")
        rc, err, reach, calls = needed("--build-on", "local", FAKE_GRAPH=built, FAKE_VIEW_FAIL="1")
        check(rc == 1 and reach == [] and "could not tell whether lenovo" in err,
              f"--needs whose profile does not evaluate is not built: the window closed skips it ({rc}, {err!r})")
        on_target = graph("needs-target.json", target=["0p-profile"])
        rc, err, reach, calls = needed(FAKE_GRAPH=on_target)
        check(rc == 0 and reach == [] and len(calls) == 2 and "ssh-ng://deploy@lenovo" in calls[1],
              f"--needs without --build-on local asks the target's store over ssh-ng ({rc}, {calls}, {err!r})")
        rc, err = run("--state", str(state), "--needs", "lenovo", "--flake", flake, "--", str(bins / "nix"))
        check(rc == 2 and "--needs needs --flake BASE, --target TARGET and nix after --" in err,
              f"--needs without its target is a usage error ({rc})")
        (state / "lenovo.rev").unlink()
        (state / "lenovo.heavy").unlink(missing_ok=True)
        rc, err = run(*common, "--record", "asus-b460m", FAKE_START_USEC="1")
        check(rc == 1 and "no rev in" in err and not (state / "asus-b460m.sha").exists(),
              f"--record without a rev from the due check refuses and writes no sha ({rc}, {err!r})")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_RECORD_FAIL="1")
        check(rc == 1 and "platform-record exited 3" in err and not (state / "acer-swift.sha").exists()
              and (state / "acer-swift.rev").exists(),
              f"--record: a failed record fails the call and writes no sha, keeping the rev, so the next run retries ({rc}, {err!r})")
        got = moves()
        check(got == [] and "factory-transition" not in err,
              f"--record whose deploy record fails fires no delivery move ({got}, {err!r})")
        (state / "acer-swift.boot").write_text("staged\n")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_HEAD=OTHER)
        recs = journal.read_text().splitlines() if journal.exists() else []
        staged_moves = moves()
        check(moved(staged_moves, err, "merged", "deployed", "staged", f"acer-swift@{HEAD}")
              and err.startswith("factory-transition "),
              f"--record of a staged deploy fires one merged deployed if mode_boot -> staged, and no live move "
              f"({staged_moves}, {err!r})")
        check(rc == 0 and (state / "acer-swift.sha").read_text().strip() == HEAD and len(recs) == 1
              and recs[0].startswith("--identifier=platform-deploy --level-prefix=false|node=acer-swift result=ok seconds=")
              and recs[0].endswith(f"sha={HEAD[:7]} prev=none heavy_builds=2 mode=boot live=none") and not CONST.search(recs[0])
              and not (state / "acer-swift.rev").exists()
              and not (state / "acer-swift.heavy").exists(),
              f"--record writes the deployed rev, not main's head after main moved, and one deploy record to the journal "
              f"as platform-deploy (#1633) ({rc}, {recs}, {err!r})")
        top = state / "acer-swift.top"
        check(top.exists() and top.read_text().strip() == f"{HEAD} /nix/store/t-top.drv none unknown"
              and not (state / "acer-swift.drv").exists(),
              f"--record keeps the recorded rev's toplevel drvPath in STATE/HOST.top, with no previous sha, and drops "
              f"STATE/HOST.drv "
              f"({top.read_text() if top.exists() else None!r})")
        rc, err = run(*common, "acer-swift", FAKE_HEAD=OTHER, FAKE_STATE=json.dumps({"head": HEAD, "result": "fail"}))
        check(rc == 0, f"main moved past the deployed rev: due again, not hidden by the record ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"}))
        check(rc == 1 and "already runs main's head" in err, f"main's head is the recorded sha: not due ({rc}, {err!r})")
        fstate = t / "follow"
        fstate.mkdir()
        passed = json.dumps({"head": HEAD, "result": "pass"})

        def follow(*extra, **env):
            (t / "nix-argv.gh").unlink(missing_ok=True)
            (fstate / "black-pi.rev").unlink(missing_ok=True)
            rc, err = run("--repo", "https://example.invalid/r.git", "--state", str(fstate), "--follow", "acer-swift",
                          *extra, "black-pi", FAKE_HEAD=OTHER, FAKE_STATE=passed, **env)
            rev = rev_of(fstate / "black-pi.rev")
            asked = (t / "nix-argv.gh").read_text().splitlines() if (t / "nix-argv.gh").exists() else []
            return rc, err, rev, asked

        def rev_of(f):
            return f.read_text().strip() if f.exists() else None
        rc, err, rev, asked = follow("--github", "o/r")
        check(rc == 1 and rev is None and "acer-swift has no good deploy to follow" in err,
              f"--follow without the lead's good deploy: not due, and main's head is not taken ({rc}, {err!r})")
        (fstate / "acer-swift.sha").write_text(HEAD + "\n")
        rc, err, rev, asked = follow("--github", "o/r")
        check(rc == 0 and rev == HEAD and asked == [],
              f"--follow: a host with no good deploy takes the lead's sha, not main's newer head, asking gh nothing "
              f"(#2320: acer first) ({rc}, {rev}, {asked}, {err!r})")
        (fstate / "black-pi.sha").write_text(HEAD + "\n")
        rc, err, rev, asked = follow("--github", "o/r")
        check(rc == 1 and rev is None and "already runs acer-swift's last good deploy" in err,
              f"--follow: the host already runs the lead's sha: not due ({rc}, {err!r})")
        third = "c" * 40
        (fstate / "black-pi.sha").write_text(third + "\n")
        rc, err, rev, asked = follow("--github", "o/r", FAKE_GH_BODIES=json.dumps({f"{third}...{HEAD}": "ahead"}))
        check(rc == 0 and rev == HEAD and len(asked) == 1 and f"repos/o/r/compare/{third}...{HEAD}" in asked[0],
              f"--follow: the lead's sha ahead of the host's: due, at the lead's sha ({rc}, {rev}, {asked}, {err!r})")
        rc, err, rev, asked = follow("--github", "o/r", FAKE_GH_BODIES=json.dumps({f"{third}...{HEAD}": "behind"}))
        check(rc == 1 and rev is None and "is behind against black-pi's" in err,
              f"--follow: the lead behind the host is not due, so no host moves back ({rc}, {err!r})")
        rc, err, rev, asked = follow("--github", "o/r", FAKE_GH_FAIL="compare")
        check(rc == 1 and rev is None and "could not compare" in err,
              f"--follow: gh failing is not due ({rc}, {err!r})")
        rc, err, rev, asked = follow()
        check(rc == 2 and "--follow needs --github OWNER/NAME" in err, f"--follow without --github is a usage error ({rc})")
        run(*common, "msi-ms7758", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        journal.unlink()
        (state / "msi-ms7758.drv").write_text(f"{OTHER} /nix/store/t-top.drv\n")
        moves()
        rc, err = run(*common, "--record", "msi-ms7758", FAKE_START_USEC="1")
        check(rc == 0 and journal.read_text().strip().endswith("heavy_builds=unknown mode=switch live=none"),
              f"--record with no count from --run says heavy_builds=unknown ({rc}, {journal.read_text()!r})")
        got = moves()
        check(moved(got, err, "merged", "deployed", "deployed", f"msi-ms7758@{HEAD}"),
              f"--record of a live switch with no live check fires one merged deployed -> deployed ({got}, {err!r})")
        top = state / "msi-ms7758.top"
        check(top.exists() and top.read_text().split()[:2] == [HEAD, "unknown"]
              and not (state / "msi-ms7758.drv").exists(),
              f"--record with a drvPath kept for another rev says unknown ({top.read_text() if top.exists() else None!r})")
        (state / "black-pi.rev").write_text(HEAD + "\n")
        rc, err = run(*common, "--record", "black-pi", FAKE_START_USEC="1")
        top = state / "black-pi.top"
        check(rc == 0 and top.exists() and top.read_text().strip() == f"{HEAD} unknown none unknown",
              f"--record with no drvPath from --run says unknown ({rc}, {top.read_text() if top.exists() else None!r})")
        tops = []
        for rev, top_drv in ((OTHER, "/nix/store/t-top.drv"), (HEAD, "/nix/store/t-top.drv"),
                             (OTHER, "/nix/store/u.drv")):
            (state / "black-pi.rev").write_text(rev + "\n")
            (state / "black-pi.drv").write_text(f"{rev} {top_drv}\n")
            run(*common, "--record", "black-pi", FAKE_START_USEC="1")
            tops.append(top.read_text().strip())
        (state / "black-pi.top").write_text(f"{HEAD} /nix/store/t-top.drv\n")
        (state / "black-pi.rev").write_text(HEAD + "\n")
        run(*common, "--record", "black-pi", FAKE_START_USEC="1")
        tops.append(top.read_text().strip())
        check(tops == [f"{OTHER} /nix/store/t-top.drv {HEAD} unknown",
                       f"{HEAD} /nix/store/t-top.drv {OTHER} /nix/store/t-top.drv",
                       f"{OTHER} /nix/store/u.drv {HEAD} /nix/store/t-top.drv",
                       f"{HEAD} unknown {OTHER} unknown"],
              f"--record carries the previous recorded sha and the drvPath its STATE/HOST.top gave, unknown after an "
              f"unknown deploy or when that .top names another sha than STATE/HOST.sha ({tops})")
        (state / "msi-ms7758.sha").unlink()
        run(*common, "msi-ms7758", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        refused, (rc, err) = (run(*common, "--record", "msi-ms7758", FAKE_JOURNAL_FAIL="1")[0],
                              run(*common, "msi-ms7758", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"})))
        check(rc == 0 and refused == 1 and not (state / "msi-ms7758.sha").exists(),
              f"another host's record does not make this one current, nor does its own --record whose deploy record "
              f"the journal refuses: that exits 1 and writes no sha ({refused}, {rc}, {err!r})")

        (state / "asus-b460m.rev").write_text(HEAD + "\n")
        kept_sha = (state / "asus-b460m.sha").read_text() if (state / "asus-b460m.sha").exists() else None
        (state / "asus-b460m.sha").write_text(OTHER + "\n")
        for result, want in (("exit-code", 1), ("timeout", 1), ("exec-condition", 0), ("success", 0)):
            journal.unlink(missing_ok=True)
            moves()
            rc, err = run("--state", str(state), "--record-failure", "asus-b460m", FAKE_START_USEC="1",
                          SERVICE_RESULT=result)
            recs = journal.read_text().splitlines() if journal.exists() else []
            got = moves()
            check(moved(got, err, "merged", "failed", "deploy_failed", f"asus-b460m@{HEAD}") if want
                  else got == [] and "factory-transition" not in err,
                  f"--record-failure with SERVICE_RESULT={result}: {want} merged failed -> deploy_failed move(s) "
                  f"({got}, {err!r})")
            check(rc == 0 and len(recs) == want
                  and all("node=asus-b460m result=fail " in r and f"reason={result} " in r and f" sha={HEAD[:7]} prev={OTHER[:7]}" in r
                          and not CONST.search(r) for r in recs),
                  f"--record-failure with SERVICE_RESULT={result}: {want} result=fail record(s) with the rev's sha "
                  f"and the last good deploy's as prev, the range still owed "
                  f"(#1927) ({rc}, {recs}, {err!r})")
        (state / "asus-b460m.rev").unlink()
        (state / "asus-b460m.sha").unlink()
        if kept_sha is not None:
            (state / "asus-b460m.sha").write_text(kept_sha)
        journal.unlink(missing_ok=True)
        rc, err = run("--state", str(state), "--record-failure", "asus-b460m", SERVICE_RESULT="exit-code")
        recs = journal.read_text().splitlines() if journal.exists() else []
        got = moves()
        check(moved(got, err, "merged", "failed", "deploy_failed", "asus-b460m@unknown"),
              f"--record-failure with no rev: its move names the rev unknown ({got}, {err!r})")
        check(rc == 0 and len(recs) == 1 and " sha=unknown prev=" in recs[0],
              f"--record-failure with no rev: one result=fail record, sha=unknown ({rc}, {recs}, {err!r})")

        rc, err = run("--canary", "deploy-acer-swift.service", FAKE_FAILED="deploy-acer-swift.service")
        check(rc == 1 and "deploy-acer-swift.service is failed" in err, f"a failed canary: not due ({rc}, {err!r})")
        got = moves()
        check(moved(got, err, "merged", "canary_held", "merged", "unknown@unknown"),
              f"a failed canary outside a deploy-HOST.service cgroup: one canary_held move, host unknown ({got}, {err!r})")
        rc, err = run("--canary", "deploy-acer-swift.service")
        check(rc == 0, f"a canary that is not failed: due ({rc}, {err!r})")
        got = moves()
        check(got == [] and "factory-transition" not in err, f"a canary that is not failed fires nothing ({got})")
        (t / "cgroup").write_text("0::/system.slice/deploy-lenovo.service\n")
        (state / "lenovo.rev").write_text(HEAD + "\n")
        rc, err = run("--state", str(state), "--canary", "deploy-acer-swift.service",
                      FAKE_FAILED="deploy-acer-swift.service")
        got = moves()
        check(rc == 1 and moved(got, err, "merged", "canary_held", "merged", f"lenovo@{HEAD}"),
              f"a failed canary held in deploy-lenovo.service: one merged canary_held -> merged for lenovo's rev "
              f"({rc}, {got}, {err!r})")
        (t / "cgroup").unlink()
        (state / "lenovo.rev").unlink()
        streak = t / "streak"
        rc, err = run("--first-failure", "acer-swift", "--state", str(streak), FAKE_START_USEC="0")
        check(rc == 0, f"--first-failure: no good deploy and no page since boot: page ({rc}, {err!r})")
        streak.mkdir()
        (streak / "acer-swift.sha").write_text(HEAD + "\n")
        paged = str(int(time.monotonic() * 1e6))
        rc, err = run("--first-failure", "acer-swift", "--state", str(streak), FAKE_START_USEC=paged)
        check(rc == 1 and "already paged" in err,
              f"--first-failure: the pager ran after the last good deploy: the second failure in a row is quiet "
              f"({rc}, {err!r})")
        (streak / "acer-swift.sha").write_text(HEAD + "\n")
        rc, err = run("--first-failure", "acer-swift", "--state", str(streak), FAKE_START_USEC=str(int(paged) - 10**6))
        check(rc == 0, f"--first-failure: a good deploy after the last page: the next failure pages ({rc}, {err!r})")
        rc, err = run("--first-failure", "acer-swift", "--state", str(streak), FAKE_START_USEC="")
        check(rc == 0, f"--first-failure: an unreadable pager state pages ({rc}, {err!r})")
        rc, err = run("--reachable", "acer-swift")
        check(rc == 0 and err == "", f"a host that answers ssh is reachable ({rc}, {err!r})")
        rc, err = run("--reachable", "msi-ms7758", FAKE_SSH_RC="255")
        check(rc == 1 and "msi-ms7758 down or asleep: skipped" in err,
              f"ssh's 255 (down or asleep) becomes exit 1, an ExecCondition skip, not a failure ({rc}, {err!r})")
        lockfile = t / "heavy-work.lock"
        lockfile.touch()
        guest = "dev1 container systemd-nspawn nixos 27.05 10.233.193.2…\n"
        proc = t / "proc"
        comms = ["systemd", "systemd", "(sd-pam)", "MainThread", "dbus-broker-lau", "dbus-broker", "systemd-socket-",
                 "systemd-logind", "systemd-journal", "nsncd", "fish", "agetty", "bash", "sh", "cat"]

        def fake_proc(extra=(), held=False):
            shutil.rmtree(proc, ignore_errors=True)
            for pid, comm in enumerate([*comms, *extra], start=1):
                (proc / str(pid)).mkdir(parents=True)
                (proc / str(pid) / "comm").write_text(comm + "\n")
            st = os.stat(lockfile)
            dev = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}"
            (proc / "locks").write_text(f"1: POSIX  ADVISORY  WRITE 9 {dev}:{st.st_ino + 1} 0 EOF\n"
                                        + (f"2: FLOCK  ADVISORY  WRITE 7 {dev}:{st.st_ino} 0 EOF\n"
                                           f"3: -> FLOCK  ADVISORY  WRITE 8 {dev}:{st.st_ino} 0 EOF\n" if held else ""))

        def idle(*extra, **env):
            r = run("--idle", "acer-swift", *extra, **{"FAKE_LOCKFILE": str(lockfile), "FAKE_PROC": str(proc), **env})
            return r[0], r[1].strip()
        fake_proc()
        rc, err = idle()
        sent = (t / "nix-argv.idle").read_text().splitlines()
        check(rc == 0 and err == "", f"idle: no guest, no claude or pi among a guest's real comms, the lock free, another "
                                     f"lock on the same device ({rc}, {err!r})")
        check(sent[-2] == "deploy@acer-swift" and "StrictHostKeyChecking=yes" in sent and "ps " not in sent[-1]
              and "cat /proc/[0-9]*/comm" in sent[-1] and "cat /proc/locks" in sent[-1]
              and "/run/work-locks/heavy-work.lock" in sent[-1],
              f"one ssh as deploy, host key pinned, reading /proc/*/comm, never ps's truncated cgroup ({sent[-1]})")
        for comm in (".claude-wrapped", "claude", ".pi-wrapped", "pi"):
            fake_proc([comm])
            rc, err = idle()
            check(rc == 1 and err == "deploy-due: acer-swift is not idle: 1 claude or pi processes",
                  f"a process named {comm}: busy ({rc}, {err!r})")
        fake_proc([".claude-wrapped", ".claude-wrapped"])
        rc, err = idle()
        check(rc == 1 and err.endswith("2 claude or pi processes"), f"two sessions, as acer's dev1 and dev2: busy ({err!r})")
        fake_proc(["claude-helper", "pi-hole", "node"])
        rc, err = idle()
        check(rc == 0, f"other comms (claude-helper, pi-hole, node) keep nothing busy ({rc}, {err!r})")
        fake_proc()
        rc, err = idle(FAKE_MACHINES=guest)
        check(rc == 1 and err.endswith("guest dev1 running"),
              f"a guest in machinectl list, even with no agent in it: busy ({rc}, {err!r})")
        fake_proc(held=True)
        rc, err = idle()
        check(rc == 1 and err.endswith("/run/work-locks/heavy-work.lock held"),
              f"a holder of the heavy-work lock's device and inode in /proc/locks: busy ({rc}, {err!r})")
        fake_proc()
        rc, err = idle(FAKE_MACHINECTL_RC="1")
        check(rc == 1 and "no complete reading" in err, f"machinectl failing: busy, not idle ({rc}, {err!r})")
        rc, err = idle(FAKE_LOCKFILE=str(t / "absent.lock"))
        check(rc == 1 and "no complete reading" in err, f"no lock to stat: busy, not idle ({rc}, {err!r})")
        rc, err = idle(FAKE_IDLE_RC="255")
        check(rc == 1 and "ssh exited 255" in err, f"a failed ssh: busy, not idle ({rc}, {err!r})")
        for unit in ("active", "activating", "deactivating", ""):
            rc, err = idle("--unit", "deploy-acer-swift.service", FAKE_ACTIVE=unit)
            check(rc == 1 and f"deploy-acer-swift.service is {unit or 'unreadable'}" in err,
                  f"the host's deploy {unit or 'unreadable'}: busy ({rc}, {err!r})")
        for unit in ("inactive", "failed"):
            rc, err = idle("--unit", "deploy-acer-swift.service", FAKE_ACTIVE=unit)
            check(rc == 0, f"the host's deploy {unit}: idle ({rc}, {err!r})")

        def pend(links, **env):
            state.mkdir(exist_ok=True)
            (state / "acer-swift.boot").write_text("staged\n")
            rc, err = run("--state", str(state), "--pending", "acer-swift", "--target", "acer-swift",
                          FAKE_LINKS=links, **env)
            return rc, err, (state / "acer-swift.boot").exists()
        rc, err, kept = pend(f"{OLD_KERNEL} {OLD_SYSTEMD} {KERNEL} {SYSTEMD}")
        asked = (t / "nix-argv.readlink").read_text()
        check(rc == 0 and kept, f"--pending: booted kernel and systemd are not the next boot's: pending ({rc}, {err!r})")
        check(asked == "readlink -e /run/booted-system/kernel /run/booted-system/systemd "
                       "/nix/var/nix/profiles/system/kernel /nix/var/nix/profiles/system/systemd",
              f"--pending reads the kernel and systemd links, through deploy-rs's activatable wrapper ({asked!r})")
        rc, err, kept = pend(f"{KERNEL} {OLD_SYSTEMD} {KERNEL} {SYSTEMD}")
        check(rc == 0 and kept, f"--pending: only systemd differs: pending ({rc}, {err!r})")
        got = moves()
        check(got == [] and "factory-transition" not in err, f"--pending while still pending fires nothing ({got})")
        rc, err, kept = pend(f"{KERNEL} {SYSTEMD} {KERNEL} {SYSTEMD}")
        check(rc == 1 and not kept and "no reboot pending" in err,
              f"--pending: it booted the staged kernel and systemd (a reboot or a wake), though /run/booted-system is not "
              f"the activatable profile: no reboot, the .boot goes ({rc}, {kept})")
        got = moves()
        check(moved(got, err, "staged", "rebooted", "deployed", f"acer-swift@{HEAD}"),
              f"--pending removing the .boot fires one staged rebooted -> deployed for the recorded sha ({got}, {err!r})")
        (state / "acer-swift.boot").unlink(missing_ok=True)
        rc, err = run("--state", str(state), "--pending", "acer-swift", "--target", "acer-swift",
                      FAKE_LINKS=f"{KERNEL} {SYSTEMD} {KERNEL} {SYSTEMD}")
        got = moves()
        check(rc == 1 and got == [] and "factory-transition" not in err,
              f"--pending with no .boot to remove fires no rebooted ({rc}, {got}, {err!r})")
        bare = t / "bin-bare"
        bare.mkdir()
        for n in ("ssh", "systemctl", "systemd-cat"):
            (bare / n).symlink_to(bins / n)
        rc, err, kept = pend(f"{KERNEL} {SYSTEMD} {KERNEL} {SYSTEMD}", PATH=f"{bare}:/usr/bin:/bin")
        got = moves()
        check(rc == 1 and not kept and got == [] and "no reboot pending" in err and "Traceback" not in err
              and "factory-transition machine=delivery from=staged to=deployed event=rebooted" in err
              and "could not run platform-record" in err,
              f"--pending in the reboot unit, whose PATH has no platform-record: the move on stderr, the .boot gone, "
              f"no traceback ({rc}, {kept}, {got}, {err!r})")
        rc, err, kept = pend(f"{KERNEL} {SYSTEMD} {KERNEL}")
        check(rc == 1 and kept, f"--pending: half a reading: no reboot, the .boot stays ({rc}, {kept}, {err!r})")
        got = moves()
        check(got == [] and "factory-transition" not in err, f"--pending on half a reading fires nothing ({got})")
        rc, err = run("--pending", "acer-swift")
        check(rc == 2 and "--target" in err, f"--pending without --target is a usage error ({rc}, {err!r})")
        check(not (t / "rebooted").exists(), "--pending and --idle never reboot")
        def health(host="asus-b460m", **env):
            journal.unlink(missing_ok=True)
            moves()
            rc, err = run("--state", str(state), "--healthy", host, **env)
            recs = journal.read_text().splitlines() if journal.exists() else []
            return rc, err, recs

        rc, err, recs = health(FAKE_UNITS="")
        check(rc == 0 and recs == [], f"--healthy: running with no failed unit: due, no record ({rc}, {recs}, {err!r})")
        rc, err, recs = health(FAKE_UNITS="acme-order-renew-sammasak.dev.service loaded activating auto-restart Order",
                               FAKE_STATUS="acme-order-renew-sammasak.dev.service:10")
        check(rc == 1 and "acme-order-renew-sammasak.dev.service" in err and len(recs) == 1
              and "result=skipped reason=auto-restart" in recs[0] and " prev=" in recs[0] and not CONST.search(recs[0]),
              f"--healthy: running, but a unit in auto-restart after exit 10 (17 Dec 13:09): skipped and recorded, "
              f"no constant fields (#1927) ({rc}, {recs}, {err!r})")
        rc, err, recs = health(FAKE_UNITS="relay.service loaded activating auto-restart Relay",
                               FAKE_STATUS="relay.service:0")
        check(rc == 0 and recs == [],
              f"--healthy: a unit in auto-restart after a clean exit, which s-t-c does not count: due ({rc}, {err!r})")
        rc, err, recs = health(FAKE_SYSTEM="degraded",
                               FAKE_UNITS=r"dev-disk-by\x2duuid-x.swap loaded failed failed Swap")
        check(rc == 1 and len(recs) == 1 and "reason=degraded" in recs[0] and not CONST.search(recs[0]),
              f"--healthy: degraded by a failed swap, which no unit alert covers: skipped and recorded, "
              f"no constant fields (#1927) ({rc}, {recs})")
        sha = "4e246c38" * 5
        weekly = (f"nixpkgs-weekly@{sha}.service loaded failed failed Weekly;"
                  f"nixpkgs-weekly-pull@{sha}.service loaded failed failed Pull;"
                  "nixpkgs-weekly-lane.service loaded failed failed Lane;"
                  "input-bump-lane.service loaded failed failed Pins")
        rc, err, recs = health(FAKE_SYSTEM="degraded", FAKE_UNITS=weekly)
        check(rc == 0 and recs == [],
              f"--healthy: degraded only by failed weekly-lane and input-bump-lane units, which s-t-c resets before it switches: due "
              f"(#1686) ({rc}, {recs}, {err!r})")
        rc, err, recs = health(FAKE_SYSTEM="degraded", FAKE_UNITS=f"{weekly};relay.service loaded failed failed Relay")
        check(rc == 1 and "relay.service" in err and "nixpkgs-weekly" not in err and len(recs) == 1
              and "reason=degraded" in recs[0],
              f"--healthy: a weekly failure beside another failed unit: skipped, naming only the other ({rc}, {err!r})")
        for near in ("nixpkgs-weekly-lane-x.service", "nixpkgs-weekly-pull-x.service", "xnixpkgs-weekly-lane.service",
                     f"nixpkgs-weekly@{sha}.timer", "input-bump-lane-x.service", "xinput-bump-lane.service"):
            rc, err, recs = health(FAKE_SYSTEM="degraded", FAKE_UNITS=f"{near} loaded failed failed X")
            check(rc == 1 and near in err and len(recs) == 1 and "reason=degraded" in recs[0],
                  f"--healthy: {near}, a lookalike of a weekly-lane unit, still skips ({rc}, {err!r})")
        rc, err, recs = health("lenovo", FAKE_SYSTEM="degraded",
                               FAKE_UNITS="deploy-asus-b460m.service loaded failed failed Deploy asus")
        check(rc == 0 and recs == [],
              f"--healthy lenovo: degraded only by another host's failed deploy, which says nothing of lenovo: due "
              f"(#1875) ({rc}, {recs}, {err!r})")
        for near in ("deploy-lenovo.service", "deploy-asus-b460m-reboot.service",
                     "deploy-asus-b460m-reboot-pending.service", "deploy-asus-b460m.timer", "xdeploy-asus-b460m.service"):
            rc, err, recs = health("lenovo", FAKE_SYSTEM="degraded", FAKE_UNITS=f"{near} loaded failed failed X")
            check(rc == 1 and near in err and len(recs) == 1 and "reason=degraded" in recs[0],
                  f"--healthy lenovo: a failed {near}, no other host's deploy, still skips ({rc}, {err!r})")
        rc, err, recs = health(FAKE_SYSTEM="degraded", FAKE_UNITS="")
        check(rc == 1 and len(recs) == 1 and "reason=degraded" in recs[0],
              f"--healthy: degraded with no failed unit listed: skipped, the cause is unknown ({rc}, {recs})")
        rc, err, recs = health(FAKE_SYSTEM="starting", FAKE_UNITS=r"dev-disk-by\x2duuid-x.swap loaded failed failed Swap")
        check(rc == 1 and len(recs) == 1 and "reason=starting" in recs[0] and not CONST.search(recs[0]),
              f"--healthy: still starting, a unit failed: skipped, no constant fields (#1927) ({rc}, {recs})")
        rc, err, recs = health(FAKE_SSH_RC="255")
        check(rc == 1 and len(recs) == 1 and "reason=unreadable" in recs[0] and not CONST.search(recs[0]),
              f"--healthy: state unreadable: skipped, not deployed blind ({rc}, {recs}, {err!r})")
        got = moves()
        check(moved(got, err, "merged", "skipped", "merged", "asus-b460m@unknown"),
              f"--healthy's skip with no rev fires one merged skipped -> merged, rev unknown ({got}, {err!r})")
        (state / "asus-b460m.rev").write_text(HEAD + "\n")
        rc, err, recs = health(FAKE_SYSTEM="degraded", FAKE_UNITS="relay.service loaded failed failed Relay")
        got = moves()
        check(rc == 1 and moved(got, err, "merged", "skipped", "merged", f"asus-b460m@{HEAD}"),
              f"--healthy's skip fires one merged skipped -> merged for the due rev ({rc}, {got}, {err!r})")
        rc, err, recs = health(FAKE_UNITS="")
        got = moves()
        check(rc == 0 and got == [] and "factory-transition" not in err,
              f"--healthy with nothing to skip fires nothing ({rc}, {got}, {err!r})")
        (state / "asus-b460m.rev").unlink()

        lstate, ran = t / "live", t / "live-ran"
        checks = {}
        for prog, code in (("ok-check", 0), ("bad-check", 1)):
            (t / prog / "bin").mkdir(parents=True)
            (t / prog / "bin" / prog).write_text(f'#!/bin/sh\necho "$@" >> {ran}\nexit {code}\n')
            (t / prog / "bin" / prog).chmod(0o755)
            checks[prog] = str(t / prog)
        fixture = {"good": ["ok-check", checks["ok-check"]], "bad": ["bad-check", checks["bad-check"]],
                   "broken": ["ok-check", None]}
        subjects = compare(*(f"Merge pull request #{n} from sammasak/pool/x-{n}" for n in (*range(11, 18), *range(23, 32))),
                           "fix: squashed (#18)", "Merge branch 'main' into pool/x", "names (#20) mid-subject",
                           "fix: no space(#21)x", "fix: no space(#21)", side=("branch work cites its issue (#22)",))
        bodies = {"11": "Summary\r\nLive-check: good\r\n", "12": "Live-check: bad", "13": "Live-check:\tbroken ",
                  "14": "no line, though it says Live-check: good inline", "15": "Live-check: absent",
                  "16": "Live-check: x; rm -rf /", "17": "Live-check: ../a", "18": "Live-check: good",
                  "20": "Live-check: good", "21": "Live-check: good", "22": "Live-check: good",
                  "23": "Summary\nLive-check: Verify_service\n", "24": "Live-check:", "25": " Live-check: good",
                  "26": "live-check: good", "27": "**Live-check:** good", "28": " **Live-check:** good",
                  "29": "**Live-check**: good", "30": "live-check: " + "a" * 100, "31": "Live-check : good"}

        def lived(got, err, event, to):
            item = f"lenovo@{HEAD}"
            return (len(got) == 2 and moved(got[:1], err.split("\n", 1)[0] + "\n", "merged", "deployed", "deployed", item)
                    and moved(got[1:], err.split("\n", 1)[1], "deployed", event, to, item))

        def checked(old=OTHER, boot=False, verified=None, **env):
            shutil.rmtree(lstate, ignore_errors=True)
            lstate.mkdir()
            if boot:
                (lstate / "lenovo.boot").write_text("staged\n")
            for f in ("nix-argv.live", "nix-argv.gh", "live-ran"):
                (t / f).unlink(missing_ok=True)
            (lstate / "lenovo.rev").write_text(HEAD + "\n")
            if old:
                (lstate / "lenovo.sha").write_text(old + "\n")
            if verified:
                (lstate / "lenovo.verified").write_text(verified + "\n")
            (lstate / "lenovo.live").write_text(json.dumps({
                "9": {"sha": OTHER, "check": "good", "result": "pass", "at": 1},
                "12": {"sha": OTHER, "check": "bad", "result": "pass", "at": 1}}))
            env = {"FAKE_GH_SUBJECTS": subjects, "FAKE_GH_BODIES": json.dumps(bodies), "FAKE_LIVE": json.dumps(fixture),
                   **env}
            rc, err = run("--state", str(lstate), "--live", "lenovo", "--flake", flake, "--target", "localhost",
                          "--github", "o/r", "--", str(bins / "nix"), **{k: v for k, v in env.items() if v is not None})
            read = (lambda f: [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else [])
            return (rc, err, json.loads((lstate / "lenovo.live").read_text()), read(t / "nix-argv.live"),
                    read(t / "nix-argv.gh"))

        rc, err, got, nixed, asked = checked()
        results = {pr: (e["result"], e["check"]) for pr, e in got.items() if e["sha"] == HEAD}
        check(rc == 0 and results == {"11": ("pass", "good"), "12": ("fail", "bad"), "13": ("unknown", "broken"),
                                      "15": ("unknown", ""), "18": ("pass", "good"), "14": ("fail", "batch"),
                                      "16": ("unknown", ""), "17": ("unknown", ""), "23": ("unknown", ""),
                                      "24": ("unknown", ""), "25": ("unknown", ""),
                                      "26": ("unknown", ""), "27": ("unknown", ""), "28": ("unknown", ""),
                                      "29": ("unknown", ""), "30": ("unknown", ""), "31": ("unknown", "")}
              and all(isinstance(e["at"], int) and e["at"] > 1 for pr, e in got.items() if pr != "9"),
              f"--live: exit 0 -> pass, exit 1 -> fail and no pass for it, unbuildable -> unknown; a PR without a "
              f"line starting Live-check: gets the batch's worst, fail (#2320), one whose line does not parse (hostile, "
              f"capitalised, empty, indented, lowercase, bold) is unknown, never the batch's pass; a squash subject read like a merge, a PR branch's own "
              f"commit not (#2037); a name not in "
              f"liveChecks.lenovo unknown (#1972) ({rc}, {got}, {err!r})")
        lined = {pr for pr, e in got.items() if e.get("cause") == "line"}
        check(lined == {"15", "16", "17", *map(str, range(23, 32))},
              f"--live: an unknown from the PR's own line (a name declared nowhere, a line that does not parse) has "
              f"cause line, an unbuildable check's unknown none (#2404) ({sorted(lined)})")
        check(f"#30 names Live-check {('live-check: ' + 'a' * 100)[:80]!r}, not in" in err
              and "#25 names Live-check ' Live-check: good', not in" in err,
              f"--live prints a near-miss line raw with !r, cut to 80 characters (#2400) ({err!r})")
        check(got.get("9") == {"sha": OTHER, "check": "good", "result": "pass", "at": 1} and set(got) == {"9", "11", "12", "13", "14", "15", "16", "17", "18", "23", "24", "25", "26", "27", "28", "29", "30", "31"},
              f"--live merges: another PR's entry is kept, the same PR's replaced ({got})")
        check((t / "live-ran").read_text().split() == ["localhost"] * 5,
              f"--live runs each built check with the target as its one argument, each named one and the batch's "
              f"buildable two once ({(t / 'live-ran').read_text()!r})")
        evals = [a for a in nixed if a[0] == "eval"]
        builds = sorted(a[-1] for a in nixed if a[0] == "build")
        check(len(evals) == 1 and evals[0][:3] == ["eval", "--json", f"{flake}?rev={HEAD}#liveChecks"]
              and builds == [f"{flake}?rev={HEAD}#liveChecks.lenovo.{n}" for n in ("bad", "bad", "broken", "broken", "good", "good", "good")]
              and all(a[:3] == ["build", "--no-link", "--print-out-paths"] for a in nixed if a[0] == "build"),
              f"--live: one evaluation of the deployed rev's liveChecks, then a build of each named check found there "
              f"and of every check once for the batch "
              f"({nixed})")
        sent = json.dumps([nixed, asked])
        check("rm -rf" not in json.dumps(nixed) and "../a" not in json.dumps(nixed) and "absent" not in json.dumps(builds),
              f"--live never hands a hostile or absent name to nix ({nixed})")
        check(asked[0][:3] == ["api", "--paginate", f"repos/o/r/compare/{OTHER}...{HEAD}"]
              and sorted(a[1] for a in asked[1:]) == sorted(f"repos/o/r/pulls/{n}" for n in (*range(11, 19), *range(23, 32))),
              f"--live: compare from the last good sha to the deployed rev, then the body of each merged PR only ({sent})")
        for body, live, want, cause, built in [
                ("Live-check: good\nSummary\nLive-check: bad\n", None, ("fail", "good,bad"), None, ["bad", "good"]),
                ("Live-check: good\r\nLive-check: fine\r\nLive-check: good", {**fixture, "fine": fixture["good"]},
                 ("pass", "good,fine"), None, ["fine", "good"]),
                ("Live-check: good\nLive-check: broken", None, ("unknown", "good,broken"), None, ["broken", "good"]),
                ("Live-check: bad\nLive-check: broken", None, ("fail", "bad,broken"), None, ["bad", "broken"]),
                ("Live-check: broken\n**Live-check:** x", None, ("unknown", "broken"), None, ["broken"]),
                ("Live-check: good\nLive-check: speech", None, ("pass", "good"), None, ["good"]),
                ("Live-check: good\n**Live-check:** bad", None, ("unknown", "good"), "line", ["good"]),
                ("Live-check: good. Nothing moves at run time.\nLive-check: bad.\n", None, ("fail", "good,bad"), None,
                 ["bad", "good"]),
                ("Live-check: good\nLive-check: bad.x", None, ("unknown", "good"), "line", ["good"])]:
            rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("two lines (#33)"),
                                                 FAKE_GH_BODIES=json.dumps({"33": body}),
                                                 FAKE_LIVE=json.dumps(live or fixture), FAKE_LIVE_ELSEWHERE='["speech"]')
            journal.unlink(missing_ok=True)
            run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
            entry = got.get("33", {})
            check(rc == 0 and (entry.get("result"), entry.get("check")) == want and entry.get("cause") == cause
                  and sorted(a[-1] for a in nixed if a[0] == "build")
                  == [f"{flake}?rev={HEAD}#liveChecks.lenovo.{n}" for n in built]
                  and journal.read_text().strip().endswith(f"live={want[0]}"),
                  f"--live runs every Live-check line of a PR, each name once, and its entry is their worst, so "
                  f"--record says live=pass only when all pass (#2619) ({body!r}: {entry}, {nixed}, "
                  f"{journal.read_text()!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("deploy-due: read squash merges (#18)"))
        journal.unlink(missing_ok=True)
        run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(rc == 0 and {k: got.get("18", {}).get(k) for k in ("sha", "check", "result")} == {"sha": HEAD, "check": "good", "result": "pass"}
              and [a[1] for a in asked[1:]] == ["repos/o/r/pulls/18"] and journal.read_text().strip().endswith("live=pass"),
              f"--live: a squash subject ending (#N) alone: its body read, its check run, --record says live=pass "
              f"(#2037) ({got}, {asked}, {journal.read_text()!r})")
        moves()
        rc, err, got, nixed, asked = checked()
        journal.unlink(missing_ok=True)
        rc, err = run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(rc == 0 and journal.read_text().strip().endswith("live=fail")
              and f" sha={HEAD[:7]} prev={OTHER[:7]} " in journal.read_text(),
              f"--record: a failed live check of this rev says live=fail, and prev is the sha held before it, "
              f"the batch's start ({rc}, {journal.read_text()!r})")
        check(not (lstate / "lenovo.verified").exists() and (lstate / "lenovo.sha").read_text().strip() == HEAD,
              f"--record with live=fail moves HOST.sha but writes no HOST.verified, so the batch stays owed (#2320)")
        got = moves()
        check(lived(got, err, "live_fail", "failed_live"),
              f"--record with live=fail fires merged deployed, then deployed live_fail -> failed_live ({got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #11 from sammasak/pool/x-11"))
        journal.unlink(missing_ok=True)
        check("factory-transition" not in err and moves() == [], f"--live itself fires no move ({err!r})")
        _, err = run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(rc == 0 and got["11"]["result"] == "pass" and journal.read_text().strip().endswith("live=pass"),
              f"--live: a passing check alone: pass, and --record says live=pass ({got}, {journal.read_text()!r})")
        check((lstate / "lenovo.verified").read_text().strip() == HEAD,
              f"--record with live=pass writes the rev to HOST.verified, the next range's start (#2320)")
        got = moves()
        check(lived(got, err, "live_pass", "live"),
              f"--record with live=pass fires merged deployed, then deployed live_pass -> live ({got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #13 from sammasak/pool/x-13"))
        journal.unlink(missing_ok=True)
        _, err = run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(journal.read_text().strip().endswith("live=unknown"),
              f"--record: an unbuildable check alone says live=unknown, never pass ({journal.read_text()!r})")
        got = moves()
        check(lived(got, err, "live_unknown", "deployed"),
              f"--record with live=unknown fires merged deployed, then deployed live_unknown -> deployed ({got}, {err!r})")
        (lstate / "lenovo.live").write_text(json.dumps({
            "5": {"sha": OTHER, "check": "bad", "result": "fail", "at": 1},
            "11": {"sha": HEAD, "check": "good", "result": "pass", "at": 2}}))
        (lstate / "lenovo.rev").write_text(HEAD + "\n")
        journal.unlink(missing_ok=True)
        run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(journal.read_text().strip().endswith("live=pass"),
              f"--record: another rev's failed entry does not count against this rev's pass ({journal.read_text()!r})")
        (t / "slow-check" / "bin").mkdir(parents=True)
        (t / "slow-check" / "bin" / "slow-check").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
        (t / "slow-check" / "bin" / "slow-check").chmod(0o755)
        started = time.monotonic()
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #19 from sammasak/pool/x-19"),
                                             FAKE_GH_BODIES=json.dumps({"19": "Live-check: slow"}),
                                             FAKE_LIVE=json.dumps({"slow": ["slow-check", str(t / "slow-check")]}),
                                             DEPLOY_DUE_LIVE_TIMEOUT="1")
        check(rc == 0 and got["19"]["result"] == "fail" and "ran past 1 s" in err and time.monotonic() - started < 20,
              f"--live: a check running past the timeout is fail ({rc}, {got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #14 from sammasak/pool/x-14"),
                                             FAKE_LIVE=json.dumps({}))
        check(rc == 0 and "14" not in got and [a for a in nixed if a[0] == "build"] == [],
              f"--live: a PR naming no check on a host with no liveChecks gets no batch entry, nothing built "
              f"({rc}, {got}, {nixed})")
        one = compare("Merge pull request #14 from sammasak/pool/x-14")
        good = ["ok-check", checks["ok-check"]]
        for live_set, want, why in (({"good": good}, "pass", "every check passing"),
                                    ({"good": good, "fork_metrics": good}, "unknown",
                                     "a check whose name nix is never handed, beside a passing one"),
                                    ({"good": good, "broken": ["ok-check", None]}, "unknown",
                                     "an unbuildable check beside a passing one")):
            rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=one, FAKE_LIVE=json.dumps(live_set))
            check(rc == 0 and got.get("14", {}).get("check") == "batch" and got["14"]["result"] == want
                  and "fork_metrics" not in json.dumps(nixed),
                  f"--live: a PR naming no check with {why}: the batch says {want} ({rc}, {got.get('14')}, {nixed})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #15 from sammasak/pool/x-15"),
                                             FAKE_LIVE=json.dumps({"good": good}), FAKE_LIVE_ELSEWHERE='["absent"]')
        check(rc == 0 and got.get("15", {}).get("check") == "batch" and got["15"]["result"] == "pass"
              and "absent" not in json.dumps(nixed) and "another host" in err,
              f"--live: a PR naming a check declared on another host only reads this host's batch, pass (#2404) "
              f"({rc}, {got.get('15')}, {nixed}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #15 from sammasak/pool/x-15"),
                                             FAKE_LIVE=json.dumps({}), FAKE_LIVE_ELSEWHERE='["absent"]')
        check(rc == 0 and "15" not in got and [a for a in nixed if a[0] == "build"] == [],
              f"--live: a PR naming another host's check on a host with no liveChecks owes nothing there (#2404) "
              f"({rc}, {got}, {nixed})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #15 from sammasak/pool/x-15"),
                                             FAKE_LIVE=json.dumps({"good": good}), FAKE_LIVE_ELSEWHERE='["other"]')
        check(rc == 0 and got.get("15") == {**got.get("15", {}), "check": "", "result": "unknown"}
              and "not in liveChecks.lenovo" in err,
              f"--live: a PR naming a check declared on no host is unknown, never the batch's pass (#2404) "
              f"({rc}, {got.get('15')}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("Merge pull request #15 from sammasak/pool/x-15"),
                                             FAKE_LIVE_RAW="7")
        check(rc == 0 and got.get("run", {}).get("result") == "unknown" and "15" not in got and "could not evaluate" in err,
              f"--live: a liveChecks evaluation that is not a pair leaves an unknown run entry, exit 0 (#2404) "
              f"({rc}, {got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=compare("no merge subject"))
        check(rc == 0 and nixed == [] and set(got) == {"9", "12"},
              f"--live: a range with no PR evaluates nothing and records nothing ({rc}, {got}, {nixed})")
        third = "c" * 40
        rc, err, got, nixed, asked = checked(verified=third, FAKE_GH_SUBJECTS=compare(
            "Merge pull request #11 from sammasak/pool/x-11"))
        check(rc == 0 and asked and asked[0][:3] == ["api", "--paginate", f"repos/o/r/compare/{third}...{HEAD}"],
              f"--live reads the range from HOST.verified, not HOST.sha, so a batch that read fail or unknown is read "
              f"again with the next ({asked[:1]})")
        prose = compare("Merge pull request #15 from sammasak/pool/x-15", "Merge pull request #32 from sammasak/pool/x-32")
        for bodies_now, want, settled, why in (
                ({"15": "Live-check: speech", "32": "Live-check: a hand reading the coordinator will take"},
                 "unknown", True, "a prose Live-check line beside a PR naming another host's check"),
                ({"15": "Live-check: speech", "32": "Live-check: gone"}, "unknown", True,
                 "a name declared on no host beside a PR naming another host's check"),
                ({"15": "Live-check: speech", "32": "no line"}, "pass", True,
                 "a PR naming another host's check beside one naming none")):
            rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=prose, FAKE_GH_BODIES=json.dumps(bodies_now),
                                                 FAKE_LIVE=json.dumps({"good": good}), FAKE_LIVE_ELSEWHERE='["speech"]')
            journal.unlink(missing_ok=True)
            run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
            check(rc == 0 and got["15"] == {**got["15"], "check": "batch", "result": "pass"}
                  and journal.read_text().strip().endswith(f"live={want}")
                  and (lstate / "lenovo.verified").exists() == settled
                  and (want == "pass" or f"1 unknown from their Live-check line" in err),
                  f"--live then --record, {why}: live={want}, and HOST.verified moves to the rev, so the next range "
                  f"does not read that line again (#2404) ({got}, {journal.read_text()!r}, {err!r})")
        for held, why in (({"sha": HEAD, "check": "", "result": "unknown", "at": 2}, "an unread body"),
                          ({"sha": HEAD, "check": "broken", "result": "unknown", "at": 2, "cause": "build"},
                           "an unbuildable check"),
                          ({"sha": HEAD, "check": "bad", "result": "fail", "at": 2, "cause": "line"}, "a fail"),
                          ({"sha": HEAD, "check": "", "result": "unknown", "at": 2}, "a live step that did not end")):
            checked(FAKE_GH_SUBJECTS=compare("no merge subject"))
            (lstate / "lenovo.live").write_text(json.dumps({
                "11": {"sha": HEAD, "check": "good", "result": "pass", "at": 2},
                "32": {"sha": HEAD, "check": "", "result": "unknown", "at": 2, "cause": "line"}, "13": held}))
            journal.unlink(missing_ok=True)
            run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
            check(not (lstate / "lenovo.verified").exists() and journal.read_text().strip().endswith(
                      f"live={held['result']}"),
                  f"--record: {why} beside a line's unknown writes no HOST.verified, so the range stays owed (#2404) "
                  f"({journal.read_text()!r})")
        checked(FAKE_GH_SUBJECTS=compare("no merge subject"))
        (lstate / "lenovo.live").write_text(json.dumps({"32": {"sha": OTHER, "check": "", "result": "unknown",
                                                              "at": 2, "cause": "line"}}))
        journal.unlink(missing_ok=True)
        run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(not (lstate / "lenovo.verified").exists() and journal.read_text().strip().endswith("live=none"),
              f"--record: no entry for the rev, only another rev's, writes no HOST.verified (#2404) "
              f"({journal.read_text()!r})")
        checked(boot=True)
        (lstate / "lenovo.live").write_text(json.dumps({"11": {"sha": HEAD, "check": "good", "result": "pass", "at": 2}}))
        journal.unlink(missing_ok=True)
        run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(journal.read_text().strip().endswith("mode=boot live=pass") and not (lstate / "lenovo.verified").exists(),
              f"--record of a staged deploy writes no HOST.verified, even with every check passing "
              f"({journal.read_text()!r})")
        unknown_run = {"sha": HEAD, "check": "", "result": "unknown"}
        rc, err, got, nixed, asked = checked(FAKE_GH_FAIL="compare/")
        check(rc == 0 and set(got) == {"9", "12", "run"} and got["12"]["sha"] == OTHER
              and {k: got["run"][k] for k in unknown_run} == unknown_run and nixed == []
              and "could not list the PRs" in err and "502" in err,
              f"--live: a failed gh compare evaluates nothing, leaves an unknown run entry, says why and exits 0 "
              f"({rc}, {got}, {err!r})")
        journal.unlink(missing_ok=True)
        run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        check(journal.read_text().strip().endswith("live=unknown"),
              f"--record: a live step that did not finish says live=unknown, never none ({journal.read_text()!r})")
        for listed, why in ((compare("fix (#18)", tip=OTHER), "a compare without the deployed rev"),
                            ("not json", "an unreadable compare")):
            rc, err, got, nixed, asked = checked(FAKE_GH_SUBJECTS=listed)
            check(rc == 0 and got.get("run", {}).get("result") == "unknown" and "18" not in got and nixed == []
                  and "could not list the PRs" in err,
                  f"--live: {why} reads no PR, leaves an unknown run entry, exit 0 (#2037) ({rc}, {got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_GH_FAIL="pulls/12")
        check(rc == 0 and got["12"] == {**got["12"], "sha": HEAD, "check": "", "result": "unknown"}
              and "cause" not in got["12"] and got["11"]["result"] == "pass" and "run" not in got and "body of #12" in err,
              f"--live: a failed body read is unknown for that PR alone ({rc}, {got}, {err!r})")
        rc, err, got, nixed, asked = checked(FAKE_LIVE=None)
        check(rc == 0 and set(got) == {"9", "12", "run"} and got["12"]["sha"] == OTHER
              and got["run"]["result"] == "unknown" and "could not evaluate" in err,
              f"--live: a rev whose liveChecks do not evaluate leaves an unknown run entry, exit 0 ({rc}, {got}, {err!r})")
        rc, err, got, nixed, asked = checked(boot=True)
        check(rc == 0 and not (t / "live-ran").exists() and [a for a in nixed if a[0] == "build"] == []
              and {got[pr]["result"] for pr in ("11", "12", "13", "15", "16", "17", "23", "24")} == {"unknown"}
              and "next boot" in err and got["14"] == {**got["14"], "check": "batch", "result": "unknown"},
              f"--live: a rev staged for the next boot runs no check, each named PR unknown ({rc}, {got}, {err!r})")
        journal.unlink(missing_ok=True)
        moves()
        _, err = run("--repo", "x", "--state", str(lstate), "--record", "lenovo", FAKE_START_USEC="1")
        got = moves()
        check(journal.read_text().strip().endswith("mode=boot live=unknown")
              and moved(got, err, "merged", "deployed", "staged", f"lenovo@{HEAD}"),
              f"--record of a staged deploy whose live checks are unknown fires merged deployed if mode_boot -> staged "
              f"alone, no live move from a state it is not in ({got}, {err!r})")
        for old, why in ((None, "no earlier sha"), (HEAD, "the same sha")):
            rc, err, got, nixed, asked = checked(old=old)
            check(rc == 0 and set(got) == {"9", "12"} and nixed == [] and asked == [] and "no live checks" in err,
                  f"--live with {why}: nothing asked or recorded, exit 0 ({rc}, {got}, {err!r})")
        rc, err = run("--live", "lenovo", "--flake", flake, "--target", "localhost", "--", str(bins / "nix"))
        check(rc == 2 and "--github" in err, f"--live without --github is a usage error ({rc}, {err!r})")

        bstate = t / "booted"
        bstate.mkdir()
        (bstate / "lenovo.sha").write_text(OTHER + "\n")
        (bstate / "lenovo.rev").write_text(HEAD + "\n")
        one = {"FAKE_GH_SUBJECTS": compare("Merge pull request #11 from sammasak/pool/x-11"),
               "FAKE_GH_BODIES": json.dumps(bodies), "FAKE_LIVE": json.dumps(fixture)}

        def staged_run(links):
            (t / "nix-argv").unlink(missing_ok=True)
            rc, err = run("--state", str(bstate), "--run", "lenovo", "--flake", flake, "--target", "lenovo", "--",
                          str(bins / "nix"), FAKE_LINKS=" ".join(links))
            return rc, err, (t / "nix-argv").exists()

        def staged_live():
            for f in ("nix-argv.gh", "live-ran"):
                (t / f).unlink(missing_ok=True)
            rc, err = run("--state", str(bstate), "--live", "lenovo", "--flake", flake, "--target", "localhost",
                          "--github", "o/r", "--", str(bins / "nix"), **one)
            asked = [json.loads(x) for x in (t / "nix-argv.gh").read_text().splitlines()] \
                if (t / "nix-argv.gh").exists() else []
            return rc, err, json.loads((bstate / "lenovo.live").read_text()), asked

        def staged_record():
            journal.unlink(missing_ok=True)
            moves()
            rc, err = run("--repo", "x", "--state", str(bstate), "--record", "lenovo", FAKE_START_USEC="1")
            return rc, err, journal.read_text().strip(), moves()

        def text(name):
            f = bstate / name
            return f.read_text() if f.exists() else None

        rc, err, ran_rs = staged_run([OLD_SYSTEMD, KERNEL])
        check(rc == 0 and ran_rs and (text("lenovo.boot") or "").startswith(f"{OTHER} -> {HEAD[:12]}: systemd and kernel "),
              f"a boot deploy keeps the pre-boot sha in STATE/HOST.boot, OLD -> NEW ({rc}, {text('lenovo.boot')!r})")
        rc, err, got, asked = staged_live()
        check(rc == 0 and got["11"]["result"] == "unknown" and not (t / "live-ran").exists(),
              f"--live while staged runs nothing and leaves #11 unknown ({got}, {err!r})")
        rc, err, rec, got = staged_record()
        check(rc == 0 and rec.endswith("mode=boot live=unknown") and text("lenovo.sha") == HEAD + "\n",
              f"--record of the staged deploy writes the new sha, mode=boot ({rec!r})")
        (bstate / "lenovo.rev").write_text(HEAD + "\n")
        rc, err, ran_rs = staged_run([OLD_SYSTEMD, KERNEL])
        check(rc == 0 and ran_rs and (text("lenovo.boot") or "").startswith(f"{OTHER} -> "),
              f"a second boot deploy while staged keeps the first one's pre-boot sha, not STATE/HOST.sha "
              f"({text('lenovo.boot')!r})")
        (bstate / "lenovo.rev").unlink()
        rc, err = run("--state", str(bstate), "--pending", "lenovo", "--target", "lenovo",
                      FAKE_LINKS=f"{KERNEL} {SYSTEMD} {KERNEL} {SYSTEMD}")
        moves()
        check(rc == 1 and text("lenovo.boot") is None and text("lenovo.booted") == OTHER + "\n",
              f"--pending after the boot removes the .boot and keeps its pre-boot sha in STATE/HOST.booted "
              f"({rc}, {text('lenovo.booted')!r}, {err!r})")
        rc, err = run("--repo", "x", "--state", str(bstate), "lenovo", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 0 and text("lenovo.rev") == HEAD + "\n",
              f"the first due check after the boot: due though main's head is the recorded sha, the staged PRs' live "
              f"checks are owed ({rc}, {err!r})")
        rc, err, ran_rs = staged_run([SYSTEMD, KERNEL])
        check(rc == 0 and not ran_rs and "since its boot" in err and text("lenovo.heavy") is not None,
              f"--run of the rev the host already booted: counted, no deploy-rs, exit 0 ({rc}, {err!r})")
        rc, err = run("--state", str(bstate), "--live", "lenovo", "--flake", flake, "--target", "localhost",
                      "--github", "o/r", "--", str(bins / "nix"), **{**one, "FAKE_GH_FAIL": "compare/"})
        check(rc == 0 and "could not list the PRs" in err and text("lenovo.booted") == OTHER + "\n",
              f"--live after the boot whose compare fails keeps STATE/HOST.booted, so the owed checks run again "
              f"({rc}, {text('lenovo.booted')!r}, {err!r})")
        rc, err, got, asked = staged_live()
        check(rc == 0 and got["11"] == {**got["11"], "sha": HEAD, "result": "pass"} and "run" not in got
              and asked and asked[0][:3] == ["api", "--paginate", f"repos/o/r/compare/{OTHER}...{HEAD}"]
              and text("lenovo.booted") is None,
              f"--live after the boot compares from the pre-boot sha, runs #11's check once and drops STATE/HOST.booted "
              f"({got}, {asked}, {err!r})")
        top = text("lenovo.top")
        rc, err, rec, got = staged_record()
        check(top is not None and top.split()[2] == OTHER and text("lenovo.top") == top,
              f"--record after the boot keeps the .top of the staged deploy, its previous sha ({top!r}, "
              f"{text('lenovo.top')!r})")
        check(rc == 0 and rec.endswith("mode=switch live=pass")
              and moved(got, err, "deployed", "live_pass", "live", f"lenovo@{HEAD}"),
              f"--record after the boot says live=pass and fires deployed live_pass alone, no second merged deployed "
              f"({rec!r}, {got}, {err!r})")
        rc, err = run("--repo", "x", "--state", str(bstate), "lenovo", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 1 and "already runs main's head" in err, f"the live checks ran once: not due again ({rc}, {err!r})")
        (bstate / "lenovo.rev").write_text(HEAD + "\n")
        rc, err, got, asked = staged_live()
        check(rc == 0 and asked == [] and "no live checks" in err, f"--live again: nothing owed ({asked}, {err!r})")
        check(text("lenovo.verified") == HEAD + "\n",
              f"--record after the boot, live=pass, writes the rev to STATE/HOST.verified ({text('lenovo.verified')!r})")
        (bstate / "lenovo.verified").unlink()
        (bstate / "lenovo.booted").write_text(OTHER + "\n")
        (bstate / "lenovo.sha").write_text(HEAD[:39] + "c\n")
        rc, err, ran_rs = staged_run([SYSTEMD, KERNEL])
        check(rc == 0 and ran_rs and "since its boot" not in err,
              f"--run of a head the host does not run yet deploys it though STATE/HOST.booted is owed ({rc}, {err!r})")
        (bstate / "lenovo.booted").write_text(OTHER + "\n")
        (bstate / "lenovo.sha").write_text(HEAD + "\n")
        (bstate / "lenovo.boot").write_text(f"{OTHER} -> {HEAD[:12]}: systemd and kernel a b -> c d\n")
        rc, err, ran_rs = staged_run([SYSTEMD, KERNEL])
        check(rc == 0 and ran_rs and "since its boot" not in err,
              f"--run while STATE/HOST.boot is still there deploys, it does not take the booted shortcut ({rc}, {err!r})")
        (bstate / "lenovo.booted").unlink(missing_ok=True)
        (bstate / "lenovo.boot").write_text(f"{OTHER} -> {HEAD[:12]}: systemd and kernel a b -> c d\n")
        (bstate / "lenovo.sha").write_text(HEAD[:39] + "c\n")
        rc, err, ran_rs = staged_run([SYSTEMD, KERNEL])
        check(rc == 0 and ran_rs and text("lenovo.boot") is None and text("lenovo.booted") == OTHER + "\n",
              f"a live deploy onto a host that booted its staged deploy without --pending (a wake) keeps the pre-boot "
              f"sha in STATE/HOST.booted ({rc}, {text('lenovo.booted')!r}, {err!r})")
        rc, err, got, asked = staged_live()
        check(rc == 0 and asked and asked[0][2] == f"repos/o/r/compare/{OTHER}...{HEAD}" and text("lenovo.booted") is None,
              f"--live of that deploy compares from the pre-boot sha ({asked}, {err!r})")
        early = "c" * 40
        (bstate / "lenovo.verified").write_text(early + "\n")
        (bstate / "lenovo.booted").write_text(OTHER + "\n")
        rc, err, got, asked = staged_live()
        check(rc == 0 and asked and asked[0][2] == f"repos/o/r/compare/{early}...{HEAD}" and text("lenovo.booted") is None,
              f"--live after a boot starts at STATE/HOST.verified when it names a sha, the pre-boot sha only without "
              f"one ({asked}, {err!r})")

        rc, err = run("acer-swift")
        check(rc == 2 and "--repo is required" in err, f"HOST without --repo is a usage error ({rc}, {err!r})")
        every = (t / "moves.all").read_text().splitlines() if (t / "moves.all").exists() else []
        seen = {(m["from"], m["event"], m["to"]) for m in
                (dict(kv.split("=", 1) for kv in line.split("|", 1)[1].split()) for line in every)}
        check(len(every) > 10 and not any("result=unmatched" in line for line in every)
              and all("result=transition" in line for line in every),
              f"no delivery move over the whole run is result=unmatched ({len(every)} moves)")
        want = {("merged", "deployed", "staged"), ("merged", "deployed", "deployed"), ("merged", "failed", "deploy_failed"),
                ("merged", "skipped", "merged"), ("merged", "canary_held", "merged"), ("deployed", "live_pass", "live"),
                ("deployed", "live_fail", "failed_live"), ("deployed", "live_unknown", "deployed"),
                ("staged", "rebooted", "deployed")}
        check(seen == want, f"the run fires each delivery move of the timer, and only those ({sorted(seen ^ want)})")
    finish()


if __name__ == "__main__":
    main()
