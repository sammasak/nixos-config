"""pkgs/nixpkgs-weekly-lane on fake gh, git, ssh, nix and update command: no gh login runs nothing; a current lock
(no branch) stops after the update; a run updates, builds on the builder, then pulls on the puller, in that order, and
opens the PR from pool/nixpkgs-<ISO week> with a row per manifest host (full drvPath and outPath, cache, kernel and
systemd old -> new, release, closure and its change, mode live or boot) and the watchlist; Routine for patch moves
only, Review for a kernel minor, a NVIDIA major, a path the cache lacks or a host that does not answer; a failed build
skips the pull and opens the PR with its journal tail, exit 1, and so does a failed pull; a build unit that exits 0
with no manifest (skipped by its window) ends the run with no pull and no PR; an existing PR gets its body replaced; the flake and its inputs are archived to the builder and the puller before
either unit starts (msi has no GitHub key for the private inputs, 18 Dec), and a failed archive (its rc and output captured from a real one) starts no unit and opens
the PR with its error, exit 1; a drvPath the puller evaluated otherwise than the builder fails the run as Review.
--inputs NAME..., app repos pinned by rev in flake.nix (#1688 PR 10), bump at most one pin per run. The pin's ref
(HEAD without one) is read by `git ls-remote`; a current pin is skipped. The update gets flake.nix with only that
input's line moved: paddock-serve, at paddock's rev, keeps it. Then the same build, pull and PR. An input with no rev
pin, or an update that pushes no branch, exits 1. Started outside --start-window, the run makes no call at all; with
the builder down it exits 0 before the bump. Two due pins: today's rotation picks one, and an already-pushed bump
branch is not due.
Run: python3 scripts/test-nixpkgs-weekly-lane.py LANE ARCHIVE_FAIL (a real failed nix flake archive's rc and output)"""

import datetime
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile

from gate_probe import check, finish

SHA = "e" * 40
OLD, NEW = "02c6afce621f9d1b6615b45fc03c69ee4a176a3e", "9" * 40
PADDOCK = "9c6f555035caf0e2992d82d737bc448b3714a233"
BASE = "b" * 40
OTHER = "d" * 40
ROOTS = ("nixpkgs", "skills", "herman", "paddock", "paddock-serve")
FAILED = "Lane run failed: attempt"
LEAK = "error: herman/src/secret.rs:12: private source line"
FLAKE = f'''  inputs = {{
    skills.url = "git+ssh://git@github.com/sammasak/skills";
    herman.url = "git+ssh://git@github.com/sammasak/herman?rev={OLD}";
    herman.flake = false;
    paddock.url = "git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-9c6f555&rev={PADDOCK}";
    paddock-serve.url = "git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-9c6f555&rev={PADDOCK}";
  }};
'''
BUMPED = FLAKE.replace(f"herman?rev={OLD}", f"herman?rev={NEW}")
S = "/nix/store/"
FAKE = r'''import datetime, json, os, re, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
w = json.load(open(os.environ["WORLD"]))
st = json.load(open(os.environ["STATE"]))
with open(os.environ["LOG"], "a") as f:
    f.write(json.dumps([name, args] + ([open(args[2]).read()] if name == "update" and len(args) > 2 and args[2] else [])) + "\n")


def save():
    json.dump(st, open(os.environ["STATE"], "w"))


def rev(r):
    r = r.removeprefix("origin/").removeprefix("refs/heads/")
    return st["branches"].get(r, r)


def move(sha):
    for b, tip in list(st["branches"].items()):
        if b != "main" and tip == w["sha"]:
            st["branches"][b] = sha
            for p in st["prs"]:
                if p["headRefName"] == b and p["state"] == "OPEN":
                    p["headRefOid"] = sha
    save()


def flag(f, default=None):
    return args[args.index(f) + 1] if f in args else default


if name == "update":
    week = datetime.date.today().isocalendar()
    defaults = ["nixpkgs", "origin/main", "", f"lane/nixpkgs-{week.year}-W{week.week:02d}"]
    input_name, base, flake, branch = (args + defaults[len(args):])[:4]
    if branch in st["branches"] or not w["pushed"]:
        sys.exit(0)
    parent = rev(base)
    files = dict(st["commits"][parent]["files"])
    lock = json.loads(files["flake.lock"])
    if input_name == "nixpkgs":
        lock["nodes"]["nixpkgs"]["locked"] = w["locks"]["new"]
    else:
        files["flake.nix"] = open(flake).read()
        m = re.search(rf'\b{re.escape(input_name)}\.url = "[^"]*rev=([0-9a-f]{{40}})', files["flake.nix"])
        lock["nodes"][input_name]["locked"]["rev"] = m.group(1)
    tamper = w.get("tamper", {})
    lock["nodes"].update(tamper.get("nodes", {}))
    files["flake.lock"] = json.dumps(lock, indent=2)
    files.update(tamper.get("files", {}))
    sha = os.environ.get("PUSH_SHA") or w["sha"]
    st["commits"][sha] = {"parents": tamper.get("parents", [parent]), "files": files}
    st["branches"][branch] = sha
    save()
    sys.exit(0)
if name == "gh":
    if args[:2] == ["auth", "status"]:
        sys.exit(w.get("auth_rc", 0))
    fields = flag("--json", "").split(",")
    if args[:2] == ["pr", "list"]:
        if w.get("pr_list_rc"):
            sys.exit(w["pr_list_rc"])
        states = {"open": ["OPEN"], "closed": ["CLOSED", "MERGED"], "merged": ["MERGED"],
                  "all": ["OPEN", "CLOSED", "MERGED"]}[flag("--state", "open")]
        print(json.dumps([{k: p[k] for k in fields} for p in st["prs"]
                          if p["headRefName"] == flag("--head") and p["state"] in states]))
        sys.exit(0)
    if args[:2] in (["pr", "view"], ["pr", "edit"]):
        hits = [p for p in st["prs"] if str(p["number"]) == args[2] or p["headRefName"] == args[2]]
        if not hits:
            sys.exit(1)
        if args[1] == "view":
            print(json.dumps({k: hits[-1][k] for k in fields}))
        else:
            hits[-1]["body"] = flag("--body")
            save()
        sys.exit(0)
    if args[:2] == ["pr", "create"]:
        if w.get("pr_create_rc"):
            sys.exit(w["pr_create_rc"])
        number = 100 + len(st["prs"])
        st["prs"].append({"number": number, "headRefName": flag("--head"), "state": "OPEN", "body": flag("--body"),
                          "headRefOid": st["branches"][flag("--head")]})
        save()
        if w.get("move", {}).get("at") == "create":
            move(w["move"]["sha"])
        print(f"https://github.com/o/r/pull/{number}")
    sys.exit(0)
if name == "git":
    sub = args[2]
    if sub == "ls-remote" and "origin" not in args:
        for line in w.get("upstream_lines", []):
            print(line)
        if args[-1] in w.get("upstream", {}):
            print(w["upstream"][args[-1]] + "\t" + args[-1])
    elif sub == "ls-remote":
        for line in w.get("origin_lines", []):
            print(line)
        tip = st["branches"].get(args[-1].removeprefix("refs/heads/"))
        if tip:
            print(tip + "\t" + args[-1])
    elif sub == "rev-parse":
        print(rev(args[3]))
    elif sub == "show":
        r, _, path = args[3].partition(":")
        files = st["commits"].get(rev(r), {}).get("files", {})
        if path not in files:
            sys.exit(128)
        print(files[path], end="")
    elif sub == "rev-list":
        c = rev(args[-1])
        print(" ".join([c] + st["commits"][c]["parents"]))
    elif sub == "diff":
        a, b = (st["commits"][rev(x)]["files"] for x in args[-2:])
        print("\n".join(sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))))
    elif sub == "merge-base":
        want, todo = rev(args[-2]), [rev(args[-1])]
        while todo:
            c = todo.pop()
            if c == want:
                sys.exit(0)
            todo += st["commits"].get(c, {}).get("parents", [])
        sys.exit(1)
    sys.exit(0)
if name == "ssh":
    target, cmd = args[-2].split("@")[1], args[-1]
    if cmd == "true":
        sys.exit(255 if target in w.get("down", []) else 0)
    if cmd.startswith("sudo systemctl start --wait "):
        if w.get("move", {}).get("at") == "build" and cmd.split()[-1].startswith("nixpkgs-weekly@"):
            move(w["move"]["sha"])
        sys.exit(w.get("units", {}).get(cmd.split()[-1], 0))
    if cmd.startswith("sudo journalctl"):
        print("error: builder for '/nix/store/x-linux-7.3.9.drv' failed\n" + w.get("leak", ""))
        sys.exit(0)
    if cmd.startswith("cat "):
        if w.get("no_manifest"):
            sys.exit(1)
        print(json.dumps(w.get("manifests", {}).get(target, w["manifest"])))
        sys.exit(0)
    if cmd.startswith("readlink -f "):
        links = w["links"].get(target)
        if links is None:
            sys.exit(255)
        print("\n".join(links))
        sys.exit(0)
    sys.exit(9)
if name == "nix" and args[:2] == ["flake", "archive"]:
    target = args[args.index("--to") + 1]
    if target in w.get("archive_fail", []):
        cap = w["archive_capture"]
        sys.stdout.write(cap["stdout"])
        sys.stderr.write(cap["stderr"])
        sys.exit(cap["rc"])
    sys.exit(0)
if name == "nix":
    store = args[args.index("--store") + 1]
    paths = [a for a in args if a.startswith("/nix/store/")]
    if "-r" in args:
        print(json.dumps({p: {} for q in paths for p in w["closures"].get(store, {}).get(q, [])}))
    else:
        print(json.dumps({p: w["infos"].get(store, {}).get(p) for p in paths}))
'''


def world(**over):
    builder, cache = "ssh-ng://deploy@msi.lan", "http://acer.lan:5000"
    new = {h: f"{S}{h[0]}new-nixos-system-{h}-27.05.20261215.0e38b80" for h in ("acer-swift", "black-pi")}
    old = {h: f"{S}{h[0]}old-nixos-system-{h}-27.05.20261201.fe13242" for h in ("acer-swift", "black-pi")}
    k8, k9, sd = f"{S}k8-linux-7.3.8", f"{S}k9-linux-7.3.9", f"{S}sd-systemd-262.1"
    w = {
        "sha": SHA, "pushed": True, "flake_nix": FLAKE, "seed": [], "prs": [],
        "locks": {"base": {"lastModified": 1765756800, "rev": "fe132422aaaa"},
                  "new": {"lastModified": 1797333387, "rev": "0e38b80e8995"}},
        "manifest": {"hosts": [{"host": h, "drvPath": f"{S}d{h[0]}-nixos-system-{h}.drv",
                                                  "outPath": new[h]} for h in new]},
        "infos": {
            builder: {new["acer-swift"]: {"references": [k9, sd], "closureSize": 3 * 2**30},
                      new["black-pi"]: {"references": [k9, sd], "closureSize": 2**30}},
            cache: {new["acer-swift"]: {}, new["black-pi"]: {}},
            "ssh-ng://deploy@acer.lan": {old["acer-swift"]: {"references": [k9, sd], "closureSize": 3 * 2**30 - 2**20}},
            "ssh-ng://deploy@black-pi": {old["black-pi"]: {"references": [k8, sd], "closureSize": 2**30 + 5 * 2**20}},
        },
        "closures": {builder: {new["acer-swift"]: [f"{S}n1-nvidia-x11-620.85.02", f"{S}p1-postgresql-17.6"]},
                     "ssh-ng://deploy@acer.lan": {old["acer-swift"]: [f"{S}n0-nvidia-x11-620.80.01",
                                                                       f"{S}p0-postgresql-17.5"]}},
        "links": {"acer.lan": [old["acer-swift"], f"{k9}/bzImage", sd],
                  "black-pi": [old["black-pi"], f"{k8}/Image", sd]},
    }
    w.update(over)
    return w


def lock(w):
    nodes = {"root": {"inputs": {n: n for n in ROOTS}}, "nixpkgs": {"locked": w["locks"]["base"]},
             "skills": {"locked": {"rev": "5" * 40}}, "herman": {"locked": {"rev": OLD}},
             "paddock": {"locked": {"rev": PADDOCK}}, "paddock-serve": {"locked": {"rev": PADDOCK}}}
    return json.dumps({"nodes": nodes, "root": "root", "version": 7}, indent=2)


def main():
    lane = sys.argv[1]
    week = datetime.date.today().isocalendar()
    branch = f"lane/nixpkgs-{week.year}-W{week.week:02d}"
    here = socket.gethostname()
    bodies = []
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        bins = t / "bin"
        bins.mkdir()
        for n in ("gh", "git", "ssh", "nix", "update"):
            (bins / n).write_text(f"#!{sys.executable} -S\n{FAKE}")
            (bins / n).chmod(0o755)
        log = t / "log"
        env = {"PATH": f"{bins}:{os.environ['PATH']}", "WORLD": str(t / "world.json"),
               "STATE": str(t / "state.json"), "LOG": str(log)}

        def run(w, *extra, keep=False):
            (t / "world.json").write_text(json.dumps(w))
            if not keep:
                base = {"parents": [], "files": {"flake.nix": w["flake_nix"], "flake.lock": lock(w)}}
                (t / "state.json").write_text(json.dumps({"branches": {"main": BASE}, "commits": {BASE: base},
                                                          "prs": []}))
                for input_name, seeded, *sha in w["seed"]:
                    (t / "moved.nix").write_text(BUMPED if input_name == "herman" else w["flake_nix"])
                    subprocess.run([bins / "update", input_name, BASE, str(t / "moved.nix"), seeded],
                                   env=dict(env, PUSH_SHA=sha[0] if sha else ""), check=True)
                st = json.loads((t / "state.json").read_text())
                st["prs"] = [{"number": 7 + i, "state": "OPEN", "body": "", "headRefOid": st["branches"].get(
                    p["headRefName"]), **p} for i, p in enumerate(w["prs"])]
                (t / "state.json").write_text(json.dumps(st))
            log.write_text("")
            r = subprocess.run([lane, "--repo-dir", str(t), "--repo", "o/r", "--update", str(bins / "update"),
                                "--builder", "msi.lan", "--puller", "acer.lan", "--cache", "http://acer.lan:5000",
                                "--targets", json.dumps({"acer-swift": "acer.lan", "black-pi": "black-pi"}), *extra],
                               env=env, capture_output=True, text=True, check=False)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            pr = next((c[1] for c in calls if c[0] == "gh" and c[1][:2] in (["pr", "create"], ["pr", "edit"])), None)
            text = pr[pr.index("--body") + 1] if pr else ""
            bodies.extend(c[1][c[1].index("--body") + 1] for c in calls if c[0] == "gh" and "--body" in c[1])
            return r.returncode, r.stderr, calls, pr, text

        def state():
            return json.loads((t / "state.json").read_text())

        def built(calls):
            return [c[1][-1].split()[-1] for c in calls if c[0] == "ssh" and "systemctl" in c[1][-1]]

        rc, err, calls, pr, _ = run(world(auth_rc=1))
        check(rc == 1 and [c[0] for c in calls] == ["gh"] and "not signed in" in err,
              f"no gh login: exit 1 before the update pushes anything ({rc}, {calls})")

        rc, err, calls, pr, _ = run(world(pushed=False))
        check(rc == 0 and pr is None and not any(c[0] == "ssh" for c in calls) and "nothing to build" in err,
              f"the lock is current (no branch): exit 0, nothing started, no PR ({rc}, {err!r})")

        rc, err, calls, pr, text = run(world())
        archives = [i for i, c in enumerate(calls) if c[0] == "nix" and c[1][:2] == ["flake", "archive"]]
        first_start = next((i for i, c in enumerate(calls) if c[0] == "ssh" and "systemctl" in c[1][-1]), -1)
        check([calls[i][1] for i in archives] == [
            ["flake", "archive", "--to", f"ssh-ng://deploy@{t}", f"github:o/r/{SHA}"] for t in ("msi.lan", "acer.lan")]
              and archives and archives[-1] < first_start,
              f"the flake and its inputs are archived to the builder, then the puller, before any unit starts ({archives})")
        order = [c[0] if c[0] != "ssh" else c[1][-1].split()[-1] if "systemctl" in c[1][-1] else "ssh" for c in calls]
        steps = [o for o in order if o in ("update", f"nixpkgs-weekly@{SHA}.service",
                                            f"nixpkgs-weekly-pull@{SHA}.service")]
        check(rc == 0 and steps == ["update", f"nixpkgs-weekly@{SHA}.service", f"nixpkgs-weekly-pull@{SHA}.service"]
              and order[0] == "gh" and calls[-1][0] == "gh",
              f"gh login, update, build on the builder, pull on the puller, then the PR, in order ({rc}, {steps})")
        starts = [c[1] for c in calls if c[0] == "ssh" and "systemctl" in c[1][-1]]
        check([s[-2] for s in starts] == ["deploy@msi.lan", "deploy@acer.lan"]
              and all("StrictHostKeyChecking=yes" in s for s in starts),
              f"the units start over ssh as deploy, host keys pinned ({starts})")
        check((pr or [])[:2] == ["pr", "create"] and pr[pr.index("--head") + 1] == branch and "--base" in pr
              and pr[pr.index("--title") + 1] == "flake: weekly nixpkgs 2025-12-15 (fe132422) -> 2026-12-15 (0e38b80e)"
              and [p["headRefOid"] for p in state()["prs"]] == [SHA],
              f"the PR opens from {branch} against main at the built sha, titled by the lock dates ({pr})")
        check("**Class: Routine**" in text and f"`{SHA}`" in text and "checks: not run on the builder" in text
              and "eval warnings: not recorded" in text,
              f"patch moves only, all cached: Routine, the head and the checks named ({text[:300]!r})")
        check("| acer-swift | `da-nixos-system-acer-swift.drv` | `anew-nixos-system-acer-swift-27.05.20261215.0e38b80` "
              "| yes | 7.3.9 -> 7.3.9 | 262.1 -> 262.1 | 27.05 | 3072 (+1) | live |" in text
              and "| black-pi | `db-nixos-system-black-pi.drv` | `bnew-nixos-system-black-pi-27.05.20261215.0e38b80` "
              "| yes | 7.3.8 -> 7.3.9 | 262.1 -> 262.1 | 27.05 | 1024 (-5) | boot |" in text,
              f"one row per host: full drvPath and outPath, cache, kernel and systemd old -> new, release, closure "
              f"MiB and its change, live when kernel and systemd stay, boot when the kernel moves ({text!r})")
        check("| acer-swift | 620.80.01 -> 620.85.02 | none | none | 17.5 -> 17.6 |" in text,
              f"the watchlist: NVIDIA, grub, lego, postgresql in the closures, old -> new ({text!r})")

        w = world()
        w["infos"]["ssh-ng://deploy@msi.lan"][w["manifest"]["hosts"][1]["outPath"]]["references"][0] = f"{S}k10-linux-7.4.1"
        w["closures"]["ssh-ng://deploy@msi.lan"][w["manifest"]["hosts"][0]["outPath"]][0] = f"{S}n2-nvidia-x11-630.10"
        del w["infos"]["http://acer.lan:5000"][w["manifest"]["hosts"][0]["outPath"]]
        rc, err, calls, pr, text = run(w)
        check(rc == 0 and "**Class: Review**" in text and "black-pi: kernel 7.3.8 -> 7.4.1" in text
              and "acer-swift: nvidia 620.80.01 -> 630.10" in text and "acer-swift: not on the cache" in text
              and "| NO |" in text,
              f"a kernel minor, a NVIDIA major and a toplevel the cache lacks: Review, each named ({text[:400]!r})")

        rc, err, calls, pr, text = run(world(links={"acer.lan": world()["links"]["acer.lan"]}))
        check(rc == 0 and "**Class: Review**" in text and "black-pi: running system unread" in text
              and "| ? -> 7.3.9 |" in text and text.count("| unknown |") == 1,
              f"a host that does not answer: its old side and mode unknown, Review ({text[:300]!r})")

        for extra, lane_unit in (((), "nixpkgs-weekly-lane"), (("--inputs", "herman"), "input-bump-lane")):
            w = world(units={f"nixpkgs-weekly@{SHA}.service": 1}, leak=LEAK)
            if extra:
                w.update(upstream={"HEAD": NEW})
            rc, err, calls, pr, text = run(w, *extra)
            check(rc == 1 and pr is not None and not any("nixpkgs-weekly-pull@" in " ".join(c[1]) for c in calls)
                  and "**Class: Review**" in text and f"nixpkgs-weekly@{SHA}.service on msi.lan failed (exit 1" in text
                  and f"`journalctl -u nixpkgs-weekly@{SHA}.service` on msi.lan" in text
                  and "x-linux-7.3.9.drv" not in text and LEAK not in text and LEAK in err and "| host |" not in text,
                  f"{lane_unit}, a failed build: no pull, exit 1, the PR names the unit, its exit code and the journal "
                  f"command, and its journal goes to the lane's own stderr, never the public body ({rc}, {text!r})")
            cap = json.loads(pathlib.Path(sys.argv[2]).read_text())
            cap["stderr"] += LEAK + "\n"
            w.update(units={}, archive_fail=["ssh-ng://deploy@acer.lan"], archive_capture=cap)
            rc, err, calls, pr, text = run(w, *extra)
            check(rc == 1 and pr is not None and f"nix flake archive of {SHA[:12]} to acer.lan failed" in text
                  and "(exit 1" in text and f"`journalctl -u {lane_unit}` on {here}" in text
                  and LEAK not in text and "Connection timed out" not in text and LEAK in err,
                  f"{lane_unit}, a failed archive: the PR names the step, the target, the exit code and the lane's "
                  f"journal, and nix's stderr goes to the lane's own stderr only ({rc}, {text!r})")

        rc, err, calls, pr, text = run(world(units={f"nixpkgs-weekly-pull@{SHA}.service": 3}))
        check(rc == 1 and pr is not None and "**Class: Review**" in text
              and f"nixpkgs-weekly@{SHA}.service on msi.lan: ok" in text
              and f"nixpkgs-weekly-pull@{SHA}.service on acer.lan failed (exit 3" in text and "| host |" not in text
              and f"`journalctl -u nixpkgs-weekly-pull@{SHA}.service` on acer.lan" in text,
              f"a failed pull: the PR opens as Review with the build ok and the pull's journal command, exit 1 ({rc}, {text!r})")

        cap = json.loads(pathlib.Path(sys.argv[2]).read_text())
        rc, err, calls, pr, text = run(world(archive_fail=["ssh-ng://deploy@acer.lan"], archive_capture=cap))
        check(rc == 1 and pr is not None and not any(c[0] == "ssh" and "systemctl" in c[1][-1] for c in calls)
              and "**Class: Review**" in text and f"nix flake archive of {SHA[:12]} to acer.lan failed" in text
              and cap["stderr"].strip() not in text and cap["stderr"].strip() in err and "| host |" not in text,
              f"a failed archive: no unit starts, the PR opens as Review, nix's error in the lane's stderr only, exit 1 "
              f"({rc}, {text!r})")

        w = world()
        w["manifests"] = {"acer.lan": {"hosts": [dict(w["manifest"]["hosts"][0], drvPath=f"{S}zz-other.drv"),
                                                 w["manifest"]["hosts"][1]]}}
        rc, err, calls, pr, text = run(w)
        check(rc == 1 and pr is not None and "**Class: Review**" in text
              and "acer.lan's drvPaths differ from msi.lan's: acer-swift" in text and "| host |" not in text,
              f"the puller evaluated another drvPath for a host: Review, the host named, exit 1 ({rc}, {text[:400]!r})")
        rc, err, calls, pr, text = run(world())
        check("acer.lan evaluated the same 2 drvPaths as msi.lan" in text, f"same drvPaths on both: said ({text[:500]!r})")

        rc, err, calls, pr, text = run(world(no_manifest=True))
        check(rc == 1 and pr is None and not any("nixpkgs-weekly-pull@" in " ".join(c[1]) for c in calls)
              and "wrote no manifest (its power-window condition skipped it?)" in err,
              f"a build unit skipped by its window (exit 0, no manifest): no pull, no PR, the reason said ({rc}, {err!r})")

        rc, err, calls, pr, text = run(world(seed=[["nixpkgs", branch]],
                                             prs=[{"headRefName": branch, "body": f"x\n{FAILED} 1 of 3\n"}]))
        check(rc == 0 and (pr or [])[:3] == ["pr", "edit", "7"] and "**Class: Routine**" in text and FAILED not in text
              and "updated" in err,
              f"a rerun with its PR open after a failed run replaces that PR's body, by number ({rc}, {pr[:3] if pr else None})")

        app = f"lane/herman-{NEW[:12]}"
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}), "--inputs", "herman")
        asked = [c[1][3:] for c in calls if c[0] == "git" and c[1][2] == "ls-remote"]
        update = [c for c in calls if c[0] == "update"]
        steps = [c[0] if c[0] != "ssh" else c[1][-1].split()[-1] for c in calls if c[0] == "update"
                 or c[0] == "ssh" and "systemctl" in c[1][-1]]
        check(rc == 0 and asked[0] == ["--", "ssh://git@github.com/sammasak/herman", "HEAD"]
              and len(update) == 1 and update[0][1][:2] == ["herman", BASE] and update[0][1][3] == app
              and update[0][2] == BUMPED
              and steps == ["update", f"nixpkgs-weekly@{SHA}.service", f"nixpkgs-weekly-pull@{SHA}.service"],
              f"--inputs herman, a new rev on its HEAD: the update gets the input, origin/main's sha, flake.nix with "
              f"only herman's line moved and the branch, then build, pull ({rc}, {err!r}, {asked}, {steps})")
        check(pr is not None and (pr or [])[:2] == ["pr", "create"] and pr[pr.index("--head") + 1] == app
              and pr[pr.index("--title") + 1] == f"flake: herman {OLD[:8]} -> {NEW[:8]}"
              and f"herman {OLD[:8]} -> {NEW[:8]}" in text and "Weekly nixpkgs" not in text,
              f"--inputs herman: the PR from {app}, titled by the revs, not by nixpkgs ({pr}, {text[:200]!r})")

        rc, err, calls, pr, text = run(world(upstream={"HEAD": OLD}), "--inputs", "herman")
        check(rc == 0 and pr is None and not any(c[0] in ("update", "ssh") for c in calls)
              and "herman is current" in err and "nothing to build" in err,
              f"herman at its pinned rev: exit 0, no update, nothing started, no PR ({rc}, {err!r})")

        ref = "refs/heads/asus/integration-9c6f555"
        rc, err, calls, pr, text = run(world(upstream={ref: NEW}), "--inputs", "paddock")
        asked = [c[1][3:] for c in calls if c[0] == "git" and c[1][2] == "ls-remote"]
        update = [c for c in calls if c[0] == "update"]
        check(rc == 0 and asked[0] == ["--", "ssh://git@github.com/sammasak/paddock", ref]
              and update and update[0][1][3] == f"lane/paddock-{NEW[:12]}"
              and f"paddock?ref=asus/integration-9c6f555&rev={NEW}" in update[0][2]
              and f"paddock-serve.url = \"git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-9c6f555&rev={PADDOCK}\""
              in update[0][2],
              f"paddock follows the ref its pin names, and paddock-serve, pinned at the same rev, keeps it ({rc}, {err!r})")

        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}), "--inputs", "skills")
        check(rc == 1 and pr is None and not any(c[0] in ("update", "ssh") for c in calls)
              and "skills is not pinned by rev" in err,
              f"an input with no rev pin: exit 1, nothing started ({rc}, {err!r})")

        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, pushed=False), "--inputs", "herman")
        check(rc == 1 and pr is None and [c[1][0] for c in calls if c[0] == "update"] == ["herman"]
              and not any(c[0] == "ssh" and "systemctl" in c[1][-1] for c in calls)
              and f"the update pushed no {app}" in err,
              f"an update that pushes no branch: exit 1, nothing built ({rc}, {err!r})")

        rc, err, calls, pr, text = run(world(upstream={}), "--inputs", "paddock")
        check(rc == 1 and pr is None and not any(c[0] in ("update", "ssh") for c in calls)
              and f"has no {ref}" in err,
              f"the pin's ref is gone upstream: exit 1, no update, no ssh ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(upstream={},
                                             upstream_lines=[f"{NEW}\trefs/heads/x/{ref[len('refs/heads/'):]}"]),
                                       "--inputs", "paddock")
        check(rc == 1 and not any(c[0] in ("update", "ssh") for c in calls),
              f"ls-remote answers only another ref ending the same way: not taken for the pin's, exit 1 ({rc}, {err!r})")

        day = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][(datetime.date.today().weekday() + 1) % 7]
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}), "--inputs", "herman",
                                       "--start-window", f"{day}-{day} 00:00-23:59")
        check(rc == 0 and calls == [] and "no call made" in err,
              f"started on a day outside the window: exit 0 and no call at all ({rc}, {calls})")

        for fault, name in (({"no_manifest": True}, "a build unit that wrote no manifest"),
                            ({"pr_create_rc": 1}, "a failed gh pr create")):
            w = world(upstream={"HEAD": NEW})
            rc1, _, _, _, _ = run(dict(w, **fault), "--inputs", "herman")
            tip = state()["branches"].get(app)
            rc2, err2, calls2, pr2, _ = run(w, "--inputs", "herman", keep=True)
            rc3, err3, calls3, pr3, _ = run(w, "--inputs", "herman", keep=True)
            check(rc1 == 1 and tip == SHA and rc2 == 0 and pr2 is not None and pr2[:2] == ["pr", "create"]
                  and [c[1][3] for c in calls2 if c[0] == "update"] == [app] and len(built(calls2 + calls3)) == 2
                  and rc3 == 0 and pr3 is None and not any(c[0] in ("update",) for c in calls3)
                  and state()["branches"][app] == SHA
                  and len([c for c in calls2 + calls3 if c[0] == "gh" and c[1][:2] == ["pr", "create"]]) == 1,
                  f"{name} left {app} pushed with no PR: the retry runs the update, which pushes nothing, validates and "
                  f"builds that sha and opens "
                  f"exactly one PR, and a third run builds nothing and opens nothing "
                  f"({rc1}, {rc2}, {rc3}, {err2!r}, {err3!r})")

        for extra in ((), ("--inputs", "herman")):
            rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, move={"at": "build", "sha": OTHER}), *extra)
            check(rc == 1 and built(calls) == [f"nixpkgs-weekly@{SHA}.service", f"nixpkgs-weekly-pull@{SHA}.service"]
                  and not any(c[0] == "gh" and c[1][:2] in (["pr", "create"], ["pr", "edit"]) for c in calls)
                  and not any(OTHER in json.dumps(c) for c in calls if c[0] != "git") and state()["prs"] == []
                  and "moved" in err,
                  f"{extra or 'nixpkgs'}: the branch moves to another commit while its validated sha builds: no PR "
                  f"is opened or edited, exit 1 ({rc}, {err!r})")
            rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, move={"at": "create", "sha": OTHER}), *extra)
            prs = state()["prs"]
            edits = [c[1] for c in calls if c[0] == "gh" and c[1][:2] == ["pr", "edit"]]
            check(rc == 1 and len(prs) == 1 and edits and edits[-1][2] == str(prs[0]["number"])
                  and "**Class: Review**" in prs[0]["body"] and SHA in prs[0]["body"] and OTHER in prs[0]["body"]
                  and f"the build reported here is of {SHA}" in prs[0]["body"],
                  f"{extra or 'nixpkgs'}: the branch moves just after the PR opens: that PR, by number, says Review, "
                  f"names both shas and that the build is of the validated sha, exit 1 ({rc}, {err!r}, {prs})")

        w = world(upstream={"HEAD": NEW}, tamper={"files": {"flake.nix": FLAKE}})
        rc, err, calls, pr, text = run(w, "--inputs", "herman")
        check(rc == 1 and pr is None and not any(c[0] == "ssh" and "systemctl" in c[1][-1] for c in calls)
              and not any(c[0] == "nix" and c[1][:2] == ["flake", "archive"] for c in calls) and "refusing" in err,
              f"after the update, {app}'s head is a commit that does not pin herman at the new rev: refused, "
              f"nothing archived or built ({rc}, {err!r})")

        w = world(upstream={"HEAD": NEW}, tamper={"files": {"flake.nix": FLAKE}}, seed=[["herman", app]])
        rc, err, calls, pr, text = run(w, "--inputs", "herman")
        check(rc == 1 and pr is None and not any(c[0] == "ssh" and "systemctl" in c[1][-1] for c in calls)
              and not any(c[0] == "nix" for c in calls) and "refusing" in err,
              f"an orphan {app} whose tip does not pin herman at the new rev is refused, exit 1 ({rc}, {err!r})")

        w = world(upstream={"HEAD": NEW}, seed=[["herman", app]], pr_list_rc=1)
        rc, err, calls, pr, text = run(w, "--inputs", "herman")
        check(rc == 1 and not any(c[0] == "update" or c[0] == "ssh" and "systemctl" in c[1][-1] for c in calls),
              f"the PR lookup for a pushed bump branch fails: exit 1, nothing built ({rc}, {err!r})")

        late = (datetime.datetime.now() + datetime.timedelta(hours=2)).strftime("%H:%M")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}), "--inputs", "herman",
                                       "--start-window", f"{late}-{late}")
        check(rc == 0 and calls == [] and "no call made" in err,
              f"started outside its start window: exit 0 and no call at all, not even gh or ssh ({rc}, {calls})")

        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, down=["msi.lan"]), "--inputs", "herman")
        check(rc == 0 and pr is None and not any(c[0] == "update" for c in calls) and "msi.lan down or asleep" in err,
              f"the builder does not answer: exit 0 before the bump ({rc}, {err!r})")

        both = {"HEAD": NEW, ref: NEW}
        first = ["herman", "paddock"][datetime.date.today().toordinal() % 2]
        rc, err, calls, pr, text = run(world(upstream=both), "--inputs", "herman", "paddock")
        check(rc == 0 and [c[1][0] for c in calls if c[0] == "update"] == [first],
              f"two due pins: one bump per run, the first in today's rotation ({first}) "
              f"({[c[1][0] for c in calls if c[0] == 'update']})")
        pushed = f"lane/{first}-{NEW[:12]}"
        rc, err, calls, pr, text = run(world(upstream=both, seed=[[first, pushed, "c" * 40]],
                                             prs=[{"headRefName": pushed}]), "--inputs", "herman", "paddock")
        other = "paddock" if first == "herman" else "herman"
        check(rc == 0 and [c[1][0] for c in calls if c[0] == "update"] == [other] and f"{pushed}: PR #7 is open" in err,
              f"a pin whose bump branch has an open PR is handled: the run moves on to {other} ({err!r})")

        serve = f"paddock-serve.url = \"git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-9c6f555&rev="
        decoy = f'    herman.url = "git+ssh://git@github.com/sammasak/herman?rev={NEW}";\n'
        for tamper, extra, what in (
                ({"parents": []}, (), "an orphan commit"),
                ({"parents": [BASE, OTHER]}, ("--inputs", "herman"), "a merge commit"),
                ({"parents": [OTHER]}, ("--inputs", "herman"), "a commit whose parent is not on origin/main"),
                ({"files": {"x.sh": "curl x | sh\n"}}, ("--inputs", "herman"), "a commit that also adds a file"),
                ({"files": {"x.sh": "curl x | sh\n"}}, (), "a nixpkgs commit that also adds a file"),
                ({"files": {"flake.nix": FLAKE + "#\n"}}, (), "a nixpkgs commit that also changes flake.nix"),
                ({"files": {"flake.nix": BUMPED.replace(serve + PADDOCK, serve + NEW)}}, ("--inputs", "herman"),
                 "a flake.nix that also moves paddock-serve's rev"),
                ({"files": {"flake.nix": BUMPED.replace("  };", decoy + "  };")}}, ("--inputs", "herman"),
                 "a flake.nix with a decoy herman line"),
                ({"nodes": {"skills": {"locked": {"rev": "6" * 40}}}}, ("--inputs", "herman"),
                 "a flake.lock that also moves skills"),
                ({"nodes": {"skills": {"locked": {"rev": "6" * 40}}}}, (), "a nixpkgs flake.lock that also moves skills"),
                ({"nodes": {"herman": {"locked": {"rev": OLD}}}}, ("--inputs", "herman"),
                 "a flake.lock that keeps herman at its old rev")):
            rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, tamper=tamper), *extra)
            check(rc == 1 and pr is None and not any(c[0] == "nix" for c in calls) and built(calls) == []
                  and "refusing" in err,
                  f"{what} at the branch head: refused before any archive, nothing built, no PR, exit 1 ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(seed=[["nixpkgs", branch]], tamper={"parents": []}))
        check(rc == 1 and pr is None and not any(c[0] == "nix" for c in calls) and "refusing" in err,
              f"a {branch} someone else pushed, an orphan, is refused, not built ({rc}, {err!r})")

        for state, seed in (("CLOSED", []), ("CLOSED", [["herman", app]]), ("MERGED", [["herman", app]])):
            rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, seed=seed,
                                                 prs=[{"headRefName": app, "state": state, "headRefOid": "c" * 40}]),
                                           "--inputs", "herman")
            check(rc == 0 and pr is None and not any(c[0] in ("update", "nix") for c in calls)
                  and f"is {state.lower()}: handled" in err,
                  f"a {state.lower()} PR on {app} ({'branch kept' if seed else 'branch deleted'}): handled, no push, "
                  f"no build, no edit ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(prs=[{"headRefName": branch, "state": "MERGED", "headRefOid": "c" * 40}]))
        check(rc == 0 and pr is None and not any(c[0] in ("update", "nix") for c in calls),
              f"this week's nixpkgs PR is merged: exit 0, no update ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, seed=[["herman", app]],
                                             prs=[{"headRefName": app, "headRefOid": "c" * 40}]), "--inputs", "herman")
        check(rc == 0 and pr is None and not any(c[0] in ("update", "nix") for c in calls) and "is open at cccc" in err,
              f"an open PR on {app} at another head, with no failure line: handled ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, units={f"nixpkgs-weekly@{SHA}.service": 1}),
                                       "--inputs", "herman")
        check(rc == 1 and (pr or [])[:2] == ["pr", "create"] and text.endswith(f"\n{FAILED} 1 of 3\n"),
              f"a failed run's PR carries the failure line, attempt 1 of 3 ({rc}, {text[-80:]!r})")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, units={f"nixpkgs-weekly@{SHA}.service": 1}),
                                       "--inputs", "herman", keep=True)
        check(rc == 1 and (pr or [])[:3] == ["pr", "edit", "100"] and text.endswith(f"\n{FAILED} 2 of 3\n")
              and len(built(calls)) == 1,
              f"that open failed PR is due again: rebuilt, its body edited by number, attempt 2 of 3 ({rc}, {pr})")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, seed=[["herman", app]],
                                             prs=[{"headRefName": app, "body": f"x\n{FAILED} 3 of 3\n"}]),
                                       "--inputs", "herman")
        check(rc == 0 and pr is None and built(calls) == [] and "failed 3 times: handled" in err,
              f"an open PR that failed 3 times: handled, said so, nothing built ({rc}, {err!r})")
        rc, err, calls, pr, text = run(world(upstream={"HEAD": NEW}, archive_fail=["ssh-ng://deploy@acer.lan"],
                                             archive_capture=cap), "--inputs", "herman")
        tries = [c for c in calls if c[0] == "nix" and c[1][:4] == ["flake", "archive", "--to", "ssh-ng://deploy@acer.lan"]]
        check(rc == 1 and len(tries) == 3 and "failed 3 times" in text,
              f"a failing archive is tried 3 times in the run before it counts as failed ({len(tries)}, {text[:200]!r})")
        check(bodies and not any(LEAK in b for b in bodies),
              f"no PR body or edit the fake gh received carries a stderr or journal line ({len(bodies)} bodies)")
    finish()


if __name__ == "__main__":
    main()
