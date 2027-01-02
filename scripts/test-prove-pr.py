#!/usr/bin/env python3
import copy
import fcntl
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "prove-pr.py"
FAILED: list[str] = []
spec = importlib.util.spec_from_file_location("factory_pick", SCRIPT.parent.parent / "pkgs/factory-pick/factory_pick.py")
pick = sys.modules["factory_pick"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pick)
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
FAKE = "exec python3 -I \"$HOME/../nixfake.py\""
HOSTS_SH = (f"case \"$*\" in *builtins.elem*) echo \"$*\" >> \"$HOME/../absent-runs\"; "
            f"cat \"$HOME/../check-absent\" 2>/dev/null || echo '[]'; exit 0;; *deepSeq*) {FAKE} eval \"$@\";; build*'.drv^*'*) {FAKE} build \"$@\";; "
            "*\"nixosConfigurations --apply builtins.attrNames\"*) echo '[\"a\"]'; exit 0;; "
            "*toplevel.drvPath*) echo /nix/store/a.drv; exit 0;; esac\n")
NIXFAKE = """import fcntl, json, os, re, sys, time
from pathlib import Path
t, mode = Path(os.environ["HOME"]).parent, sys.argv[1]
args = sys.argv[2:] if mode == "store" else sys.argv[3:]
def names(f):
    return (t / f).read_text().split() if (t / f).exists() else []
fd = os.open(t / "heavy.lock", os.O_RDONLY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    held = "free"
except BlockingIOError:
    held = "locked"
os.close(fd)
with open(t / "store-runs", "a") as f:
    f.write(" ".join([mode, held, *args]) + "\\n")
if mode == "eval":
    asked = re.findall(r'"([^"]+)" = t [cp]\\.', args[-1])
    with open(t / "eval-bounds", "a") as f:
        f.write(Path(f"/proc/{os.getppid()}/cmdline").read_text().split("\\0")[3] + "\\n")
    for knob, rc in (("outputs-fail", 6), ("outputs-timeout", 124)):
        if (t / knob).exists() and (not names(knob) or set(names(knob)) & set(asked)):
            print("outboom", file=sys.stderr)
            sys.exit(rc)
    print(json.dumps({n: None if n in names("outputs-null") else {
        "drvPath": f"/nix/store/{n.replace(':', '-')}.drv", "out": f"/nix/store/{n.replace(':', '-')}-out"}
        for n in asked}))
elif mode == "build":
    if (t / "build-hang").exists():
        (t / "nix-build-pid").write_text(str(os.getpid()))
        (t / "nix-build-bound").write_text(Path(f"/proc/{os.getppid()}/cmdline").read_text().split("\\0")[3])
        time.sleep(30)
    if (t / "build-fail").exists():
        print("\\n".join(f"build line {i}" for i in range(1, 41)))
        sys.exit(7)
    made = [a[:-len(".drv^*")] + "-out" for a in args if a.endswith(".drv^*")
            and a[len("/nix/store/"):-len(".drv^*")] not in names("build-broken")]
    with open(t / "store-built", "a") as f:
        f.write("".join(m + "\\n" for m in made))
    sys.exit(1 if len(made) < len([a for a in args if a.endswith(".drv^*")]) else 0)
else:
    if (t / ("store-fail-post" if (t / "store-built").exists() else "store-fail-pre")).exists():
        sys.exit(1)
    have = {f"/nix/store/{n}-out" for n in names("store-valid")} | set(names("store-built"))
    print("\\n".join(a for a in args if a.startswith("/nix/store/") and a not in have))
"""


def unmerged(out: str) -> list[str]:
    lines = out.splitlines()
    at = next((i for i, ln in enumerate(lines) if ln == "merge comment:"), None)
    end = next((i for i, ln in enumerate(lines) if ln.startswith("merge: ")), None)
    return lines if at is None or end is None else lines[:at] + lines[end + 1:]


def check(name: str, got: object, want: object) -> None:
    if got == want:
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          env=GIT_ENV, capture_output=True, text=True).stdout.strip()


def commit(src: Path, files: dict[str, str | None], msg: str) -> str:
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            (src / name).unlink()
        else:
            (src / name).write_text(text)
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", msg)
    return git(src, "rev-parse", "HEAD")


def remote(tmp: Path, name: str, base: dict[str, str], prs: dict[int, dict[str, str | None]]) -> tuple[Path, dict[int, str]]:
    """A bare repo with main holding base and refs/pull/N/head for each PR, each one commit on main."""
    src, bare = tmp / f"{name}-src", tmp / f"{name}.git"
    git(tmp, "init", "-q", "-b", "main", str(src))
    main = commit(src, base, "main")
    git(tmp, "init", "-q", "--bare", "-b", "main", str(bare))
    git(src, "push", "-q", str(bare), "main")
    heads = {}
    for n, files in prs.items():
        git(src, "checkout", "-q", "--detach", main)
        heads[n] = commit(src, files, f"pr {n}")
        git(src, "push", "-q", str(bare), f"HEAD:refs/pull/{n}/head")
    return bare, heads


def argv_env(tmp: Path, repo: str, bare: Path, prs: list[int], checks: list[str]) -> tuple[list[str], dict[str, str]]:
    argv = [sys.executable, "-I", str(SCRIPT), "--remote", str(bare), "--workdir", str(tmp / "work"),
            "--lock", str(tmp / "heavy.lock"), "--proof-lock", str(tmp / "proof.lock"),
            *(a for c in checks for a in ("--check", c)), repo, *map(str, prs)]
    return argv, {**GIT_ENV, "HOME": str(tmp / "home"), "PATH": f"{tmp / 'bin'}:{GIT_ENV['PATH']}"}


def prove(tmp: Path, repo: str, bare: Path, prs: list[int], checks: list[str],
          extra: tuple[str, ...] = (), path: str = "", keep: bool = False,
          green: bool = False) -> subprocess.CompletedProcess[str]:
    argv, env = argv_env(tmp, repo, bare, prs, checks)
    if not keep:
        (tmp / "home" / ".cache" / "prove-pr" / "main-toplevels.json").unlink(missing_ok=True)
    if not green:
        (tmp / "home" / ".cache" / "prove-pr" / "green-trees.json").unlink(missing_ok=True)
    argv[3:3] = extra
    (tmp / "store-built").unlink(missing_ok=True)
    env["PATH"] = path or env["PATH"]
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         start_new_session=True)
    out, err = wait_group(p, 60)
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def wait_group(p: subprocess.Popen[str], timeout: float) -> tuple[str, str]:
    """Wait for p, and on timeout kill its whole session so no child is left holding a lock."""
    try:
        return p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        return p.communicate()


def refs(bare: Path) -> str:
    return git(bare, "for-each-ref", "--format=%(objectname) %(refname)")


with tempfile.TemporaryDirectory() as t:
    tmp = Path(t)
    (tmp / "heavy.lock").touch()
    (tmp / "heavy.lock").chmod(0o444)
    (tmp / "proof.lock").touch()
    (tmp / "proof.lock").chmod(0o444)
    (tmp / "bin").mkdir()
    (tmp / "bin" / "devenv").write_text(f"#!/bin/sh\necho \"$*\" >> {tmp / 'devenv-runs'}\n")
    (tmp / "bin" / "devenv").chmod(0o755)
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}exit 0\n")
    (tmp / "bin" / "nix").chmod(0o755)
    (tmp / "home").mkdir()
    (tmp / "nixfake.py").write_text(NIXFAKE)
    (tmp / "bin" / "nix-store").write_text(f"#!/bin/sh\n{FAKE} store \"$@\"\n")
    (tmp / "bin" / "nix-store").chmod(0o755)
    store_runs = tmp / "store-runs"
    gh_runs, gh_fail = tmp / "gh-runs", tmp / "gh-fail"
    gh_body = tmp / "gh-body"
    gh_state = tmp / "gh-state"
    gh_stat = tmp / "gh-statuses"
    grades = tmp / "grades"
    (tmp / "bin" / "gh").write_text(f"#!/bin/sh\ncase \"$*\" in *\"/comments --jq\"*) n=${{3%/comments}}; n=${{n##*/}}; "
                                    f"echo \"$n\" >> {grades}-reads; [ -e {grades}-fail ] && exit 1; "
                                    f"if [ -e {grades}-$n ]; then cat {grades}-$n; else printf '\"Grade: 9/10 (head %s)"
                                    f"\\\\nEvidence: t -> ok\"\\n' \"$(git rev-parse -q --verify refs/prove/$n)\"; fi; exit 0;; "
                                    f"*/commits/*/statuses) h=${{2%/statuses}}; h=${{h##*/}}; echo \"$h\" >> {gh_stat}-reads; "
                                    f"[ -e {gh_stat}-fail ] && exit 1; cat {gh_stat}-$h 2>/dev/null || echo '[]'; exit 0;; "
                                    f"*\"--jq .state\"*) n=${{2##*/}}; "
                                    f"echo \"$n\" >> {gh_state}-reads; [ -e {gh_state}-fail ] && exit 1; "
                                    f"cat {gh_state}-$n 2>/dev/null || echo open; exit 0;; "
                                    f"*\"--jq .body\"*) [ -e {gh_body}-fail ] && exit 1; if [ -e {gh_body}-later ]; then "
                                    f"[ -e {gh_body}-read ] && exit 1; touch {gh_body}-read; fi; "
                                    f"cat {gh_body} 2>/dev/null; exit 0;; esac\n"
                                    f"echo \"$*\" >> {gh_runs}\n[ -e {gh_fail} ] && echo gh-denied >&2 && exit 1\nexit 0\n")
    (tmp / "bin" / "gh").chmod(0o755)
    bare, heads = remote(tmp, "stack", {"base": "x\n"}, {11: {"a": "1\n"}, 12: {"b": "2\n"}, 13: {"c": "3\n"}})
    before = refs(bare)
    runs = tmp / "runs"
    p = prove(tmp, "stack", bare, [11, 12, 13], [f"cat a b c base >> {runs}", "exit 3"])
    out = p.stdout
    check("three PRs stack: a failing check exits 1", p.returncode, 1)
    main12 = re.search(r"^main=([0-9a-f]{12})", out, re.M)
    check("a stack posts no status", (gh_runs.exists(), "status: none posted" in out), (False, True))
    check("the last line names rc, main and seconds", re.fullmatch(
        rf"prove-pr: rc=1 main={main12 and main12.group(1)} seconds=\d+ prs=3 batch=0 hosts_evaluated=0 "
        r"hosts_reused=0 built=0 tree_reused=0", out.splitlines()[-1]) is not None, True)
    check("main printed", re.search(r"^main=([0-9a-f]{40})$", out, re.M) is not None, True)
    for n, h in heads.items():
        check(f"#{n} head printed", re.search(rf"^#{n} head={h} merge=[0-9a-f]{{40}} tree=[0-9a-f]{{40}}$", out,
                                              re.M) is not None, True)
    check("the check ran once on the stacked tree", runs.read_text() if runs.exists() else None, "1\n2\n3\nx\n")
    check("each check's rc printed", (f"[cat a b c base >> {runs}] rc=0" in out, "[exit 3] rc=3" in out),
          (True, True))
    check("the clone is deleted", list((tmp / "work").iterdir()), [])
    check("nothing pushed", refs(bare), before)

    bare, _ = remote(tmp, "clash", {"f": "x\n"}, {21: {"f": "a\n"}, 22: {"f": "b\n"}})
    p = prove(tmp, "clash", bare, [21, 22], [f"touch {tmp / 'ran'}"])
    check("a conflicting pair exits 8", p.returncode, 8)
    check("the conflict names the PR", "conflict: #22" in p.stdout + p.stderr, True)
    check("no check runs after a conflict", (tmp / "ran").exists(), False)
    check("the clone is deleted after a conflict", list((tmp / "work").iterdir()), [])

    def posted() -> list[tuple[str, str]]:
        lines = gh_runs.read_text().splitlines() if gh_runs.exists() else []
        return [(m.group(1), m.group(2)) for ln in lines
                if (m := re.search(r"statuses/([0-9a-f]{40}) -f state=(\w+) -f context=prove/pr-plus-main", ln))]

    bare, heads = remote(tmp, "batch", {"f": "x\n"}, {41: {"a": "1\n"}, 42: {"bad": "1\n"}, 43: {"c": "1\n"},
                                                   44: {"a": "2\n"}})
    before, runs = refs(bare), tmp / "batch-runs"
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "batch", bare, [41, 42, 43, 44], [f"echo run >> {runs}", "test ! -e bad"], ("--batch",))
    check("batch: a failing member exits 1", p.returncode, 1)
    check("batch: a member conflicting with the stack before it is set aside and named",
          ("conflict: #44" in p.stdout, "set aside: #44, proved alone after the stack" in p.stdout), (True, True))
    check("batch: a failing stack is bisected to the failing member, each other member posted success, the set-aside "
          "member proved alone last", posted(), [(heads[41], "success"), (heads[42], "failure"),
                                                 (heads[43], "success"), (heads[44], "success")])
    check("batch: the stack, each half, the failing half's halves and the set-aside member each ran once",
          runs.read_text().count("run") if runs.exists() else None, 6)
    check("batch: each status names its part's member count",
          re.findall(r" batch=(\d+)$", gh_runs.read_text(), re.M) if gh_runs.exists() else None, ["1", "1", "1", "1"])
    check("batch: nothing pushed, the clone deleted", (refs(bare), list((tmp / "work").iterdir())), (before, []))
    check("batch: the last line names rc", p.stdout.splitlines()[-1].startswith("prove-pr: rc=1 "), True)

    bare, heads = remote(tmp, "shut", {"f": "x\n"}, {61: {"a": "1\n"}, 62: {"b": "1\n"}})
    gh_runs.unlink(missing_ok=True)
    Path(f"{gh_state}-61").write_text("closed\n")
    ran = tmp / "shut-ran"
    p = prove(tmp, "shut", bare, [61], [f"touch {ran}"])
    check("a PR that is not open exits 3 at once: named, no clone, no check, no status",
          (p.returncode, "prove-pr: #61 is closed, not open: not proved, no status" in p.stdout, ran.exists(),
           (tmp / "work").exists() and any((tmp / "work").iterdir()), gh_runs.exists(), "main=" in p.stdout),
          (3, True, False, False, False, False))
    p = prove(tmp, "shut", bare, [61, 62], [f"touch {ran}"], ("--batch",))
    check("batch: a member that is not open is left out and the rest proved, its status alone posted",
          (p.returncode, "#61 is closed" in p.stdout, "batch: proving #62" in p.stdout, ran.exists(),
           [h for h, _ in posted()]), (0, True, True, True, [heads[62]]))
    Path(f"{gh_state}-62").write_text("closed\n")
    ran.unlink()
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "shut", bare, [61, 62], [f"touch {ran}"], ("--batch",))
    check("batch: no member open exits 3, no check, no status", (p.returncode, ran.exists(), gh_runs.exists()),
          (3, False, False))
    Path(f"{gh_state}-fail").touch()
    p = prove(tmp, "shut", bare, [61], [f"touch {ran}"])
    Path(f"{gh_state}-fail").unlink()
    check("an unread state is said and the PR proved as an open one",
          (p.returncode, "#61's state is unread, proved as an open PR" in p.stderr, ran.exists(),
           [h for h, _ in posted()]), (0, True, True, [heads[61]]))
    Path(f"{gh_state}-62").unlink()
    ran.unlink()
    p = prove(tmp, "shut", bare, [62, 61], [f"touch {ran}"])
    check("a stack without --batch with one PR not open exits 3, proving none",
          (p.returncode, "#61 is closed" in p.stdout, ran.exists()), (3, True, False))
    Path(f"{gh_state}-61").unlink()
    gh_runs.unlink(missing_ok=True)
    pidfile = tmp / "sleeper"
    argv, env = argv_env(tmp, "shut", bare, [61], [f"echo $$ > {pidfile}; exec sleep 120"])
    q = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         start_new_session=True)
    end = time.monotonic() + 30
    while not (pidfile.exists() and pidfile.read_text().strip()) and time.monotonic() < end and q.poll() is None:
        time.sleep(0.2)
    sleeper = int(pidfile.read_text()) if pidfile.exists() and pidfile.read_text().strip() else 0
    os.killpg(q.pid, signal.SIGINT)
    out, _ = wait_group(q, 20)

    def alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"

    end = time.monotonic() + 5
    while sleeper and alive(sleeper) and time.monotonic() < end:
        time.sleep(0.2)
    check("ctrl+c to the proof's group ends it with 130 and SIGTERM reaches the check inside its own timeout group: "
          "no check left running, the clone deleted, no status",
          (bool(sleeper), q.returncode, "prove-pr: interrupted" in out, sleeper and alive(sleeper),
           list((tmp / "work").iterdir()), gh_runs.exists()), (True, 130, True, False, [], False))

    bare, heads = remote(tmp, "batchok", {"f": "x\n"}, {51: {"a": "1\n"}, 52: {"b": "1\n"}, 53: {"f": "y\n"},
                                                       54: {"f": "z\n"}})
    runs.unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "batchok", bare, [51, 52], [f"echo run >> {runs}"], ("--batch",))
    descs = re.findall(r"description=(\S+ \S+)", gh_runs.read_text()) if gh_runs.exists() else []
    check("batch: a passing stack runs its checks once and posts success on every member, one tree",
          (p.returncode, runs.read_text().count("run") if runs.exists() else None, posted(),
           len(descs), len(set(descs))), (0, 1, [(heads[51], "success"), (heads[52], "success")], 2, 1))
    check("batch: a stack's status ends batch=<members>",
          re.findall(r" batch=(\d+)$", gh_runs.read_text(), re.M) if gh_runs.exists() else None, ["2", "2"])
    gh_runs.unlink(missing_ok=True)
    git(bare, "update-ref", "refs/heads/main", heads[54])
    p = prove(tmp, "batchok", bare, [51, 53], ["true"], ("--batch",))
    check("batch: a member conflicting with main is dropped, the rest posted, exit 8",
          (p.returncode, posted(), "dropped: #53 conflicts with main" in p.stdout), (8, [(heads[51], "success")], True))
    for extra, what in ((("--batch", "--carry", "a" * 12), "with --carry"), (("--batch", "--pin"), "with --pin")):
        p = prove(tmp, "batchok", bare, [51], ["true"], extra)
        check(f"batch: {what} is bad usage", (p.returncode, "--batch takes" in p.stderr), (2, True))
    p = prove(tmp, "batchok", bare, [51, 51], ["true"], ("--batch",))
    check("batch: a repeated PR is bad usage", p.returncode, 2)
    runs.unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "batchok", bare, [51, 52], [f"echo run >> {runs}; sleep 20"], ("--batch", "--total", "2"))
    check("batch: a stack past --total is not split, each member posted failure naming the timeout, exit 1 (#2501)",
          (p.returncode, runs.read_text().count("run") if runs.exists() else None, posted(),
           re.findall(r"description=(TIMEOUT total=2s) main=", gh_runs.read_text()) if gh_runs.exists() else None),
          (1, 1, [(heads[51], "failure"), (heads[52], "failure")], ["TIMEOUT total=2s"] * 2))

    bare, heads = remote(tmp, "parts", {"f": "x\n"}, {n: {f"p{n}": "1\n", **({"slow": "1\n"} if n == 61 else {})}
                                                    for n in range(61, 67)})
    runs.unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "parts", bare, list(range(61, 67)),
              [f"echo run >> {runs}; if [ -e slow ]; then sleep 20; fi"], ("--batch", "--total", "2"))
    check("batch: parts of at most 4, each with its own deadline: a part past it is posted TIMEOUT, never split, and the "
          "next part still proves and passes (#2532)",
          (p.returncode, "split in two" in p.stdout, re.findall(r"^batch: proving (.+)$", p.stdout, re.M),
           runs.read_text().count("run") if runs.exists() else None, posted(),
           re.findall(r"description=(TIMEOUT total=2s )?main=.* batch=(\d+)$", gh_runs.read_text(), re.M)
           if gh_runs.exists() else None),
          (1, False, ["#61 #62 #63 #64", "#65 #66"], 2,
           [(heads[n], "failure" if n < 65 else "success") for n in range(61, 67)],
           [("TIMEOUT total=2s ", "4")] * 4 + [("", "2")] * 2))
    main12 = git(bare, "rev-parse", "main")[:12]
    Path(f"{gh_stat}-{heads[62]}").write_text(json.dumps([
        {"context": "other", "state": "failure", "description": "x"},
        {"context": "prove/pr-plus-main", "state": "success", "description": f"main={main12} tree=abc 5s hosts=1/1"},
        {"context": "prove/pr-plus-main", "state": "failure", "description": f"main={main12} tree=abc 5s"}]))
    Path(f"{gh_stat}-{heads[63]}").write_text(json.dumps([
        {"context": "prove/pr-plus-main", "state": "success", "description": "main=000000000000 tree=abc 5s"}]))
    Path(f"{gh_stat}-{heads[64]}").write_text("not json\n")
    Path(f"{gh_stat}-reads").unlink(missing_ok=True)
    runs.unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "parts", bare, [61, 62, 63, 64], [f"echo run >> {runs}; if [ -e slow ]; then sleep 20; fi"],
              ("--batch", "--total", "2"))
    check("batch: a timed out part keeps a member's success on the same main, overwrites one on an older main, and "
          "posts TIMEOUT where the read found none or failed (#2689)",
          (p.returncode, posted(), f"status prove/pr-plus-main kept green on {heads[62][:12]}: a timeout does not "
           f"replace a success on main {main12}" in p.stdout,
           sorted(Path(f"{gh_stat}-reads").read_text().split()) if Path(f"{gh_stat}-reads").exists() else None),
          (1, [(heads[n], "failure") for n in (61, 63, 64)], True, sorted(heads[n] for n in (61, 62, 63, 64))))
    Path(f"{gh_stat}-fail").touch()
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "parts", bare, [61, 62], [f"echo run >> {runs}; if [ -e slow ]; then sleep 20; fi"],
              ("--batch", "--total", "2"))
    Path(f"{gh_stat}-fail").unlink()
    Path(f"{gh_stat}-reads").unlink(missing_ok=True)
    check("batch: a failed status read posts the TIMEOUT as before (#2689)",
          (p.returncode, posted(), "kept green" in p.stdout), (1, [(heads[61], "failure"), (heads[62], "failure")], False))
    bound = tmp / "part-bound"
    for prs, total, low, high in (([62, 63, 64, 65], 7200, 2600, 2700), ([62], 7200, 1250, 1350),
                                  ([62, 63, 64, 65], 2000, 1900, 2000)):
        bound.unlink(missing_ok=True)
        p = prove(tmp, "parts", bare, prs, [f"tr '\\0' ' ' < /proc/$PPID/cmdline >> {bound}"],
                  ("--batch", "--total", str(total)))
        left = bound.read_text().split() if bound.exists() else []
        check(f"batch: a part of {len(prs)} with --total {total} gets a deadline of at most {high} s (#2532, #2689)",
              (p.returncode, left[:3], low < int(left[3]) <= high if len(left) > 3 and left[3].isdigit() else left),
              (0, ["timeout", "-k", "30"], True))

    green_state = tmp / "home" / ".cache" / "prove-pr" / "green-trees.json"
    green_nix = tmp / "green-nix"
    nix_before = (tmp / "bin" / "nix").read_text()
    devenv_before = (tmp / "bin" / "devenv").read_text()
    (tmp / "bin" / "nix").write_text(
        f"#!/bin/sh\necho \"$*\" >> {green_nix}\ncase \"$*\" in *\"c: c.drvPath\"*) echo '{{}}'; exit 0;; "
        "*definitionsWithLocations*) echo '[]'; exit 0;; *\"nixosConfigurations --apply builtins.attrNames\"*) "
        f"[ -e {tmp / 'hosts-bad'} ] && echo '{{}}' && exit 0;; esac\n{HOSTS_SH}exit 0\n")
    green_base = {"scripts/lint_ratchet.py": f"import os, time\nos.path.exists({str(tmp / 'ratchet-slow')!r}) and "
                                             "time.sleep(3)\nprint('glue')\n",
                  "scripts/lint-marker-grammar.py": f"import os, sys\nsys.exit(os.path.exists({str(tmp / 'lint-red')!r}))\n"}
    gbare, gheads = remote(tmp, "green", green_base, {71: {"ga": "1\n"}, 72: {"gb": "1\n"}, 73: {"gc": "1\n"},
                                                      77: {"flake.lock": "{}\n"}})
    gsrc, m0 = tmp / "green-src", git(gbare, "rev-parse", "main")

    def green_run(prs: list[int], extra: tuple[str, ...] = (), keep: bool = True,
                  at: Path = gbare) -> tuple[subprocess.CompletedProcess[str], bool]:
        green_nix.unlink(missing_ok=True)
        gh_runs.unlink(missing_ok=True)
        q = prove(tmp, "nixos-config", at, prs, [], extra, green=keep)
        return q, green_nix.exists()

    def green_read() -> object:
        return json.loads(green_state.read_text()) if green_state.is_file() else None

    p, _ = green_run([71, 72], ("--batch",), keep=False)
    tree = re.findall(r"^#72 head=\S+ merge=\S+ tree=([0-9a-f]{40})$", p.stdout, re.M)
    tree = tree[0] if tree else ""
    check("a passing batch records its stack's tree sha with main, hosts and counts in green-trees.json (#2689)",
          (p.returncode, green_read()), (0, {tree: {"main": m0, "hosts": [1, 1, []], "counts": [0, 0]}}))
    git(gsrc, "checkout", "-q", "--detach", m0)
    m1 = commit(gsrc, {"ga": "1\n"}, "squash of 71")
    git(gsrc, "push", "-q", str(gbare), "HEAD:main")
    p, ran = green_run([72])
    desc = gh_runs.read_text().split("description=", 1)[1].rstrip("\n") if gh_runs.exists() else ""
    check("a proof on a newer main whose stack has the recorded tree runs no nix and posts success from= that main (#2689)",
          (p.returncode, ran, f"tree {tree[:12]} already proved green on main {m0[:12]}: no check run" in p.stdout,
           "state=success" in (gh_runs.read_text() if gh_runs.exists() else ""),
           re.fullmatch(rf"main={m1[:12]} from={m0[:12]} tree={tree[:12]} \d+s hosts=1/1 live=ok:e3b0c442", desc)
           is not None, bool(pick.PROOF.fullmatch(desc)), p.stdout.splitlines()[-1].endswith(" tree_reused=1"),
           "merge: git fetch" in p.stdout, "stage-floor: 1" in p.stdout.splitlines()),
          (0, False, True, True, True, True, True, True, True))
    p, ran = green_run([73])
    check("a tree not recorded is proved in full and recorded beside the first (#2689)",
          (p.returncode, ran, "already proved green" in p.stdout, p.stdout.splitlines()[-1].endswith(" tree_reused=0"),
           len(green_read() or {}), tree in (green_read() or {})), (0, True, False, True, 2, True))
    rec = green_read()
    assert isinstance(rec, dict)
    rec[tree] = {**rec.get(tree, {}), "main": gheads[72]}
    green_state.write_text(json.dumps(rec))
    p, ran = green_run([72])
    check("a recorded main that is no ancestor of origin/main is proved in full (#2689)",
          (p.returncode, ran, "proved again: its main is no ancestor of origin/main" in p.stdout,
           (green_read() or {}).get(tree, {}).get("main")), (0, True, True, m1))
    for what, body in (("a malformed record", "{not json"),
                       ("a record whose main is no sha", json.dumps({tree: {"main": "zz", "hosts": [1, 1, []],
                                                                            "counts": [0, 0]}})),
                       ("a record whose hosts are no triple", json.dumps({tree: {"main": m1, "hosts": [1, 1],
                                                                                 "counts": [0, 0]}}))):
        green_state.write_text(body)
        p, ran = green_run([72])
        check(f"{what} is proved in full, never a pass from the record (#2689)",
              (p.returncode, ran, "already proved green" in p.stdout), (0, True, False))
    green_state.unlink()
    green_state.mkdir()
    p, ran = green_run([72])
    green_state.rmdir()
    check("an unreadable record is proved in full and the proof still passes (#2689)",
          (p.returncode, ran, "already proved green" in p.stdout, "green tree not recorded" in p.stdout),
          (0, True, False, True))
    p, _ = green_run([72], keep=False)
    (tmp / "lint-red").touch()
    p, ran = green_run([72])
    check("a push lint that fails on the new main is a miss, proved in full and failed (#2689)",
          (p.returncode, ran, "proved again: a push lint failed" in p.stdout), (1, True, True))
    p, ran = green_run([72], keep=False)
    (tmp / "lint-red").unlink()
    check("a failed proof records no green tree (#2689)", (p.returncode, green_state.exists()), (1, False))
    (tmp / "hosts-bad").touch()
    p, _ = green_run([72], keep=False)
    (tmp / "hosts-bad").unlink()
    check("an UNKNOWN proof records no green tree (#2689)",
          (p.returncode, "verdict: UNKNOWN" in p.stdout, green_state.exists()), (0, True, False))
    (tmp / "ratchet-slow").touch()
    p, _ = green_run([72], ("--total", "2"), keep=False)
    (tmp / "ratchet-slow").unlink()
    check("a TIMEOUT proof records no green tree (#2689)",
          ("TIMEOUT total=2s" in (gh_runs.read_text() if gh_runs.exists() else ""), green_state.exists()),
          (True, False))
    (tmp / "bin" / "devenv").write_text("#!/bin/sh\ncase \"$*\" in *push-eval*) exit 1;; esac\n")
    p, _ = green_run([77], ("--batch",), keep=False)
    check("a part whose member lost its push-eval records no green tree (#2689)",
          (p.returncode, "push-eval UNKNOWN for #77" in p.stdout, green_state.exists()), (0, True, False))
    (tmp / "bin" / "devenv").write_text(devenv_before)
    rbare, rheads = remote(tmp, "green-rev", {**green_base, "f": "0\n"}, {76: {"f": "1\n", "g": "1\n"}})
    rsrc, rm = tmp / "green-rev-src", git(rbare, "rev-parse", "main")
    git(rsrc, "checkout", "-q", "--detach", rm)
    r0 = commit(rsrc, {"f": "1\n"}, "main takes f")
    git(rsrc, "push", "-q", str(rbare), "HEAD:main")
    p, _ = green_run([76], keep=False, at=rbare)
    rtree = re.findall(r"^#76 head=\S+ merge=\S+ tree=([0-9a-f]{40})$", p.stdout, re.M)
    rkeys = [(t, e.get("main")) for t, e in (green_read() or {}).items()] if isinstance(green_read(), dict) else None
    commit(rsrc, {"f": "0\n"}, "main reverts f")
    git(rsrc, "push", "-q", str(rbare), "HEAD:main")
    p, ran = green_run([76], at=rbare)
    check("the same tree on a main whose diff names a path the recorded diff does not is proved in full (#2689)",
          (rkeys == [(t, r0) for t in rtree], p.returncode, ran,
           "proved again: origin/main's diff names a path the recorded diff does not" in p.stdout,
           re.findall(r"^#76 head=\S+ merge=\S+ tree=([0-9a-f]{40})$", p.stdout, re.M) == rtree, len(rtree)),
          (True, 0, True, True, True, 1))
    (tmp / "bin" / "nix").write_text(nix_before)
    green_state.unlink(missing_ok=True)

    bare, _ = remote(tmp, "nixos-config", {"scripts/lint_ratchet.py": "import sys\nprint('glue', sys.argv[1:])\n"},
                     {31: {"g": "1\n"}})
    p = prove(tmp, "nixos-config", bare, [31], ["true"])
    check("nixos-config runs the glue ratchet", ("glue ['glue']" in p.stdout, "ratchet rc=0" in p.stdout, p.returncode),
          (True, True, 0))
    check("a single proof of a PR that changes only a module file runs no push-eval and says so",
          ("[devenv tasks run nixos:push-eval]" in p.stdout, (tmp / "devenv-runs").exists(),
           "single: push-eval skipped, no PR changes flake.nix or flake.lock" in p.stdout), (False, False, True))
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [31], [])
    tree12 = re.findall(r"tree=([0-9a-f]{12})", p.stdout)
    check("one PR's status names main, its tree, seconds and the hosts evaluated", [re.sub(r" \d+s ", " Ns ", r) for r in
          gh_runs.read_text().splitlines()], [f"api --silent repos/sammasak/nixos-config/statuses/"
          f"{git(bare, 'rev-parse', 'refs/pull/31/head')} -f state=success -f context=prove/pr-plus-main -f description="
          f"main={git(bare, 'rev-parse', 'main')[:12]} tree={tree12[-1] if tree12 else None} Ns hosts=1/1 live=ok:e3b0c442"])
    check("nixos-config needs no --check", p.returncode, 0)
    check("a single proof that skips push-eval posts a status the picker's PROOF reads",
          bool(pick.PROOF.fullmatch(gh_runs.read_text().split("description=", 1)[1].rstrip("\n"))), True)
    slow, _ = remote(tmp, "slow-ratchet", {"scripts/lint_ratchet.py": "import time\ntime.sleep(3)\nprint('glue')\n"},
                     {31: {"g": "1\n"}})
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", slow, [31], [], ("--total", "2"))
    check("a deadline passed after every check passed still posts failure naming the timeout (#2501)",
          re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(TIMEOUT total=2s) ",
                     gh_runs.read_text()) if gh_runs.exists() else None, [("failure", "TIMEOUT total=2s")])
    usage = subprocess.run([sys.executable, "-I", str(SCRIPT), "--help"], capture_output=True, text=True).stdout
    check("a proof run without --total, as the picker runs it, is bounded at 3600 s (#2501)",
          "seconds for the whole proof, default 3600;" in " ".join(usage.split()), True)
    main_fail = tmp / "host-main-fail"
    (tmp / "bin" / "nix").write_text(
        "#!/bin/sh\ncase \"$*\" in *\"nixosConfigurations --apply builtins.attrNames\"*) echo '[\"a\", \"b\"]';;\n"
        f"*git+file*nixosConfigurations.b.*) [ -e {main_fail} ] && exit 3; echo /nix/store/b.drv;;\n"
        "*nixosConfigurations.b.*) echo evalboom >&2; exit 4;;\n*toplevel.drvPath*) echo /nix/store/a.drv;;\nesac\nexit 0\n")
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [31], [])
    check("a host whose toplevel fails on the tree and evaluates on main fails the proof (rule 2, #2352)",
          (p.returncode, "hosts: 1/2 toplevel drvPaths evaluated" in p.stdout, "evalboom" in p.stdout,
           unmerged(p.stdout)[-3:-2], [re.sub(r" \d+s ", " Ns ", r).split("description=")[1].split(" ", 2)[2]
                                          for r in gh_runs.read_text().splitlines()] if gh_runs.exists() else None),
          (1, True, True, ["verdict: FAIL"], ["Ns hosts=1/2 live=ok:e3b0c442"]))
    main_fail.touch()
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [31], [])
    check("a host whose toplevel fails on main too makes the verdict UNKNOWN, posted as failure",
          (p.returncode, unmerged(p.stdout)[-3:-2], "state=failure" in gh_runs.read_text() if gh_runs.exists()
           else None), (0, ["verdict: UNKNOWN, not run: host b, whose toplevel fails on main too; --check ran: none"],
                        True))
    (tmp / "bin" / "nix").write_text("#!/bin/sh\ncase \"$*\" in *attrNames*) echo '{}';; esac\nexit 0\n")
    p = prove(tmp, "nixos-config", bare, [31], [])
    check("a host list that is no list of names makes the verdict UNKNOWN",
          (p.returncode, unmerged(p.stdout)[-3:-2]),
          (0, ["verdict: UNKNOWN, not run: the host list; --check ran: none"]))
    nix_runs0 = tmp / "nix-runs0"
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\necho \"$(flock -n {tmp / 'heavy.lock'} true && echo free || echo locked) "
                                     f"$*\" >> {nix_runs0}\n{HOSTS_SH}exit 0\n")
    p = prove(tmp, "nixos-config", bare, [31], [])
    check("each host eval runs with no remote builder and without the heavy lock (rule 5, #2532)",
          (p.returncode, [ln.startswith("free eval --option builders  ") for ln in nix_runs0.read_text().splitlines()
                          if "nixosConfigurations" in ln or "liveChecks" in ln] if nix_runs0.exists() else None),
          (0, [True, True, True]))
    nix_runs0.unlink(missing_ok=True)
    (tmp / "bin" / "nix").write_text(
        f"#!/bin/sh\necho \"$*\" >> {nix_runs0}\ncase \"$*\" in *\"nixosConfigurations --apply builtins.attrNames\"*) "
        "echo '[\"a\", \"b\"]';;\n*nixosConfigurations.b.*) echo /nix/store/b.drv;;\n*toplevel.drvPath*) "
        "echo /nix/store/a.drv;;\nesac\nexit 0\n")
    p = prove(tmp, "nixos-config", bare, [31], [])
    runs = [ln for ln in nix_runs0.read_text().splitlines() if "nixosConfigurations" in ln]
    check("one eval per host and side, the host list once, main's side the plain attribute with no --apply (#2529)",
          (p.returncode, "hosts: 2/2 toplevel drvPaths evaluated, changed: none" in p.stdout,
           [("git+file" in r, re.search(r"nixosConfigurations\.(\w+)\.config\.system\.build\.toplevel\.drvPath$", r) and
             re.search(r"nixosConfigurations\.(\w+)\.", r).group(1), "--apply" in r) for r in runs]),
          (0, True, [(False, None, True), (False, "a", False), (False, "b", False), (True, "a", False),
                     (True, "b", False)]))
    state = tmp / "home" / ".cache" / "prove-pr" / "main-toplevels.json"
    key = git(bare, "rev-parse", "main^{tree}")

    def again(body: str | None) -> tuple[int, list[str], list[str], str]:
        nix_runs0.unlink(missing_ok=True)
        if body is not None:
            state.write_text(body)
        p = prove(tmp, "nixos-config", bare, [31], [], keep=True)
        mains = [re.search(r"nixosConfigurations\.(\w+)\.", r).group(1) for r in nix_runs0.read_text().splitlines()
                 if "git+file" in r and "toplevel.drvPath" in r]
        return p.returncode, mains, [ln for ln in p.stdout.splitlines() if ln.startswith("hosts:")], \
            p.stdout.splitlines()[-1].split(" seconds=")[1].split(" ", 1)[1]
    check("a proof records main's toplevel drvPaths keyed by main's tree sha (#2681)",
          json.loads(state.read_text()) if state.exists() else None,
          {"tree": key, "hosts": {"a": "/nix/store/a.drv", "b": "/nix/store/b.drv"}})
    check("the next proof on the same main tree reuses both, evaluates the tree's hosts only, same verdict (#2681)",
          again(None), (0, [], ["hosts: 2/2 toplevel drvPaths evaluated, changed: none"],
                        "prs=1 batch=0 hosts_evaluated=2 hosts_reused=2 built=0 tree_reused=0"))
    check("a reused main drvPath still counts a host the tree changes as changed (#2681)",
          again(json.dumps({"tree": key, "hosts": {"a": "/nix/store/old.drv", "b": "/nix/store/b.drv"}}))[:3],
          (0, [], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a"]))
    check("a record of another main tree is evaluated again and replaced (#2681)",
          (again(json.dumps({"tree": "0" * 40, "hosts": {"a": "/nix/store/old.drv", "b": "/nix/store/old.drv"}})),
           json.loads(state.read_text())),
          ((0, ["a", "b"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: none"],
            "prs=1 batch=0 hosts_evaluated=4 hosts_reused=0 built=0 tree_reused=0"),
           {"tree": key, "hosts": {"a": "/nix/store/a.drv", "b": "/nix/store/b.drv"}}))
    for what, body in (("a corrupt record", "{not json"), ("a record of no object", "[]"),
                       ("a record whose hosts are not drvPaths", json.dumps({"tree": key, "hosts": {"a": 1, "b": "x"}}))):
        check(f"{what} is evaluated again, never a pass from the record (#2681)", again(body)[:3],
              (0, ["a", "b"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: none"]))
    check("a record naming one host reuses it and evaluates the other (#2681)",
          again(json.dumps({"tree": key, "hosts": {"a": "/nix/store/a.drv"}}))[:2], (0, ["b"]))
    state.unlink()
    state.mkdir()
    check("an unreadable record is evaluated again and the proof still passes (#2681)",
          again(None)[:3], (0, ["a", "b"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: none"]))
    state.rmdir()
    declared = tmp / "declared"
    (tmp / "bin" / "nix").write_text(
        f"#!/bin/sh\necho \"$*\" >> {nix_runs0}\ncase \"$*\" in *\"nixosConfigurations --apply builtins.attrNames\"*) "
        "echo '[\"a\", \"b\"]';;\n*git+file*nixosConfigurations.a.*) echo /nix/store/old.drv;;\n"
        f"*git+file*nixosConfigurations.b.*) [ -e {tmp / 'main-b-fails'} ] && exit 3; echo /nix/store/a.drv;;\n"
        "*toplevel.drvPath*) "
        f"echo /nix/store/a.drv;;\n*liveChecks*) cat {declared};;\nesac\nexit 0\n")

    def described(body: str | None, checks: str | None) -> tuple[int, list[str], list[str]]:
        for f, text in ((gh_body, body), (declared, checks)):
            f.unlink(missing_ok=True)
            if text is not None:
                f.write_text(text)
        gh_runs.unlink(missing_ok=True)
        q = prove(tmp, "nixos-config", bare, [31], [])
        return (q.returncode, re.findall(r"live=\S+(?: fallback=\S+)?", gh_runs.read_text()) if gh_runs.exists()
                else [], [ln for ln in q.stdout.splitlines() if ln.startswith(("live:", "hosts:"))])

    svc = "live=ok:" + __import__("hashlib").sha256(b"svc").hexdigest()[:8]
    for what, body, checks, want in [
            ("a changed host whose liveChecks declares the PR's Live-check is live=ok", "x\nLive-check: svc\n",
             '{"a": ["svc"], "b": []}', (0, [svc], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a", "live: a: svc"])),
            ("a Live-check name followed by a period and prose is live=ok",
             "x\nLive-check: svc. Nothing moves at run time.\n", '{"a": ["svc"], "b": []}',
             (0, [svc], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a", "live: a: svc"])),
            ("a Live-check name with junk glued to its period is live=no", "x\nLive-check: svc.x\n",
             '{"a": ["svc"], "b": []}', (0, ["live=no:e3b0c442"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a",
                                                                  "live: a: no Live-check: line names a check "
                                                                  "liveChecks.a declares"])),
            ("a changed host with no Live-check line is live=no", "x\n", '{"a": ["svc"]}',
             (0, ["live=no:e3b0c442"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a",
                                         "live: a: no Live-check: line names a check liveChecks.a declares"])),
            ("a Live-check only another host declares is live=no", "Live-check: svc\n", '{"b": ["svc"]}',
             (0, [svc.replace("ok", "no")], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a",
                                             "live: a: no Live-check: line names a check liveChecks.a declares"])),
            ("a host whose toplevel evaluates on the tree and fails on main is changed", "x\n", '{"a": ["svc"]}',
             None),
            ("an unreadable liveChecks is live=no", "Live-check: svc\n", None,
             (0, [svc.replace("ok", "no")], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a",
                                             "live: [nix eval --option builders '' --json .#liveChecks --apply "
                                             "'builtins.mapAttrs (_: builtins.attrNames)'] rc=0 read no liveChecks: "
                                             "live=no"]))]:
        if want is None:
            (tmp / "main-b-fails").touch()
            got = described(body, checks)
            (tmp / "main-b-fails").unlink()
            check(what, got[2][0], "hosts: 2/2 toplevel drvPaths evaluated, changed: a b")
            continue
        check(what, described(body, checks), want)
    (tmp / "main-b-fails").touch()
    for what, checks, want in [
            ("a Live-check one changed host declares falls back to host-healthy on the other changed host",
             '{"a": ["svc", "host-healthy"], "b": ["host-healthy"]}',
             (0, [f"{svc} fallback=1"], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a b", "live: a: svc",
                                       "live: b: host-healthy (fallback: the Live-check names another changed "
                                       "host's check)"])),
            ("a changed host declaring no host-healthy gets no fallback", '{"a": ["svc"], "b": ["other"]}',
             (0, [svc.replace("ok", "no")], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a b", "live: a: svc",
                                             "live: b: no Live-check: line names a check liveChecks.b declares"])),
            ("no fallback when no changed host declares the Live-check", '{"a": ["host-healthy"], "b": ["host-healthy"]}',
             (0, [svc.replace("ok", "no")], ["hosts: 2/2 toplevel drvPaths evaluated, changed: a b",
                                             "live: a: no Live-check: line names a check liveChecks.a declares",
                                             "live: b: no Live-check: line names a check liveChecks.b declares"]))]:
        check(what, described("Live-check: svc\n", checks), want)
    (tmp / "main-b-fails").unlink()
    spec = importlib.util.spec_from_file_location("prove_pr", SCRIPT)
    prove_pr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prove_pr)
    prove_pr.DEADLINE = time.monotonic() + 600
    replies = iter(["Live-check: svc\n", '{"a": ["svc"], "b": ["host-healthy"], "c": ["other"]}'])
    prove_pr.subprocess = type("S", (), {"run": staticmethod(lambda *_, **__: subprocess.CompletedProcess(
        [], 0, next(replies), "")), "SubprocessError": subprocess.SubprocessError})
    check("a third changed host with neither the Live-check nor host-healthy keeps live=no beside a fallback",
          prove_pr.live(tmp, "nixos-config", 31, 60, ["a", "b", "c"]), svc[5:].replace("ok", "no") + " fallback=1")
    Path(f"{gh_body}-later").touch()
    check("an unread PR body is live=no", described("Live-check: svc\n", '{"a": ["svc"]}')[1],
          ["live=no:" + __import__("hashlib").sha256(b"unread").hexdigest()[:8]])
    Path(f"{gh_body}-later").unlink()
    Path(f"{gh_body}-read").unlink(missing_ok=True)
    for f in (gh_body, declared):
        f.unlink(missing_ok=True)
    (tmp / "bin" / "nix").write_text(
        "#!/bin/sh\ncase \"$*\" in *\"nixosConfigurations --apply builtins.attrNames\"*) echo '[\"a\", \"b\"]';;\n"
        "*git+file*nixosConfigurations.b.*) echo nob >&2; exit 3;;\n*nixosConfigurations.b.*) echo /nix/store/b.drv;;\n"
        "*toplevel.drvPath*) echo /nix/store/a.drv;;\nesac\nexit 0\n")
    check("a host the tree adds and main lacks is changed",
          [ln for ln in prove(tmp, "nixos-config", bare, [31], []).stdout.splitlines() if ln.startswith("hosts:")],
          ["hosts: 2/2 toplevel drvPaths evaluated, changed: b"])
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}exit 0\n")
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}exit 0\n")
    prose, _ = remote(tmp, "prose0", {"scripts/lint_ratchet.py": "print('glue')\n"}, {32: {"docs/x.md": "1\n"}})
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", prose, [32], [])
    check("a prose-only tree evaluates no host and posts hosts=0/0",
          (p.returncode, "toplevel drvPaths" in p.stdout, gh_runs.read_text().rstrip().endswith(" hosts=0/0 live=ok:e3b0c442")
           if gh_runs.exists() else None), (0, False, True))
    top_runs = tmp / "top-runs"
    (tmp / "bin" / "nix").write_text(
        f"#!/bin/sh\ncase \"$*\" in *\"nixosConfigurations --apply builtins.attrNames\"*) "
        "echo '[\"lenovo\", \"acer-swift\", \"black-pi\"]';;\n*definitionsWithLocations*) echo '[]';;\n"
        f"*git+file*toplevel.drvPath*) echo /nix/store/a.drv;;\n*toplevel.drvPath*) echo \"$*\" >> {top_runs}; "
        "echo /nix/store/a.drv;;\nesac\nexit 0\n")
    table = ("{\n  configurations.nixos = {\n    lenovo = { hostDir = \"lenovo-21CB001PMX\"; roles = [ ]; };\n"
             "    acer-swift = { roles = [ ]; };\n    black-pi = { roles = [ ]; };\n  };\n}\n")
    lenovo, every = "hosts/lenovo-21CB001PMX/configuration.nix", ["lenovo", "acer-swift", "black-pi"]
    for n, (what, files, want) in enumerate([
            ("tests, check modules, test scripts, the glue ratchet and .github reach no host: hosts=0/0, live=ok",
             ["tests/x.nix", "flake-modules/x-check.nix", "scripts/test-x.py", "scripts/glue-ratchet/x.allow",
              ".github/x.yml"], []),
            ("a file under one host's own directory evaluates that host's configuration name alone", [lenovo],
             ["lenovo"]),
            ("a module file evaluates every host", ["modules/x.nix"], every),
            ("docs Markdown the tree's notes read evaluates every host", ["docs/factory-states.md"], every),
            ("a mix of docs and a module evaluates every host", ["docs/factory-states.md", "modules/x.nix"], every),
            ("a mix of a test file and a module evaluates every host", ["tests/x.nix", "modules/x.nix"], every),
            ("a host-directory file and a shared file evaluate every host", [lenovo, "modules/x.nix"], every),
            ("a host whose directory is its name evaluates alone", ["hosts/acer-swift/configuration.nix"],
             ["acer-swift"]),
            ("files under two host directories evaluate every host", [lenovo, "hosts/acer-swift/configuration.nix"],
             every),
            ("a host's ssh_known_hosts, which every host reads, evaluates every host",
             ["hosts/lenovo-21CB001PMX/ssh_known_hosts"], every),
            ("a host directory another host's module names evaluates every host", ["hosts/black-pi/x.pub"], every)],
            start=81):
        reached, _ = remote(tmp, f"reach{n}", {"scripts/lint_ratchet.py": "print('glue')\n", "flake-modules/hosts.nix": table,
                                           "modules/pin.nix": "{ pinned = ../hosts/black-pi/x.pub; }\n"},
                         {n: {f: "1\n" for f in files}})
        gh_runs.unlink(missing_ok=True)
        top_runs.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", reached, [n], [])
        evaluated = re.findall(r"nixosConfigurations\.([\w-]+)\.", top_runs.read_text()) if top_runs.exists() else []
        check(what, (p.returncode, evaluated, re.findall(r" (hosts=\d+/\d+ live=\w+)", gh_runs.read_text())
                     if gh_runs.exists() else None, len(re.findall(r"^hosts chosen: .+: (.*)$", p.stdout, re.M)),
                     "single: push-eval skipped, no PR changes flake.nix or flake.lock" in p.stdout),
              (0, want, [f"hosts={len(want)}/{len(want)} live=ok"], 1, True))
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}exit 0\n")
    gh_fail.touch()
    p = prove(tmp, "nixos-config", bare, [31], [])
    gh_fail.unlink()
    check("a failed status post is printed and keeps the checks' rc",
          (p.returncode, "status prove/pr-plus-main success on " in p.stdout and " rc=1\ngh-denied" in p.stdout,
           p.stdout.splitlines()[-1].startswith("prove-pr: rc=0 ")), (0, True, True))
    nogh = tmp / "nogh"
    nogh.mkdir()
    for tool in ("git", "flock", "bash", "sh", "devenv", "python3", "timeout", "env", "cat"):
        found = shutil.which(tool, path=f"{tmp / 'bin'}:{GIT_ENV['PATH']}")
        if found:
            (nogh / tool).symlink_to(found)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [31], [], path=str(nogh))
    check("a host without gh cannot read the grade: refused, no check, no status",
          (p.returncode, "REFUSED: #31 no gh on this host to read its grade: no check run" in p.stdout,
           gh_runs.exists(), p.stdout.splitlines()[-1].startswith("prove-pr: rc=1 ")), (1, True, False, True))
    red, _ = remote(tmp, "red", {"scripts/lint_ratchet.py": "import sys\nprint('glue grew')\nsys.exit(1)\n"},
                    {32: {"g": "1\n"}})
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", red, [32], [])
    check("a red ratchet exits 1 and posts failure",
          (p.returncode, "ratchet rc=1" in p.stdout, "verdict: FAIL" in p.stdout,
           "-f state=failure -f context=prove/pr-plus-main" in gh_runs.read_text()), (1, True, True, True))
    gh_runs.unlink()
    lint = (SCRIPT.parent / "lint-marker-grammar.py").read_text()
    marked, _ = remote(tmp, "marked", {"scripts/lint_ratchet.py": "print('glue')\n", "scripts/lint-marker-grammar.py": lint,
                                       "scripts/marker-grammar-baseline.json": "{}\n"},
                       {33: {"x.py": "import re\nGRADE = re.compile(r'Grade: (\\d+)/10')\n"}, 34: {"y.py": "x = 1\n"},
                        35: {"scripts/lint-marker-grammar.py": None}})
    p = prove(tmp, "nixos-config", marked, [33], [])
    check("a tree that fails the marker-grammar push lint fails the proof, its verdict and status naming the lint (#2635)",
          (p.returncode, "lint-marker-grammar rc=1" in p.stdout, "x.py: 1 marker pattern(s), 0 allowed" in p.stdout,
           "verdict: FAIL (lint-marker-grammar)" in p.stdout, "deploy-rs-pins: not in the tree, not run" in p.stdout,
           re.findall(r"state=(\w+) -f context=prove/pr-plus-main .* failed=(\S+)$", gh_runs.read_text(), re.M)),
          (1, True, True, True, True, [("failure", "lint-marker-grammar")]))
    gh_runs.unlink()
    p = prove(tmp, "nixos-config", marked, [34], [])
    check("a tree the marker-grammar lint passes keeps a green proof",
          (p.returncode, "lint-marker-grammar rc=0" in p.stdout, "verdict: PASS" in p.stdout), (0, True, True))
    gh_runs.unlink()
    p = prove(tmp, "nixos-config", marked, [35], [])
    check("a PR that deletes a push lint main has fails the proof naming it, never skips it",
          (p.returncode, "lint-marker-grammar: not in the tree, but on main" in p.stdout,
           "verdict: FAIL (lint-marker-grammar)" in p.stdout), (1, True, True))
    gh_runs.unlink()
    (tmp / "devenv-runs").unlink(missing_ok=True)
    prose, _ = remote(tmp, "prose", {"scripts/lint_ratchet.py": "import sys\nprint('glue grew')\nsys.exit(1)\n",
                                     "docs/a.md": "a\n"},
                      {43: {"docs/a.md": "b\n", "docs/adr/0001-x.md": "x\n", "README.md": "r\n"},
                       44: {"docs/a.md": "b\n", "CLAUDE.md": "rule\n"}, 45: {"docs/skills/x.md": "x\n"},
                       46: {"docs/a.md": "b\n", "docs/a.py": "x = 1\n"}, 47: {"docs/factory-states.md": "x\n"}})
    p = prove(tmp, "nixos-config", prose, [43], [f"touch {tmp / 'ran'}"])
    check("a PR whose every changed file is prose passes at once: no push-eval, no --check, no ratchet (red on this "
          "main), and posts success",
          (p.returncode, p.stdout.count("verdict: PASS"), "prose-only: 3 changed file(s)" in p.stdout,
           "ratchet rc" in p.stdout, (tmp / "devenv-runs").exists(), (tmp / "ran").exists(),
           "-f state=success -f context=prove/pr-plus-main" in gh_runs.read_text()),
          (0, 1, True, False, False, False, True))
    for n, what in ((44, "CLAUDE.md"), (45, "a file under a skills directory"), (46, "a script under docs/"),
                    (47, "the generated docs/factory-states.md")):
        p = prove(tmp, "nixos-config", prose, [n], [])
        check(f"a docs PR that also changes {what} pays the full proof (this main's red ratchet fails it)",
              (p.returncode, "prose-only" in p.stdout, "ratchet rc=1" in p.stdout, "verdict: FAIL" in p.stdout),
              (1, False, True, True))
    floor_base = {"scripts/lint_ratchet.py": "print('glue')\n", "modules/homelab/x.nix": "{ }\n",
                  "modules/homelab/edge.nix": "{ }\n", "scripts/test-x.py": "x\n",
                  "scripts/glue-ratchet/scripts/x.py.allow": "python\t1\t#1\tr\n",
                  "flake-modules/overlays.nix": "{ }\n", "tests/a.nix": "{ }\n"}
    floor, _ = remote(tmp, "floor", floor_base, {
        51: {"modules/homelab/x.nix": "{ a = 1; }\n", "scripts/test-x.py": "y\n"},
        52: {"modules/homelab/edge.nix": "{ a = 1; }\n"}, 53: {"scripts/test-x.py": None},
        54: {"scripts/glue-ratchet/scripts/x.py.allow": "python\t2\t#1\tr\n"}, 55: {"docs/x.md": "x\n"},
        56: {"CLAUDE.md": "rule\n"}, 57: {"scripts/path-pointers.allow": "x\n"}, 58: {"comment-ban-baseline.json": "{}\n"},
        59: {"flake-modules/llm-bench.nix": "{ }\n"}, 60: {"flake-modules/overlays.nix": None},
        61: {"tests/a.nix": None}})

    def floor_of(n: int, script: Path = SCRIPT) -> list[str]:
        argv, env = argv_env(tmp, "nixos-config", floor, [n], [])
        argv[2] = str(script)
        out = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120).stdout
        return [ln for ln in out.splitlines() if ln.startswith("stage-floor:")]

    for n, what, want in ((51, "a module file and its test edited", 1), (52, "modules/homelab/edge.nix", 4),
                          (53, "a deleted test", 4), (54, "an allow file", 4), (55, "a prose-only PR", 1),
                          (56, "a PROTECTED file", 4), (57, "an allow file outside the ratchet", 4), (58, "a baseline", 4),
                          (59, "a check module not named -check", 4), (60, "a deleted flake-modules file", 4),
                          (61, "a deleted tests/ file", 4)):
        check(f"stage floor: {what} prints {want}", floor_of(n), [f"stage-floor: {want}"])
    mutant = tmp / "mutant"
    for rel in ("scripts/prove-pr.py", "scripts/hosts-table.py", "pkgs/factory-pick/factory_pick.py",
                "pkgs/nixpkgs-weekly-lane/nixpkgs_weekly_lane.py"):
        (mutant / rel).parent.mkdir(parents=True, exist_ok=True)
        (mutant / rel).write_text((SCRIPT.parent.parent / rel).read_text().replace("edge\\.nix|", ""))
    check("stage floor: a FLOOR without edge.nix is caught by the edge.nix case",
          floor_of(52, mutant / "scripts/prove-pr.py"), ["stage-floor: 1"])
    gh_runs.unlink(missing_ok=True)
    bare_c, _ = remote(tmp, "clash2", {"f": "x\n"}, {23: {"f": "a\n"}, 24: {"f": "b\n"}})
    p = prove(tmp, "clash2", bare_c, [23, 24], ["true"])
    check("a conflict posts no status", (p.returncode, gh_runs.exists()), (8, False))

    gh_stub = (tmp / "bin" / "gh").read_text()
    comments, posted, gh_cfail = tmp / "comments", tmp / "posted", tmp / "gh-cfail"
    (tmp / "bin" / "gh").write_text(
        f"#!/bin/sh\necho \"$*\" >> {gh_runs}\ncase \"$*\" in\n*--paginate*) [ -e {gh_cfail} ] && echo nope >&2 && exit 1; "
        f"cat {comments};;\n*\"/comments -f body=\"*) for x; do last=$x; done; printf '%s\\n=====\\n' \"${{last#body=}}\" >> {posted};;\n"
        "esac\nexit 0\n")
    src, gbare = tmp / "graded-src", tmp / "graded.git"
    git(tmp, "init", "-q", "-b", "main", str(src))
    m1 = commit(src, {"scripts/lint_ratchet.py": "print('glue')\n", "f": "x\n"}, "main")
    git(src, "checkout", "-q", "--detach", m1)
    side = commit(src, {"s": "side\n"}, "side")
    git(src, "checkout", "-q", "main")
    m2 = commit(src, {"m": "2\n", "f": "main\n"}, "main 2")
    git(tmp, "init", "-q", "--bare", "-b", "main", str(gbare))
    git(src, "push", "-q", str(gbare), "main")
    firsts, merges = {}, {}
    for n, files, other in ((101, {"g": "1\n"}, m2), (102, {"f": "pr\n"}, m2), (103, {"g": "3\n"}, side),
                            (104, {"g": "4\n"}, m2)):
        git(src, "checkout", "-q", "--detach", m1)
        firsts[n] = commit(src, files, f"pr {n}")
        if n == 102:
            subprocess.run(["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q",
                            "--no-ff", "--no-edit", other], env=GIT_ENV, capture_output=True)
            merges[n] = commit(src, {"f": "both\n"}, "resolved")
        else:
            git(src, "merge", "-q", "--no-ff", "--no-edit", other)
            merges[n] = git(src, "rev-parse", "HEAD")
        git(src, "push", "-q", str(gbare), f"HEAD:refs/pull/{n}/head")
    git(src, "checkout", "-q", "--detach", m2)
    single = commit(src, {"g": "7\n"}, "pr 107")
    git(src, "push", "-q", str(gbare), "HEAD:refs/pull/107/head")

    ran = tmp / "survival-ran"
    ev = "\nEvidence: `t` -> ok"

    def survival(n: int, bodies: list[str]) -> tuple[subprocess.CompletedProcess[str], str]:
        comments.write_text("".join(json.dumps(b) + "\n" for b in bodies))
        gh_runs.unlink(missing_ok=True)
        posted.unlink(missing_ok=True)
        ran.unlink(missing_ok=True)
        return prove(tmp, "nixos-config", gbare, [n], [f"echo {n} >> {ran}"]), \
            posted.read_text() if posted.exists() else ""

    p, body = survival(101, ["looks fine", f"Grade: 9/10 (head {firsts[101][:12]}){ev}"])
    desc = re.search(r"description=(.*)$", gh_runs.read_text(), re.M)
    check("a clean main merge into a head graded 9 posts the survival proof (rule 2, #2396)",
          (p.returncode, body, f"grade survives: posted {firsts[101][:12]} -> {merges[101][:12]} rc=0" in p.stdout),
          (0, f"Grade survives: {firsts[101]} -> {merges[101]}\n"
              f"- first parent: `git rev-parse {merges[101]}^1` -> {firsts[101]}, graded Grade: 9/10 (head "
              f"{firsts[101][:12]})\n- second parent: `git merge-base --is-ancestor {m2} origin/main` -> rc=0\n"
              f"- remerge-diff: `git show --remerge-diff --format= {merges[101]}` -> empty\n"
              f"- narrow check: prove/pr-plus-main success on {merges[101][:12]} ({desc and desc.group(1)})\n=====\n",
              True))
    check("an ungraded clean merge of main into a graded head is admitted, the three survive commands printed (#1935)",
          (f"`git rev-parse {merges[101]}^1` -> {firsts[101]}" in p.stdout,
           f"`git merge-base --is-ancestor {m2} origin/main` -> rc=0" in p.stdout,
           f"`git show --remerge-diff --format= {merges[101]}` -> rc=0 empty" in p.stdout, ran.exists()),
          (True, True, True, True))
    p, body = survival(101, [f"Grade: 9/10 (head {firsts[101]}){ev}", f"Grade survives: {firsts[101]} -> {merges[101]}\n- x"])
    check("an already posted survival line is not posted again",
          (p.returncode, body, "grade survives: already posted" in p.stdout), (0, "", True))
    p, body = survival(101, [f"Grade: 9/10 (head {firsts[101]}){ev}", f"Grade: 7/10 (head {merges[101]}){ev}"])
    check("a merge head whose own newest grade is under 9 is refused, its first parent's grade notwithstanding",
          (p.returncode, f"REFUSED: #101 the newest grade on head {merges[101][:12]} is 7/10: no check run" in p.stdout,
           ran.exists()), (1, True, False))
    p, body = survival(102, [f"Grade: 10/10 (head {firsts[102][:12]}){ev}"])
    check("a hand-resolved merge is refused before any check: its remerge-diff is not empty (#1935)",
          (p.returncode, body, f"REFUSED: #102 no grade on head {merges[102][:12]}, and its merge of main is no "
           "survival" in p.stdout, re.search(r"remerge-diff --format= \S+` -> rc=0 \d+ lines", p.stdout) is not None,
           ran.exists()), (1, "", True, True, False))
    p, body = survival(103, [f"Grade: 9/10 (head {firsts[103][:12]}){ev}"])
    check("a merge whose second parent is not on origin/main is refused before any check",
          (p.returncode, body, f"`git merge-base --is-ancestor {side} origin/main` -> rc=1" in p.stdout,
           "REFUSED: #103" in p.stdout, ran.exists()), (1, "", True, True, False))
    for bodies, what in (([f"Grade: 9/10 (head {firsts[104][:12]}){ev}", f"Grade: 8/10 (head {firsts[104][:12]}){ev}"],
                          "a newest grade of 8"), ([f"Grade: 9/10 (head {'e' * 12}){ev}"], "no grade")):
        p, body = survival(104, bodies)
        check(f"a merge head whose first parent has {what} on it is refused, no check run",
              (p.returncode, body, f"REFUSED: #104 no grade on head {merges[104][:12]}: no check run" in p.stdout,
               ran.exists()), (1, "", True, False))
    comments.write_text(json.dumps(f"Grade: 9/10 (head {firsts[101][:12]}){ev}") + "\n")
    posted.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", gbare, [101], ["exit 3"])
    check("a failed proof of a clean merge posts no survival line",
          (p.returncode, posted.exists(), "grade survives" in p.stdout), (1, False, False))
    p, body = survival(101, [f"a quoted Grade: 9/10 (head {firsts[101][:12]}){ev}", f"> Grade: 10/10 (head {firsts[101]}){ev}"])
    check("a grade quoted mid-line or in a quote block is no grade",
          (p.returncode, body, f"REFUSED: #101 no grade on head {merges[101][:12]}" in p.stdout, ran.exists()),
          (1, "", True, False))
    gh_cfail.touch()
    p, body = survival(101, [])
    gh_cfail.unlink()
    check("a failed comment read refuses the proof, no check run",
          (p.returncode, body, "REFUSED: #101 its comments unread: no check run" in p.stdout, ran.exists(),
           "state=failure" in gh_runs.read_text()), (1, "", True, False, True))
    p, body = survival(101, ["Slot: s-imp\nJob: fix\nTask: nixos-config-101", "Done: PR #101", "Freed: s-imp",
                             "Slot: s-imp\nJob: review\nTask: nixos-config-101",
                             f"Grade: 9/10 (head {firsts[101][:12]}){ev}\n\n-- s-imp", "Freed: s-imp"])
    check("a merge of main into a head its fixer graded is refused before any check (#1935)",
          (p.returncode, "REFUSED: #101 graded by s-imp, which holds an implement or fix claim" in p.stdout, ran.exists()),
          (1, True, False))
    p, body = survival(107, [f"Grade: 9/10 (head {single[:12]}){ev}"])
    check("a single-parent head graded 9 is proved and posts no survival line",
          (p.returncode, body, "grade survives" in p.stdout, ran.exists()), (0, "", False, True))
    (tmp / "bin" / "gh").write_text(gh_stub)
    gh_runs.unlink(missing_ok=True)
    gate_ran = tmp / "gate-ran"
    gate, gheads = remote(tmp, "gate", {"scripts/lint_ratchet.py": "print('glue')\n", "f": "x\n"},
                          {**{n: {"g": f"{n}\n"} for n in range(121, 128)}, 128: {"docs/x.md": "prose\n"},
                           **{n: {"g": f"{n}\n"} for n in range(129, 134)}})
    older = git(tmp / "gate-src", "rev-parse", "main")
    review = "Slot: s-rev\nJob: review\nTask: nixos-config-{n}"

    def graded(n: int, bodies: list[str], batch: tuple[int, ...] = (), body: str = "",
               freed: bool = True) -> subprocess.CompletedProcess[str]:
        bodies = [*bodies, *["Freed: s-rev"] * (freed and bool(bodies))]
        Path(f"{grades}-{n}").write_text("".join(json.dumps(b.format(n=n, h=gheads[n])) + "\n" for b in bodies))
        gh_body.write_text(body)
        gh_runs.unlink(missing_ok=True)
        gate_ran.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", gate, list(batch or (n,)), [f"echo run >> {gate_ran}"],
                  ("--batch",) if batch else ())
        gh_body.unlink()
        return p

    signed = "Grade: 9/10 (head {h})\nEvidence: `python3 -I scripts/test-prove-pr.py` -> rc=0\n\n-- s-rev"
    p = graded(121, [review, signed])
    check("a 9/10 signed by its review claim's slot with an Evidence: line is proved and posts success (#1935)",
          (p.returncode, f"grade: #121 Grade: 9/10 (head {gheads[121]}) signed by s-rev" in p.stdout,
           gate_ran.read_text() if gate_ran.exists() else None,
           f"statuses/{gheads[121]} -f state=success" in (gh_runs.read_text() if gh_runs.exists() else "")),
          (0, True, "run\n", True))
    tree121 = git(tmp / "gate-src", "merge-tree", "--write-tree", "main", gheads[121])
    lines = p.stdout.splitlines()
    check("a success prints the merge comment and, before the rc line, the merge line on that head and tree (#1935)",
          (lines[-2], "merge comment:" in p.stdout,
           f"- grade: Grade: 9/10 (head {gheads[121]}) signed by s-rev" in p.stdout, "pr merge" in gh_runs.read_text()),
          (f'merge: git fetch -q origin main refs/pull/121/head && [ "$(git merge-tree --write-tree origin/main {gheads[121]})" = {tree121} ] '
           f"&& gh pr merge 121 -R sammasak/nixos-config --squash --match-head-commit {gheads[121]}", True, True, False))
    at = tmp / "merge-at"
    git(tmp, "clone", "-q", str(gate), str(at))
    line = lines[-2].removeprefix("merge: ")
    gh_runs.unlink(missing_ok=True)
    ran_line = subprocess.run(["bash", "-c", line], cwd=at, env={**GIT_ENV, "PATH": f"{tmp / 'bin'}:{GIT_ENV['PATH']}"},
                              capture_output=True, text=True)
    merged_on = gh_runs.read_text() if gh_runs.exists() else ""
    git(tmp / "gate-src", "checkout", "-q", "main")
    moved = commit(tmp / "gate-src", {"other": "moved\n"}, "main moves")
    git(tmp / "gate-src", "push", "-q", str(gate), "main")
    gh_runs.unlink(missing_ok=True)
    stale = subprocess.run(["bash", "-c", line], cwd=at, env={**GIT_ENV, "PATH": f"{tmp / 'bin'}:{GIT_ENV['PATH']}"},
                           capture_output=True, text=True)
    check("the merge line runs gh pr merge on the proven main and refuses once main has moved",
          (ran_line.returncode, f"pr merge 121 -R sammasak/nixos-config --squash --match-head-commit {gheads[121]}"
           in merged_on, stale.returncode, gh_runs.exists()), (0, True, 1, False))
    Path(f"{grades}-900").write_text(json.dumps("Slot: s-rev\nJob: implement\nTask: nixos-config-900") + "\n")
    for n, bodies, link, why in (
            (122, [review, signed], "Closes #900", "graded by s-rev, which holds an implement or fix claim on it or its issue"),
            (129, ["Slot: s-rev\nJob: fix\nTask: nixos-config-129", "Done: PR #129", review, signed], "",
             "graded by s-rev, which holds an implement or fix claim on it or its issue"),
            (123, [review, "Grade: 9/10 (head {h})\n\n-- s-rev"], "", "Grade: 9/10 (head {h}) has no Evidence: line"),
            (124, [review, signed.replace("{h}", older)], "", "no grade on head {h12}"),
            (125, [review, signed.replace("s-rev", "s-other")], "",
             "Grade: 9/10 (head {h}) is signed by s-other, not by the slot of the review claim it sits in"),
            (126, [review, "Done: PR #126", signed], "",
             "Grade: 9/10 (head {h}) is signed by s-rev, not by the slot of the review claim it sits in"),
            (127, [review, signed, "Grade: 8/10 (head {h})\nEvidence: `x` -> rc=1"], "",
             "the newest grade on head {h12} is 8/10"),
            (131, ["Slot: s-rev\nJob: triage", signed], "",
             "Grade: 9/10 (head {h}) is signed by s-rev, not by the slot of the review claim it sits in"),
            (130, [review, signed], "Fixes #901", "the comments of its linked issue #901 unread")):
        if n == 130:
            Path(f"{grades}-901").unlink(missing_ok=True)
            (tmp / "bin" / "gh-real").write_text((tmp / "bin" / "gh").read_text())
            (tmp / "bin" / "gh").write_text((tmp / "bin" / "gh-real").read_text().replace(
                "n=${n##*/}; ", "n=${n##*/}; [ $n = 901 ] && exit 1; ", 1))
        p = graded(n, bodies, body=link)
        if n == 130:
            (tmp / "bin" / "gh").write_text((tmp / "bin" / "gh-real").read_text())
        reason = why.format(h=gheads[n], h12=gheads[n][:12])
        check(f"refused before any check: {why.split(',')[0].format(h='H', h12='H')} (#{n}, #1935)",
              (p.returncode, f"REFUSED: #{n} {reason}: no check run" in p.stdout, gate_ran.exists(),
               f"statuses/{gheads[n]} -f state=failure -f context=prove/pr-plus-main -f description=REFUSED "
               in (gh_runs.read_text() if gh_runs.exists() else ""), "[echo run" in p.stdout),
              (1, True, False, True, False))
    Path(f"{grades}-900").unlink()
    p = graded(132, [review, signed], freed=False)
    check("a 9/10 whose review claim has no Freed: after it is refused before any check (#1935)",
          (p.returncode, "REFUSED: #132 the review claim of s-rev has no Freed: after it: no check run" in p.stdout,
           gate_ran.exists(), "[echo run" in p.stdout), (1, True, False, False))
    p = graded(132, [review, signed, "Freed: s-other"], freed=False)
    check("a Freed: of another slot does not free the review claim",
          (p.returncode, "REFUSED: #132 the review claim of s-rev has no Freed: after it" in p.stdout,
           gate_ran.exists()), (1, True, False))
    for freed_issue, want in ((False, 1), (True, 0)):
        Path(f"{grades}-902").write_text("".join(json.dumps(b) + "\n" for b in [
            "Slot: s-impl\nJob: implement\nTask: nixos-config-902", "Done: PR #133", *["Freed: s-impl"] * freed_issue]))
        p = graded(133, [review, signed], body="Refs #902")
        check(f"a linked issue whose newest claim {'is' if freed_issue else 'is not'} freed: rc={want} (#1935)",
              (p.returncode, "REFUSED: #133 the implement claim of s-impl has no Freed: after it" in p.stdout,
               gate_ran.exists()), (want, not freed_issue, freed_issue))
    Path(f"{grades}-902").unlink()
    p = graded(132, ["Slot: s-old\nJob: fix\nTask: nixos-config-132", "Freed: s-old", review, signed], freed=False)
    check("the newest claim is the one that needs its Freed:, not an older freed one",
          (p.returncode, "REFUSED: #132 the review claim of s-rev has no Freed: after it" in p.stdout,
           gate_ran.exists()), (1, True, False))
    Path(f"{gh_body}-fail").touch()
    p = graded(121, [review, signed])
    Path(f"{gh_body}-fail").unlink()
    check("a signed grade whose PR body is unread is refused: its issue's claims are unread",
          (p.returncode, "REFUSED: #121 its body unread" in p.stdout, gate_ran.exists()), (1, True, False))
    p = graded(121, [review, signed.replace("\n\n-- s-rev", "")])
    check("an unsigned 9/10 with an Evidence: line is proved",
          (p.returncode, f"grade: #121 Grade: 9/10 (head {gheads[121]}) unsigned" in p.stdout, gate_ran.exists()),
          (0, True, True))
    p = graded(128, [])
    check("an ungraded prose-only PR is admitted without a comment read",
          (p.returncode, "grade: #128 prose-only, 1 changed file(s) each matching PROSE" in p.stdout,
           "128" in (Path(f"{grades}-reads").read_text().split() if Path(f"{grades}-reads").exists() else [])),
          (0, True, False))
    Path(f"{grades}-121").write_text("".join(json.dumps(b.format(n=121, h=gheads[121])) + "\n" for b in [review, signed, "Freed: s-rev"]))
    p = graded(123, [review, "Grade: 9/10 (head {h})\n\n-- s-rev"], batch=(121, 123))
    check("--batch leaves a refused PR out, proves the rest and exits 1",
          (p.returncode, "REFUSED: #123" in p.stdout, "batch: proving #121" in p.stdout,
           gate_ran.read_text() if gate_ran.exists() else None,
           re.findall(r"statuses/(\w+) -f state=(\w+)", gh_runs.read_text()) if gh_runs.exists() else None),
          (1, True, True, "run\n", [(gheads[123], "failure"), (gheads[121], "success")]))
    check("a --batch success prints no merge line", ("merge comment:" in p.stdout, "merge: " in p.stdout), (False, False))
    for n in (*range(121, 134), 900):
        Path(f"{grades}-{n}").unlink(missing_ok=True)

    nix_runs, defs = tmp / "nix-test-runs", tmp / "defs.json"
    owners = {"x-check": ["foo", "bar"], "baz-vm-check": ["baz"], "gen-check": ["gen-a", "gen-b", "baz"],
              "tool-check": ["tool", "kit"], "fx-check": ["fx", "fy"], "tokens-check": ["tokens", "other"], "monitoring-check": ["monitoring-rules-tests"],
              "grafana-dashboards-check": ["grafana-dashboards", "grafana-workers", "grafana-dashboard-removal",
                                           "grafana-alert-limits"]}

    def defs_of(owned: dict[str, list[str]]) -> str:
        return json.dumps([{"file": f"/nix/store/x-source/flake-modules/{k}.nix, via option perSystem", "names": v}
                           for k, v in owned.items()])

    defs.write_text(defs_of(owners))
    live_empty = tmp / "live-empty"
    pkgs_main, pkgs_head, pkgs_fail = tmp / "pkgs-main.json", tmp / "pkgs-head.json", tmp / "pkgs-fail"
    pkgs_main.write_text('{"tool": "/nix/store/t.drv"}\n')
    pkgs_head.write_text('{"tool": "/nix/store/t.drv"}\n')
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}echo \"$*\" >> {nix_runs}\ncase \"$*\" in\n"
                                     f"*liveChecks*) [ -e {live_empty} ] || echo '.#liveChecks.h.n';;\n"
                                     f"eval*pkgsDir*) [ -e {pkgs_fail} ] && cat {pkgs_fail} && exit 3; case \"$*\" in *rev=*) "
                                     f"cat {pkgs_main};; *) cat {pkgs_head};; esac;;\n"
                                     f"eval*) cat {defs};;\npath-info*) exit 1;;\nesac\n")
    (tmp / "bin" / "nix").chmod(0o755)
    module = ("{ ... }:\n{\n  checks = {\n    foo = run \"foo\" ''\n      python3 ${../scripts/test-foo.py}\n    '';\n"
              "    bar = run \"bar\" ''\n      true\n    '';\n  };\n}\n")
    bare, _ = remote(tmp, "mapped", {"scripts/lint_ratchet.py": "print('glue')\n", "flake-modules/x-check.nix": module,
                                           "scripts/test-foo.py": "1\n", "scripts/test-orphan.py": "1\n",
                                           "flake-modules/orphan.nix": "{\n  x = ../scripts/test-orphan.py;\n}\n",
                                           "scripts/test-lone.py": "1\n",
                                           "flake-modules/baz-vm-check.nix": "{\n  baz = 1;\n}\n"},
                     {35: {"scripts/test-foo.py": "2\n"}, 36: {"g": "1\n"}, 37: {"scripts/test-orphan.py": "2\n"},
                      38: {"flake-modules/baz-vm-check.nix": "{\n  baz = 2;\n}\n"},
                      39: {"flake-modules/x-check.nix": module.replace("true", "false")},
                      40: {"flake-modules/x-check.nix": module.replace("true", "false"), "scripts/test-foo.py": "3\n"},
                      41: {"scripts/test-lone.py": "2\n", "docs/lone.md": "x\n"}})
    foo = "checks.x86_64-linux.foo: "
    gh_runs.unlink(missing_ok=True)
    store_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [35], [])
    runs = store_runs.read_text().splitlines() if store_runs.exists() else []
    check("an edited test file appends its one check, evaluated without the heavy lock, built under it when not in the "
          "store, the status saying built=1 (#2532)",
          (p.returncode, "test scripts/test-foo.py -> checks.x86_64-linux.foo" in p.stdout, f"{foo}built" in p.stdout.splitlines(),
           [r.split()[:2] for r in runs], runs[2:3], "path-info" in nix_runs.read_text() if nix_runs.exists() else None,
           re.findall(r" built=\d+ reused=\d+", gh_runs.read_text()) if gh_runs.exists() else None),
          (0, True, True, [["eval", "free"], ["store", "free"], ["build", "locked"], ["store", "free"]],
           ["build locked --no-link --keep-going /nix/store/foo.drv^*"], False, [" built=1 reused=0"]))
    check("the selected checks evaluate once, on the proof's tree, with no remote builder (rule 5)",
          [bool(re.fullmatch(r"eval free --option builders  --json --expr let f = builtins\.getFlake "
                             r'"git\+file:///\S+\?rev=[0-9a-f]{40}"; .* in \{ "foo" = t c\."foo"; \}', r)) for r in runs
           if r.startswith("eval")], [True])
    check("a mapped test file's proof ends verdict: PASS", unmerged(p.stdout)[-3:-2], ["verdict: PASS"])
    check("each output's set names no outPath, which nix --json would print as the bare path string (#2532)",
          [bool(re.search(r"let v = \{ inherit \(x\) drvPath; out = x\.outPath; \};", r)) for r in runs
           if r.startswith("eval")], [True])
    nix_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [36], [])
    check("a PR that edits no test gets no extra check and no eval",
          (p.returncode, "checks.x86_64-linux" in p.stdout, nix_runs.exists()), (0, False, False))
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [37], [])
    check("a test file named only outside any check is unmapped, not skipped",
          (p.returncode, "unmapped: scripts/test-orphan.py (maps to 1: flake-modules/orphan.nix:2 (no check))" in p.stdout,
           "checks.x86_64-linux" in p.stdout), (0, True, False))
    check("an unmapped test file makes the verdict UNKNOWN, never PASS", unmerged(p.stdout)[-3:-2],
          ["verdict: UNKNOWN, not run: scripts/test-orphan.py; --check ran: none"])
    check("an UNKNOWN verdict posts failure, described UNKNOWN, never success",
          [("state=failure" in ln, "description=UNKNOWN main=" in ln) for ln in
           (gh_runs.read_text().splitlines() if gh_runs.exists() else [])], [(True, True)])
    p = prove(tmp, "nixos-config", bare, [37], ["true", "echo hi"])
    check("an UNKNOWN verdict names the --check commands that ran, not push-eval", unmerged(p.stdout)[-3:-2],
          ["verdict: UNKNOWN, not run: scripts/test-orphan.py; --check ran: [true] [echo hi]"])
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [41], [])
    check("a docs-plus-unreferenced-test PR passes with a printed note and posts success (#2562)",
          (p.returncode, "unreferenced: scripts/test-lone.py, nothing selects it: pass" in p.stdout,
           "unmapped" in p.stdout, unmerged(p.stdout)[-3:-2],
           re.findall(r"state=(\w+) -f context", gh_runs.read_text()) if gh_runs.exists() else None),
          (0, True, False, ["verdict: PASS"], ["success"]))
    p = prove(tmp, "nixos-config", bare, [38], [])
    check("an edited VM check module appends the check it defines",
          ("test flake-modules/baz-vm-check.nix -> checks.x86_64-linux.baz" in p.stdout,
           "checks.x86_64-linux.baz: built" in p.stdout), (True, True))
    p = prove(tmp, "nixos-config", bare, [39], [])
    check("a check module that defines several checks rebuilds every one and passes",
          (p.returncode, "test flake-modules/x-check.nix -> checks.x86_64-linux.bar, checks.x86_64-linux.foo"
           in p.stdout, [c for c in ("bar", "foo") if f"checks.x86_64-linux.{c}: built" in p.stdout],
           unmerged(p.stdout)[-3:-2]), (0, True, ["bar", "foo"], ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", bare, [40], [])
    check("a check two changed files map to is rebuilt once",
          (p.returncode, p.stdout.count(foo), p.stdout.count('"foo" = t c."foo";')), (0, 1, 0))
    (tmp / "check-absent").write_text('["foo", "zed"]\n')
    (tmp / "outputs-fail").write_text("foo\n")
    (tmp / "absent-runs").unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [39], [])
    (tmp / "check-absent").unlink()
    (tmp / "outputs-fail").unlink()
    asked = (tmp / "absent-runs").read_text() if (tmp / "absent-runs").exists() else ""
    check("a selected check the tree lacks is printed absent and dropped, never failing a chunk or the verdict (#2562)",
          (p.returncode, "absent: foo" in p.stdout.splitlines(), "absent: zed" in p.stdout, foo in p.stdout,
           "checks.x86_64-linux.bar: built" in p.stdout.splitlines(), unmerged(p.stdout)[-3:-2],
           asked.count("\n"), '[ "bar" "foo" ]' in asked, "--option builders  --json --expr" in asked,
           re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(UNKNOWN )?", gh_runs.read_text())
           if gh_runs.exists() else None),
          (0, True, False, False, True, ["verdict: PASS"], 1, True, True, [("success", "")]))

    def carried(name: str, pr: dict[str, str | None], main: dict[str, str | None], old: str = "",
                before: dict[str, str | None] | None = None,
                more: dict[str, str] | None = None, head: str = "") -> tuple[subprocess.CompletedProcess[str], str, str]:
        base = {"scripts/lint_ratchet.py": "print('glue')\n", "flake-modules/x-check.nix": module,
                "scripts/test-foo.py": "1\na\nb\nc\nd\n", "u": "1\na\nb\nc\nd\n", "flake.lock": "{}\n", **(more or {})}
        bare, heads = remote(tmp, name, base, {101: pr})
        src = tmp / f"{name}-src"
        git(src, "checkout", "-q", "main")
        m1 = commit(src, before, "main before the proof") if before else git(src, "rev-parse", "main")
        m2 = commit(src, main, "main moves")
        git(src, "push", "-q", str(bare), "main")
        gh_runs.unlink(missing_ok=True)
        nix_runs.unlink(missing_ok=True)
        (tmp / "devenv-runs").unlink(missing_ok=True)
        return prove(tmp, "nixos-config", bare, [101], [], ("--carry", old or m1[:12], *(
            () if head == "none" else ("--head", head or heads[101])))), m1, m2

    p, m1, m2 = carried("carry-apart", {"scripts/test-foo.py": "2\n"}, {"u": "2\n"})
    check("main moved on files apart from the PR's and its checks' inputs: the proof carries, no selected check "
          "runs, nor push-eval, the ratchet does, success names the new main and the old",
          (p.returncode, f"carried from main {m1[:12]}" in p.stdout, "needs proof on new main" in p.stdout,
           foo in p.stdout, "[devenv tasks run nixos:push-eval] rc=0" in p.stdout,
           "ratchet rc=0" in p.stdout, re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(main=\w+ "
                                                  r"from=\w+) ", gh_runs.read_text() if gh_runs.exists() else "")),
          (0, True, False, False, False, True, [("success", f"main={m2[:12]} from={m1[:12]}")]))
    for name, pr, main, what, before in (
            ("carry-same", {"scripts/test-foo.py": "2\na\nb\nc\nd\n"}, {"scripts/test-foo.py": "1\na\nb\nc\ne\n"},
             "a file the PR changes", None),
            ("carry-input", {"scripts/test-foo.py": "2\n"}, {"flake-modules/x-check.nix": module + "\n"},
             "the module of a check the PR's paths select", None),
            ("carry-lock", {"scripts/test-foo.py": "2\n"}, {"flake.lock": "{ }\n"}, "flake.lock under a selected check",
             None),
            ("carry-flake", {"scripts/test-foo.py": "2\n"}, {"flake.nix": "{ }\n"}, "flake.nix under a selected check",
             None),
            ("carry-revert", {"scripts/test-foo.py": "2\n"}, {"flake-modules/x-check.nix": module},
             "a selected check's input the proof's main changed and the new main reverted",
             {"flake-modules/x-check.nix": module + "\n"}),
            ("carry-base", {"scripts/test-foo.py": "2\na\nb\nc\nd\n"}, {"u": "2\n"},
             "a PR file main changed between the merge base and the proof's main", {"scripts/test-foo.py": "1\na\nb\nc\ne\n"}),
            ("carry-beside", {"scripts/test-foo.py": "2\n"}, {"scripts/other.py": "2\n"},
             "a .py file beside a PR file under a selected check", None)):
        p, m1, m2 = carried(name, pr, main, before=before)
        check(f"main moved on {what}: needs proof on new main and the full proof runs on the new main",
              (p.returncode, "needs proof on new main: " in p.stdout, "carried from" in p.stdout,
               foo in p.stdout,
               f"description=main={m2[:12]} tree=" in (gh_runs.read_text() if gh_runs.exists() else "")),
              (0, True, False, True, True))
    p, m1, m2 = carried("carry-plain", {"u": "2\na\nb\nc\nd\n"}, {"u": "1\na\nb\nc\ne\n"})
    check("main moved on a file the PR changes that selects no check: needs proof on new main, the full proof runs",
          (p.returncode, "needs proof on new main: since " in p.stdout and " main changed u of the PR's files" in p.stdout,
           "carried from" in p.stdout, f"description=main={m2[:12]} tree=" in (gh_runs.read_text() if gh_runs.exists()
                                                                               else "")), (0, True, False, True))
    p, m1, m2 = carried("carry-free", {"g": "1\n"}, {"flake.lock": "{ }\n", "scripts/test-foo.py": "3\n"})
    check("a PR that selects no check carries across a main move that leaves its own files, with no push-eval",
          (p.returncode, f"carried from main {m1[:12]}" in p.stdout, "[devenv tasks run nixos:push-eval] rc=0" in p.stdout),
          (0, True, False))
    for name, old, what in (("carry-unknown", "deadbeefdead", "a main this clone does not have"),
                            ("carry-sideways", "", "a main that is no ancestor of origin/main")):
        p, m1, m2 = carried(name, {"scripts/test-foo.py": "2\n"}, {"u": "2\n"}, old)
        if not old:
            src = tmp / f"{name}-src"
            git(src, "checkout", "-q", "--detach", m1)
            side = commit(src, {"u": "side\n"}, "a rewritten main")
            git(src, "push", "-q", str(tmp / f"{name}.git"), "HEAD:refs/heads/side")
            p = prove(tmp, "nixos-config", tmp / f"{name}.git", [101], [], ("--carry", side[:12], "--head", git(
                tmp / f"{name}.git", "rev-parse", "refs/pull/101/head")))
        check(f"{what} is unknown: needs proof on new main, the full proof runs",
              (p.returncode, "needs proof on new main: main " in p.stdout, "carried from" in p.stdout,
               foo in p.stdout), (0, True, False, True))
    for name, head, what in (("carry-moved", "b" * 40, "another head than the proved one"),
                             ("carry-headless", "none", "no proved head")):
        p, m1, m2 = carried(name, {"scripts/test-foo.py": "2\n"}, {"u": "2\n"}, head=head)
        check(f"a carry naming {what} is not carried: needs proof on new main, the full proof runs on the fetched head",
              (p.returncode, "needs proof on new main: the fetched head" in p.stdout, "carried from" in p.stdout,
               foo in p.stdout,
               f"description=main={m2[:12]} tree=" in (gh_runs.read_text() if gh_runs.exists() else "")),
              (0, True, False, True, True))
    for extra, what in ((("--carry", "xyz"), "a --carry that is no sha"), (("--carry", "a" * 12, "--pin"), "--carry with --pin"),
                        (("--head", "b" * 40), "--head without --carry"), (("--carry", "a" * 12, "--head", "b" * 12),
                                                                            "a --head that is no full sha")):
        p = prove(tmp, "nixos-config", bare, [35], [], extra)
        check(f"{what} exits 2", p.returncode, 2)
    pkg ="{\n  x = ''\n    ${../scripts/test-gen.py}\n  '';\n}\n"
    gen = "{\n  checks = lib.genAttrs hosts (h: 1) // {\n    baz = 2;\n  };\n}\n"
    bare, _ = remote(tmp, "mapped-more", {"scripts/lint_ratchet.py": "print('glue')\n", "scripts/test-gen.py": "1\n",
                                          "flake-modules/gen-check.nix": "{ checks = { }; }\n",
                                          "flake-modules/pkg.nix": pkg},
                     {51: {"flake-modules/gen-check.nix": gen}, 52: {"scripts/test-gen.py": "2\n"}})
    p = prove(tmp, "nixos-config", bare, [51], [])
    check("a check module that generates check names rebuilds each one flake-parts says it defines and passes",
          (p.returncode, "test flake-modules/gen-check.nix -> checks.x86_64-linux.baz, checks.x86_64-linux.gen-a, "
           "checks.x86_64-linux.gen-b" in p.stdout, unmerged(p.stdout)[-3:-2]), (0, True, ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", bare, [52], [])
    check("a test referenced outside any named check is unmapped",
          (p.returncode, "unmapped: scripts/test-gen.py" in p.stdout, ": built\n" in p.stdout), (0, True, False))
    devenv = ("{\n  qaTest =\n    gate \"qa-test\" [ ] ''\n      python scripts/test-qa.py\n    '';\n"
              "  otherTest =\n    gate \"other-test\" [ ] ''\n      # scripts/test-qa.py\n      python pkgs/lone/main.py\n"
              "    '';\n  tasks = {\n    \"nixos:other-test\" =\n      task \"the other test\" otherTest;\n"
              "    \"nixos:qa-test\" =\n      task \"the qa test\" qaTest;\n  };\n}\n")
    bare, _ = remote(tmp, "selects", {
        "scripts/lint_ratchet.py": "print('glue')\n", "pkgs/tool/main.py": "1\n", "pkgs/tool/old.py": "1\n",
        "pkgs/toolkit/main.py": "1\n", "pkgs/lone/main.py": "1\n", "scripts/test-fx.py": "1\n",
        "scripts/test-mix.py": "1\n", "modules/homelab/monitoring/dashboards/d2.json": "{}\n",
        "modules/homelab/monitoring/grafana.nix": "{ }\n",
        "flake-modules/tool-check.nix": "{\n  checks = {\n    tool = run ''\n      ${../pkgs/tool/package.nix}\n"
                                        "      ${../scripts/test-mix.py}\n    '';\n    kit = run ''\n"
                                        "      ${../pkgs/toolkit/package.nix}\n    '';\n  };\n}\n",
        "flake-modules/fx-check.nix": "{\n  checks = {\n    fx = test \"fx\" { };\n    fy = 1;\n  };\n}\n",
        "flake-modules/tokens-check.nix": "let\n  t = ../pkgs/tool/package.nix;\nin\n{\n  checks = {\n    tokens = 1;\n"
                                          "    other = 2;\n  };\n}\n",
        "flake-modules/pkgs.nix": "{\n  x = ../pkgs/lone/package.nix;\n  y = ../scripts/test-mix.py;\n}\n",
        "modules/homelab/monitoring/rules/a.yaml": "1\n", "modules/homelab/monitoring/dashboards/d.json": "{}\n",
        "devenv.nix": devenv, "scripts/test-qa.py": "1\n", "flake-modules/live-checks.nix": "{ flake.liveChecks = { }; }\n",
        "modules/x.nix": "{ }\n"},
        {81: {"pkgs/tool/main.py": "2\n"}, 82: {"modules/homelab/monitoring/rules/a.yaml": "2\n"},
         83: {"modules/homelab/monitoring/dashboards/d.json": "{ }\n"}, 84: {"scripts/test-qa.py": "2\n"},
         85: {"flake-modules/live-checks.nix": "{ flake.liveChecks.h.n = 1; }\n"},
         86: {"modules/x.nix": "{ x = 1; }\n", "pkgs/lone/main.py": "2\n",
              "modules/homelab/monitoring/grafana.nix": "{ x = 1; }\n"},
         87: {"pkgs/tool/old.py": None, "modules/homelab/monitoring/dashboards/d2.json": None},
         88: {"scripts/test-fx.py": "2\n"}, 89: {"scripts/test-mix.py": "2\n"}})

    def batched(out: str) -> list[str]:
        return sorted(re.findall(r"^checks\.x86_64-linux\.([a-z-]+): built$", out, re.M))

    def built(out: str) -> list[str]:
        return sorted(re.findall(r"^checks\.x86_64-linux\.([a-z-]+): \w+$", out, re.M))

    p = prove(tmp, "nixos-config", bare, [81], [])
    check("a pkgs/<name>/ source rebuilds every check whose module names the directory, all of a module's when "
          "named outside any check, and passes", (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]),
          (0, ["other", "tokens", "tool"], ["verdict: PASS"]))
    monitoring = ["grafana-alert-limits", "grafana-dashboard-removal", "grafana-dashboards", "grafana-workers",
                  "monitoring-rules-tests"]
    for n, what in ((82, "a rules"), (83, "a dashboard")):
        p = prove(tmp, "nixos-config", bare, [n], [])
        check(f"{what} file rebuilds monitoring-rules-tests and the grafana checks and passes",
              (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]), (0, monitoring, ["verdict: PASS"]))
    (tmp / "devenv-runs").unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [84], [])
    check("a scripts/test-* file only a devenv task runs runs that task, not one naming it in a comment, and passes",
          (p.returncode, "nixos:other-test" in p.stdout, "test scripts/test-qa.py -> devenv tasks run nixos:qa-test" in p.stdout,
           re.search(r"^\[timeout -k 30 1500 devenv tasks run nixos:qa-test\] rc=0$", p.stdout, re.M) is not None,
           "tasks run nixos:qa-test" in (tmp / "devenv-runs").read_text(), unmerged(p.stdout)[-3:-2]),
          (0, False, True, True, True, ["verdict: PASS"]))
    nix_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [85], [])
    check("flake-modules/live-checks.nix builds the liveChecks packages and passes",
          (p.returncode, "test flake-modules/live-checks.nix -> the liveChecks packages" in p.stdout,
           "build --no-link .#liveChecks.h.n" in nix_runs.read_text().splitlines(), unmerged(p.stdout)[-3:-2]),
          (0, True, True, ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", bare, [86], [])
    check("a source file no check names, or named only outside any check, selects nothing and is no UNKNOWN",
          (p.returncode, built(p.stdout), "unmapped" in p.stdout, "-test" in p.stdout,
           unmerged(p.stdout)[-3:-2]), (0, [], False, False, ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", bare, [87], [])
    check("a deleted pkgs source and a deleted dashboard still rebuild what reads them",
          (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]),
          (0, sorted(["other", "tokens", "tool", *monitoring]), ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", bare, [88], [])
    check("a scripts/test-NAME.py rebuilds the check written test \"NAME\", not its module's others",
          (p.returncode, built(p.stdout)), (0, ["fx"]))
    p = prove(tmp, "nixos-config", bare, [89], [])
    check("a test named inside a check and also outside any check is unmapped",
          (p.returncode, "unmapped: scripts/test-mix.py" in p.stdout, built(p.stdout)), (0, True, []))
    defs.write_text(defs_of({**owners, "check-out-constant-check": ["check-out-constant"], "new-check": ["newc"]}))
    scanned, _ = remote(tmp, "scanned", {"scripts/lint_ratchet.py": "print('glue')\n", "lib/a.nix": "1\n",
                                      "lib/b.nix": "1\n", "flake-modules/deploy.nix": "{ }\n",
                                      "flake-modules/check-out-constant-check.nix": "{ checks.check-out-constant = 1; }\n",
                                      "pkgs/tool/main.py": "1\n", "flake-modules/tool-check.nix":
                                      "{\n  checks = {\n    tool = run ''\n      ${../pkgs/tool/package.nix}\n"
                                      "    '';\n    kit = 1;\n  };\n}\n"},
                     {91: {"flake-modules/new-check.nix": "{\n  checks = {\n    newc = 1;\n  };\n}\n"},
                      92: {"lib/a.nix": "2\n"}, 93: {"flake-modules/deploy.nix": "{ x = 1; }\n"},
                      94: {"lib/b.nix": None}, 95: {"pkgs/tool/main.py": "2\n"},
                      96: {"flake-modules/foo-test.nix": "{ }\n"},
                      97: {"flake-modules/check-out-constant-check.nix": "{ checks.check-out-constant = 2; }\n"}})
    for n, what, want in ((91, "a new *-check.nix", ["check-out-constant", "newc"]),
                          (92, "a lib/ file", ["check-out-constant"]),
                          (93, "a flake-modules file that defines no check", ["check-out-constant"])):
        p = prove(tmp, "nixos-config", scanned, [n], [])
        check(f"{what} also rebuilds check-out-constant, which scans it, and passes",
              (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]), (0, want, ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", scanned, [94], [])
    check("a deleted lib/ file leaves check-out-constant nothing to scan and selects nothing",
          (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]), (0, [], ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", scanned, [95], [])
    check("a scanned-for check never selects for a file outside flake-modules and lib",
          (p.returncode, built(p.stdout)), (0, ["tool"]))
    p = prove(tmp, "nixos-config", scanned, [97], [])
    check("check-out-constant's own module rebuilds it and passes",
          (p.returncode, built(p.stdout), unmerged(p.stdout)[-3:-2]), (0, ["check-out-constant"], ["verdict: PASS"]))
    p = prove(tmp, "nixos-config", scanned, [96], [])
    check("a test module that selects only check-out-constant is unmapped, never PASS",
          (p.returncode, "unmapped: flake-modules/foo-test.nix" in p.stdout, built(p.stdout),
           unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN")), (0, True, [], True))
    defs.write_text(defs_of({**owners, "grafana-dashboards-check": ["grafana-dashboards", "grafana-dashboard-removal",
                                                                   "grafana-alert-limits"]}))
    p = prove(tmp, "nixos-config", bare, [82], [])
    defs.write_text(defs_of(owners))
    check("a rules file whose monitoring check no longer exists is unmapped, never a smaller PASS",
          (p.returncode, "grafana-workers (no check)" in p.stdout, unmerged(p.stdout)[-3:-2][0].startswith(
              "verdict: UNKNOWN")), (0, True, True))
    def packages(out: str) -> list[str]:
        return sorted(re.findall(r"^legacyPackages\.x86_64-linux\.pkgsDir\.([a-z-]+): \w+$", out, re.M))

    pkgs_dir = "{\n  perSystem = { ... }: {\n    # checks.x86_64-linux.pkgs-dir-x86_64-linux reads it\n    x = 1;\n  };\n}\n"
    flake = ('{\n  inputs = {\n    nixpkgs.url = "github:a/b";\n\n    nur = {\n      url = "github:c/d";\n    };\n  };\n\n'
             '  outputs = inputs: { };\n}\n')
    hosts = ("{\n  checks = {\n    hosts = run ''\n      ${config.flake.nixosConfigurations.a.config.x}\n    '';\n"
             "    lane = lib.splitString \"\\n\" (builtins.readFile ../flake.nix);\n  };\n}\n")
    defs.write_text(defs_of({"check-out-constant-check": ["check-out-constant"], "hosts-check": ["hosts", "lane"],
                             "tool-check": ["tool", "kit"], "extra-check": ["extra"]}))
    pkgbase = {"scripts/lint_ratchet.py": "print('glue')\n", "flake.nix": flake, "flake-modules/pkgs-dir.nix": pkgs_dir,
               "flake-modules/overlays.nix": "{ }\n", "flake-modules/hosts-check.nix": hosts,
               "flake-modules/extra-check.nix": "{ checks.extra = [ ../my-flake.nix ../flake.nix-x ]; }\n", "pkgs/tool/package.nix": "1\n",
               "flake-modules/tool-check.nix": "{\n  checks = {\n    tool = run ''\n      ${../pkgs/tool/package.nix}\n"
                                               "    '';\n    kit = 1;\n  };\n}\n"}
    pkgbare, _ = remote(tmp, "pkgs-dir", pkgbase, {
        61: {"flake-modules/pkgs-dir.nix": pkgs_dir.replace("x = 1", "x = 2"), "pkgs/artex/package.nix": "1\n"},
        62: {"pkgs/tool/package.nix": "2\n"}})
    pkgs_head.write_text('{"artex": "/nix/store/a.drv", "tool": "/nix/store/t.drv"}\n')
    p = prove(tmp, "nixos-config", pkgbare, [61], [])
    check("flake-modules/pkgs-dir.nix and a new pkgs/<name>/ build each package new or changed against main, "
          "check-out-constant too, and pass",
          (p.returncode, packages(p.stdout), built(p.stdout), "unmapped" in p.stdout, unmerged(p.stdout)[-3:-2]),
          (0, ["artex"], ["check-out-constant"], False, ["verdict: PASS"]))
    pkgs_head.write_text('{"tool": "/nix/store/t2.drv"}\n')
    p = prove(tmp, "nixos-config", pkgbare, [62], [])
    check("a pkgs/<name>/ file builds its changed package beside the checks that name it",
          (p.returncode, packages(p.stdout), built(p.stdout), unmerged(p.stdout)[-3:-2]),
          (0, ["tool"], ["tool"], ["verdict: PASS"]))
    pkgs_head.write_text('{"tool": "/nix/store/t2.drv"}\n')
    for name, pr, main, what in (
            ("carry-pkg", {"pkgs/tool/package.nix": "2\n"}, {"pkgs/other/main.py": "1\n"},
             "a pkgsDir file under a selected package"),
            ("carry-devenv", {"scripts/test-qa.py": "2\n"}, {"devenv.nix": devenv + "\n"},
             "devenv.nix under a selected devenv task"),
            ("carry-devenv-lock", {"scripts/test-qa.py": "2\n"}, {"devenv.lock": "2\n"},
             "devenv.lock under a selected devenv task"),
            ("carry-devenv-yaml", {"scripts/test-qa.py": "2\n"}, {"devenv.yaml": "2\n"},
             "devenv.yaml under a selected devenv task"),
            ("carry-import", {"pkgs/tool/package.nix": "2\n"}, {"scripts/helper.py": "2\n"},
             "a scripts/ module a tracked file imports, under a selected package")):
        p, m1, m2 = carried(name, pr, main, more={"pkgs/tool/package.nix": "1\n", "devenv.nix": devenv,
                                                  "scripts/test-qa.py": "1\n", "devenv.lock": "1\n",
                                                  "devenv.yaml": "1\n", "pkgs/tool/main.py": "import helper\n",
                                                  "scripts/helper.py": "1\n"})
        check(f"main moved on {what}: needs proof on new main and the full proof runs on the new main",
              (p.returncode, "needs proof on new main: since " in p.stdout, "carried from" in p.stdout,
               f"description=main={m2[:12]} tree=" in (gh_runs.read_text() if gh_runs.exists() else "")),
              (0, True, False, True))
    p, m1, m2 = carried("carry-lone", {"pkgs/tool/package.nix": "2\n"}, {"scripts/lone.py": "2\n"},
                        more={"pkgs/tool/package.nix": "1\n", "pkgs/tool/main.py": "import helper\n",
                              "scripts/helper.py": "1\n", "scripts/lone.py": "1\n"})
    check("main moved on a scripts/ file no tracked file imports and beside no PR file: the selected package's proof "
          "carries", (p.returncode, f"carried from main {m1[:12]}" in p.stdout), (0, True))
    pkgs_head.write_text('{"tool": "/nix/store/t.drv"}\n')
    p = prove(tmp, "nixos-config", pkgbare, [61], [])
    check("pkgs-dir.nix with no package drvPath moved builds no package and passes on check-out-constant",
          (p.returncode, packages(p.stdout), built(p.stdout), unmerged(p.stdout)[-3:-2]),
          (0, [], ["check-out-constant"], ["verdict: PASS"]))
    for text, what in (("", "fails"), ('{"artex": "/nix/store/a.drv"}\n', "prints drvPaths and then fails")):
        pkgs_fail.write_text(text)
        p = prove(tmp, "nixos-config", pkgbare, [61], [])
        check(f"a pkgsDir eval that {what} leaves each pkgs file unmapped, the verdict UNKNOWN, never PASS",
              (p.returncode, "unmapped: flake-modules/pkgs-dir.nix (the pkgsDir drvPaths did not evaluate)" in p.stdout,
               "unmapped: pkgs/artex/package.nix" in p.stdout, packages(p.stdout),
               unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN")), (0, True, True, [], True))
    pkgs_fail.unlink()
    defs.write_text(defs_of(owners))
    live_empty.touch()
    nix_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [85], [])
    live_empty.unlink()
    check("an empty liveChecks builds nothing, never the default package",
          (p.returncode, [ln for ln in nix_runs.read_text().splitlines() if ln.startswith("build")]), (0, []))
    nix_runs.unlink(missing_ok=True)
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}echo \"$*\" >> {nix_runs}\n"
                                     f"[ \"$1\" = eval ] && cat {defs}\nexit 0\n")
    gh_runs.unlink(missing_ok=True)
    store_runs.unlink(missing_ok=True)
    (tmp / "store-valid").write_text("foo\n")
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [])
    (tmp / "store-valid").unlink()
    check("a check already in the store counts as run, never rebuilt, the status saying reused=1 (#2501)",
          (p.returncode, [r.split()[:3] for r in store_runs.read_text().splitlines()] if store_runs.exists() else None,
           f"{foo}reused" in p.stdout.splitlines(), unmerged(p.stdout)[-3:-2],
           re.findall(r"state=(\w+) .* built=(\d+) reused=(\d+)", gh_runs.read_text()) if gh_runs.exists() else None),
          (0, [["eval", "free", "--option"], ["store", "free", "--check-validity"]], True, ["verdict: PASS"],
           [("success", "0", "1")]))
    for what, flag, want in (("a failed validity query before the build builds every check, none reused", "store-fail-pre",
                              (0, True, ["verdict: PASS"], [("success", "1", "0")])),
                             ("a failed validity query after a build with rc 0 fails every built check, named failed=foo",
                              "store-fail-post", (1, True, ["verdict: FAIL"], [("failure", "0", "0")]))):
        (tmp / "store-valid").write_text("" if want[0] else "foo\n")
        (tmp / flag).touch()
        gh_runs.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [])
        (tmp / flag).unlink()
        (tmp / "store-valid").unlink()
        check(what, (p.returncode, f"{foo}{'FAILED' if want[0] else 'built'}" in p.stdout.splitlines(),
                     unmerged(p.stdout)[-3:-2], re.findall(r"state=(\w+) .* built=(\d+) reused=(\d+)", gh_runs.read_text())
                     if gh_runs.exists() else None), want)
        if want[0]:
            check(f"{what}: the status description", re.findall(r" failed=(\S+)", gh_runs.read_text()), ["foo"])
    for flag in ("outputs-fail", "outputs-timeout"):
        (tmp / flag).write_text("")
        gh_runs.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [])
        (tmp / flag).unlink()
        check(f"an eval chunk that {'fails' if flag == 'outputs-fail' else 'times out'} leaves its checks UNKNOWN, "
              "never failed=, the status UNKNOWN (#2532)",
              (p.returncode, f"{foo}UNKNOWN" in p.stdout.splitlines(), unmerged(p.stdout)[-3:-2],
               re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(UNKNOWN) ", gh_runs.read_text())
               if gh_runs.exists() else None, "failed=" in (gh_runs.read_text() if gh_runs.exists() else "")),
              (0, True, ["verdict: UNKNOWN, not run: checks.x86_64-linux.foo, whose eval failed or timed out; --check ran: "
                         "none"], [("failure", "UNKNOWN")], False))
    (tmp / "outputs-fail").touch()
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [35, 36], [], ("--batch",))
    (tmp / "outputs-fail").unlink()
    check("a batch part whose eval is UNKNOWN is posted UNKNOWN on each member, never split (#2532)",
          (p.returncode, "split in two" in p.stdout, p.stdout.count("batch: proving"),
           re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(UNKNOWN) .* batch=(\d+)$",
                      gh_runs.read_text(), re.M) if gh_runs.exists() else None),
          (0, False, 1, [("failure", "UNKNOWN", "2")] * 2))
    devenv_sh = (tmp / "bin" / "devenv").read_text()
    pe_runs, pe_hang = tmp / "pe-runs", tmp / "pe-hang"
    (tmp / "bin" / "devenv").write_text(f"#!/bin/sh\necho \"$*\" >> {tmp / 'devenv-runs'}\ncase \"$*\" in *push-eval*) "
                                        f"echo pe >> {pe_runs}; [ -e {pe_hang} ] && exec sleep 20; exec sleep 3;; esac\n")
    bare, heads = remote(tmp, "pe", {"scripts/lint_ratchet.py": "print('glue')\n", "flake-modules/x-check.nix": module,
                                     "scripts/test-foo.py": "1\n", "flake-modules/baz-vm-check.nix": "{\n  baz = 1;\n}\n"},
                         {91: {"scripts/test-foo.py": "2\n"}, 92: {"g": "1\n"}, 93: {"h": "1\n"},
                          94: {"flake.lock": "{}\n"}, 95: {"flake-modules/baz-vm-check.nix": "{\n  baz = 2;\n}\n"},
                          96: {"flake.lock": "[]\n"}})
    nix_sh = (tmp / "bin" / "nix").read_text()
    (tmp / "bin" / "nix").write_text("#!/bin/sh\ncase \"$*\" in *\"c: c.drvPath\"*) echo '{}'; exit 0;; esac\n"
                                     + nix_sh.removeprefix("#!/bin/sh\n"))

    def pe_posted() -> list[tuple[str, str, str, str]]:
        return re.findall(r"statuses/([0-9a-f]{40}) -f state=(\w+) -f context=prove/pr-plus-main -f "
                          r"description=(UNKNOWN |TIMEOUT )?main=\S+ tree=\S+ (\d+)s", gh_runs.read_text()) \
            if gh_runs.exists() else []

    gh_runs.unlink(missing_ok=True)
    pe_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [91, 92, 93, 94], [], ("--batch",))
    out = p.stdout
    check("batch: a 4-PR part with one flake.lock PR runs push-eval once, before the part and outside its time "
          "(#2552)",
          (p.returncode, pe_runs.read_text().count("pe") if pe_runs.exists() else None,
           "batch: [devenv tasks run nixos:push-eval] on main and #94 rc=0" in out,
           out.find("push-eval] on main") < out.find("batch: proving #91 #92 #93 #94"),
           [(h, st, u, int(sec) < 3) for h, st, u, sec in pe_posted()]),
          (0, 1, True, True, [(heads[n], "success", "", True) for n in (91, 92, 93, 94)]))
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [94, 96], [], ("--batch",))
    check("batch: a flake.lock PR set aside by a conflict while push-eval passes is UNKNOWN for that reason only (#2562)",
          (p.returncode, re.findall(r"statuses/([0-9a-f]{40}) .* push-eval=(.*)$", gh_runs.read_text(), re.M)
           if gh_runs.exists() else None),
          (0, [(heads[96], "a conflict, set aside")]))
    pe_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [91, 92, 95], [], ("--batch",))
    check("batch: a batch whose only flake-modules PR changes no flake.nix or flake.lock runs no push-eval (#2562)",
          (p.returncode, pe_runs.exists(), "push-eval skipped, no PR changes flake.nix or flake.lock" in p.stdout),
          (0, False, True))
    pe_hang.touch()
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [91, 92, 93, 94], [], ("--batch", "--total", "5"))
    pe_hang.unlink()
    check("batch: a push-eval timeout posts UNKNOWN on the selecting PR only, never failed=, the part still proved "
          "(#2552)",
          (p.returncode, "(its own time limit)" in p.stdout, "push-eval UNKNOWN for #94" in p.stdout,
           [(h, st, u) for h, st, u, _ in pe_posted()],
           "failed=" in (gh_runs.read_text() if gh_runs.exists() else "")),
          (0, True, True, [*((heads[n], "success", "") for n in (91, 92, 93)), (heads[94], "failure", "UNKNOWN ")],
           False))
    check("batch: a push-eval timeout names its reason at the end of the UNKNOWN status (#2562)",
          re.findall(r"description=UNKNOWN .* batch=4 push-eval=(.*)$", gh_runs.read_text(), re.M)
          if gh_runs.exists() else None, ["timeout"])
    (tmp / "bin" / "devenv").write_text("#!/bin/sh\ncase \"$*\" in *push-eval*) for i in $(seq 1 40); do "
                                        "echo \"pe line $i\"; done; exit 1;; esac\n")
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", bare, [91, 94], [], ("--batch",))
    check("batch: a failed push-eval prints its last 30 lines and posts UNKNOWN with a short reason on its PR only (#2562)",
          (p.returncode, "pe line 11" in p.stdout.splitlines(), "pe line 10" in p.stdout.splitlines(),
           "pe line 40" in p.stdout.splitlines(), [(h, st, u) for h, st, u, _ in pe_posted()],
           re.findall(r"description=UNKNOWN .* batch=2 push-eval=(.*)$", gh_runs.read_text(), re.M)
           if gh_runs.exists() else None, " prs=2 batch=1 " in p.stdout.splitlines()[-1]),
          (0, True, False, True, [(heads[91], "success", ""), (heads[94], "failure", "UNKNOWN ")], ["rc=1 pe line 40"], True))
    (tmp / "bin" / "nix").write_text(nix_sh)
    (tmp / "bin" / "devenv").write_text(devenv_sh)
    for what, flag, names in (("a check whose eval throws", "outputs-null", "foo\n"),
                              ("a check whose build fails", "build-broken", "foo\n")):
        (tmp / flag).write_text(names)
        gh_runs.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [])
        (tmp / flag).unlink()
        check(f"{what} fails the proof, the status naming it failed=foo",
              (p.returncode, f"{foo}FAILED" in p.stdout.splitlines(), unmerged(p.stdout)[-3:-2],
               re.findall(r"state=(\w+) .* built=(\d+) reused=(\d+) failed=(\S+)", gh_runs.read_text())
               if gh_runs.exists() else None), (1, True, ["verdict: FAIL"], [("failure", "0", "0", "foo")]))
    (tmp / "build-broken").write_text("foo\n")
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [], ("--batch",))
    (tmp / "build-broken").unlink()
    desc = gh_runs.read_text().split("description=", 1)[1].rstrip("\n") if gh_runs.exists() else ""
    check("a batch proof with a failing check names it before batch=, a status the picker's PROOF reads",
          (p.returncode, desc.endswith(" failed=foo batch=1"), bool(pick.PROOF.fullmatch(desc))), (1, True, True))
    (tmp / "build-broken").write_text("foo\n")
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [39], [], ("--batch",))
    (tmp / "build-broken").unlink()
    last = re.fullmatch(r"prove-pr: rc=1 main=[0-9a-f]{12} seconds=\d+ prs=1 batch=1 hosts_evaluated=\d+ "
                        r"hosts_reused=\d+ built=(\d+) tree_reused=0", p.stdout.splitlines()[-1] if p.stdout else "")
    check("a batch proof that builds bar and fails foo counts one built in its last line (#2681)",
          (p.returncode, "checks.x86_64-linux.bar: built" in p.stdout, last and last.group(1)), (1, True, "1"))
    pidfile = tmp / "nix-build-pid"
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}case \"$1\" in\neval) cat {defs};;\nesac\n")
    (tmp / "build-hang").touch()
    start = time.monotonic()
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [], ("--timeout", "2"))
    took = time.monotonic() - start
    pid = int(pidfile.read_text()) if pidfile.exists() else 0
    deadline = time.monotonic() + 5
    while pid and Path(f"/proc/{pid}").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    with open(tmp / "heavy.lock") as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            free = True
        except BlockingIOError:
            free = False
    check("a hung test check is bounded: rc 124 printed as a timeout, the proof fails",
          (p.returncode, re.search(r"^\[nix build --no-link --keep-going of 1 unbuilt\] rc=124 \(timed out after 2 s\)$",
                                   p.stdout, re.M) is not None,
           unmerged(p.stdout)[-3:-2], took < 25), (1, True, ["verdict: FAIL"], True))
    check("on timeout the child nix build is terminated and the heavy lock released",
          (pid > 0, pid > 0 and Path(f"/proc/{pid}").exists(), free), (True, False, True))
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [39], [], ("--timeout", "2"))
    bound = tmp / "nix-build-bound"
    check("two unbuilt checks bound their one build by --timeout per check",
          (p.returncode, re.search(r"^\[nix build --no-link --keep-going of 2 unbuilt\] rc=124 \(timed out after 4 s\)$",
                                   p.stdout, re.M) is not None, bound.read_text() if bound.exists() else None),
          (1, True, "4"))
    for extra in ((), ("--keep-going",)):
        pidfile.unlink(missing_ok=True)
        gh_runs.unlink(missing_ok=True)
        marker = tmp / "after-total"
        marker.unlink(missing_ok=True)
        start = time.monotonic()
        p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [f"touch {marker}"], ("--total", "2", *extra))
        took = time.monotonic() - start
        pid = int(pidfile.read_text()) if pidfile.exists() else 0
        deadline = time.monotonic() + 5
        while pid and Path(f"/proc/{pid}").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        check(f"a proof past --total{' with --keep-going' if extra else ''} stops, kills its build, skips push-eval and "
              "the --check and posts failure naming the timeout (#2501)",
              (p.returncode, "stopped: the proof's total time limit was hit" in p.stdout,
               "[devenv tasks run nixos:push-eval]" in p.stdout, marker.exists(),
               pid > 0 and Path(f"/proc/{pid}").exists(), took < 25,
               [bool(re.fullmatch(r"state=failure -f context=prove/pr-plus-main -f description=TIMEOUT total=2s main="
                                   rf"{git(tmp / 'mapped.git', 'rev-parse', 'main')[:12]} tree=[0-9a-f]{{12}} \d+s built=0 reused=0 failed=foo",
                                   r.split(" -f ", 1)[1])) for r in gh_runs.read_text().splitlines()]
               if gh_runs.exists() else None), (1, True, False, False, False, True, [True]))
    (tmp / "build-hang").unlink()
    (tmp / "bin" / "nix").write_text("#!/bin/sh\necho boom >&2\nexit 5\n")
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [])
    check("a failed check-definition eval fails the proof, and a PR off the flake runs no push-eval",
          (p.returncode, re.search(r"definitionsWithLocations'\] rc=5$", p.stdout, re.M) is not None,
           "[devenv tasks run nixos:push-eval]" in p.stdout, "a selection eval; not run: 'devenv tasks run "
           "nixos:push-eval'" in p.stdout), (1, True, False, False))
    p = prove(tmp, "nixos-config", tmp / "mapped.git", [36], ["exit 124"])
    check("a --check exiting 124 is no test-check timeout", (p.returncode, "[exit 124] rc=124" in p.stdout.splitlines(),
                                                          "timed out" in p.stdout), (1, True, False))

    marker, flaky = tmp / "after-failure", tmp / "flaky-build"
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}case \"$1\" in\neval) cat {defs};;\nesac\n")
    (tmp / "build-fail").touch()
    stops = []
    for extra in ((), ("--keep-going",)):
        marker.unlink(missing_ok=True)
        p = prove(tmp, "nixos-config", tmp / "mapped.git", [35], [f"touch {marker}"], extra)
        out = unmerged(p.stdout)
        stop = [ln for ln in out if ln.startswith("stopped at the first failure")]
        stops += stop
        check(f"a failed test check {'with --keep-going still runs the rest' if extra else 'stops the proof'}",
              (p.returncode, marker.exists(), "[devenv tasks run nixos:push-eval] rc=0" in out, out[-3:-2], len(stop)),
              (1, bool(extra), False, ["verdict: FAIL"], 0 if extra else 1))
        check(f"a failed check prints its last 30 lines{' (--keep-going)' if extra else ''}",
              ("build line 11" in out, "build line 40" in out, "build line 10" in out), (True, True, False))
    (tmp / "build-fail").unlink()
    check("the stop names the check that failed", stops, ["stopped at the first failure, foo; --keep-going runs the rest"])
    nix_runs.unlink(missing_ok=True)
    every = sorted({n for v in owners.values() for n in v})
    drv_main, drv_head, fail_main, fail_head, hang = (tmp / k for k in ("drv-main", "drv-head", "fail-main", "fail-head",
                                                                         "hang"))
    drv_main.write_text(json.dumps({n: f"/nix/store/{n}.drv" for n in every}))
    drv_head.write_text(json.dumps({**{n: f"/nix/store/{n}{'-2' * (n not in ('kit', 'other'))}.drv" for n in every},
                                    "fresh": "/nix/store/fresh.drv"}))
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\n{HOSTS_SH}echo \"$*\" >> {nix_runs}\ncase \"$*\" in\n"
                                     f"*git+file*drvPath*) [ -e {fail_main} ] && exit 3; cat {drv_main};;\n"
                                     f"*drvPath*) [ -e {fail_head} ] && {{ echo evalboom >&2; exit 4; }}; [ -e {hang} ] && sleep 30; "
                                     f"cat {drv_head};;\neval*) cat {defs};;\nesac\nexit 0\n")
    flakes, _ = remote(tmp, "flakes", {"scripts/lint_ratchet.py": "print('glue')\n", "flake-modules/x-check.nix": module,
                                       "scripts/test-foo.py": "1\n", "flake.nix": "{ }\n", "flake.lock": "{}\n",
                                       "pkgs/tool/main.py": "1\n", "flake-modules/tool-check.nix":
                                       "{\n  checks = {\n    tool = run ''\n      ${../pkgs/tool/package.nix}\n"
                                       "    '';\n  };\n}\n"},
                       {101: {"flake.nix": "{ x = 1; }\n", "scripts/test-foo.py": "2\n"},
                        102: {"flake.lock": "{ }\n"}, 103: {"pkgs/tool/main.py": "2\n"}})
    moved = sorted([n for n in every if n not in ("kit", "other")] + ["fresh"])
    store_runs.unlink(missing_ok=True)
    (tmp / "store-valid").write_text("foo\n")
    p = prove(tmp, "nixos-config", flakes, [101], [])
    (tmp / "store-valid").unlink()
    out = unmerged(p.stdout)
    at = [next((i for i, ln in enumerate(out) if ln.startswith(k)), -1) for k in
          ("[nix eval of 6 of 15 selected outputs] rc=0", "[nix build --no-link --keep-going of 14 unbuilt] rc=0",
           "checks.x86_64-linux.foo: reused", "[devenv tasks run nixos:push-eval]")]
    builds = [ln for ln in store_runs.read_text().splitlines() if ln.startswith("build")]
    check("flake.nix with a test file: every selected check in one eval, the one in the store reused, the others "
          "whose drvPath moved in one build with no --rebuild, then push-eval",
          (p.returncode, built(p.stdout), batched(p.stdout), -1 not in at and at == sorted(at),
           [b for b in builds if "--rebuild" in b or "/foo.drv" in b], [len(b.split()) - 4 for b in builds], out[-3:-2]),
          (0, moved, [n for n in moved if n != "foo"], True, [], [len(moved) - 1], ["verdict: PASS"]))
    evals = [ln for ln in store_runs.read_text().splitlines() if ln.startswith("eval")]
    check("15 selected outputs evaluate in chunks of 6, each eval bounded at 600 s and run without the heavy lock (#2532)",
          ([len(re.findall(r'" = t [cp]\.', ln)) for ln in evals], [ln.split()[1] for ln in evals],
           (tmp / "eval-bounds").read_text().split()[-3:], sorted(ln.split()[0] for ln in out if " selected outputs] rc=" in ln)),
          ([6, 6, 3], ["free"] * 3, ["600"] * 3, ["[nix"] * 3))
    check("the drvPath diff evaluates main's rev and the tree, and names its count",
          ([ln.split("#")[0].rsplit("?rev=", 1)[-1] for ln in nix_runs.read_text().splitlines() if "drvPath" in ln],
           "flake: 15 of 17 checks' drvPath differ from main's" in out),
          ([git(flakes, "rev-parse", "main"), "eval --json ."], True))
    (tmp / "outputs-timeout").write_text("tool\n")
    gh_runs.unlink(missing_ok=True)
    store_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [101], [])
    (tmp / "outputs-timeout").unlink()
    lost = sorted(re.findall(r"^checks\.x86_64-linux\.([a-z-]+): UNKNOWN$", p.stdout, re.M))
    chunk = next((re.findall(r'"([^"]+)" = t [cp]\.', ln) for ln in store_runs.read_text().splitlines()
                  if ln.startswith("eval") and '"tool" = t' in ln), [])
    check("a chunk that times out leaves only its own checks UNKNOWN, the other chunks built, no failed= (#2532)",
          (p.returncode, lost == sorted(chunk) and "tool" in lost, len(batched(p.stdout)) + len(lost), "FAILED" in p.stdout,
           unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN"),
           "failed=" in (gh_runs.read_text() if gh_runs.exists() else "failed="),
           bool(re.search(r"state=failure -f context=prove/pr-plus-main -f description=UNKNOWN ",
                          gh_runs.read_text() if gh_runs.exists() else ""))),
          (0, True, len(moved), False, True, False, True))
    nix_runs.unlink(missing_ok=True)
    gh_runs.unlink(missing_ok=True)
    store_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [102], [])
    out, builds = unmerged(p.stdout), [ln for ln in store_runs.read_text().splitlines() if ln.startswith("build")]
    check("flake.lock selects the checks whose drvPath moved or is new, in one build with no --rebuild",
          (p.returncode, batched(p.stdout), [len(b.split()) - 4 for b in builds], any("--rebuild" in b for b in builds),
           out[-3:-2]), (0, moved, [len(moved)], False, ["verdict: PASS"]))
    check("each check the build made counts as built (#2501)",
          re.findall(r" built=(\d+) reused=(\d+)", gh_runs.read_text()) if gh_runs.exists() else None,
          [(str(len(moved)), "0")])
    (tmp / "build-broken").write_text("\n".join(moved))
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [102], [])
    (tmp / "build-broken").unlink()
    desc = gh_runs.read_text().split("description=", 1)[1].rstrip("\n") if gh_runs.exists() else ""
    named = re.search(r" failed=(\S+)$", desc)
    check("a status naming more failed checks than 140 characters hold names the first and counts the rest",
          (p.returncode, len(desc) <= 140, named and named.group(1).split(",")[:-1] == moved[:len(named.group(1).split(",")) - 1],
           named and named.group(1).rsplit(",", 1)[-1] == f"+{len(moved) - len(named.group(1).split(',')) + 1}",
           "built=0 reused=0 failed=" in desc), (1, True, True, True, True))
    drv_head.write_text(drv_main.read_text())
    gh_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [102], [])
    check("flake.lock that moves no check's drvPath runs push-eval in a single proof and builds nothing",
          (p.returncode, batched(p.stdout), "[devenv tasks run nixos:push-eval] rc=0" in p.stdout,
           "flake: 0 of 16 checks' drvPath differ from main's" in p.stdout, "push-eval skipped" in p.stdout),
          (0, [], True, True, False))
    check("a single proof that runs push-eval posts a status the picker's PROOF reads",
          bool(pick.PROOF.fullmatch(gh_runs.read_text().split("description=", 1)[1].rstrip("\n"))
               if gh_runs.exists() else ""), True)
    fail_main.touch()
    nix_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [102], [])
    unmapped = "unmapped: flake.lock (the checks' drvPaths did not evaluate)"
    check("a failed eval on main leaves flake.lock unmapped, skips the tree's eval and builds no check: UNKNOWN",
          (p.returncode, batched(p.stdout), unmapped in p.stdout, re.search(r"drvPath\)'\] rc=3$", p.stdout, re.M) is not None,
           len([ln for ln in nix_runs.read_text().splitlines() if "drvPath" in ln]),
           "[devenv tasks run nixos:push-eval] rc=0" in p.stdout, unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN")),
          (0, [], True, True, 1, True, True))
    fail_main.unlink()
    fail_head.touch()
    p = prove(tmp, "nixos-config", flakes, [102], [])
    check("a failed eval on the tree leaves flake.lock unmapped, never every check, never a FAIL with no check run",
          (p.returncode, batched(p.stdout), unmapped in p.stdout, "evalboom" in p.stdout,
           "stopped at the first failure" in p.stdout, unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN")),
          (0, [], True, True, False, True))
    store_runs.unlink(missing_ok=True)
    p = prove(tmp, "nixos-config", flakes, [101], [])
    check("a failed eval leaves flake.nix unmapped and still runs the check a changed test file selects",
          ("unmapped: flake.nix (the checks' drvPaths did not evaluate)" in p.stdout, "unmapped: scripts/test-foo.py"
           in p.stdout, [ln.split()[-1] for ln in store_runs.read_text().splitlines() if ln.startswith("build")]),
          (True, False, ["/nix/store/foo.drv^*"]))
    fail_head.unlink()
    hang.touch()
    p = prove(tmp, "nixos-config", flakes, [102], [], ("--timeout", "2"))
    check("a hung eval on the tree is killed at --timeout and leaves flake.lock unmapped",
          (p.returncode, re.search(r"drvPath\)'\] rc=124$", p.stdout, re.M) is not None, batched(p.stdout),
           unmapped in p.stdout, unmerged(p.stdout)[-3:-2][0].startswith("verdict: UNKNOWN")), (0, True, [], True, True))
    hang.unlink()
    p = prove(tmp, "nixos-config", flakes, [103], [])
    check("a source file's checks build without --rebuild", (p.returncode, batched(p.stdout),
                                                             "--rebuild" in p.stdout), (0, ["tool"], False))

    bare, _ = remote(tmp, "herman", {"h": "x\n"}, {41: {"i": "1\n"}})
    p = prove(tmp, "herman", bare, [41], [f"echo $CARGO_TARGET_DIR $CARGO_PROFILE_DEV_DEBUG > {tmp / 'env'}"])
    target = (tmp / "env").read_text().split() if (tmp / "env").exists() else []
    check("herman builds in a persistent per-host target dir", (p.returncode, target),
          (0, [str(tmp / "home" / ".cache" / "prove-pr" / "herman-target"), "0"]))
    p = prove(tmp, "herman", bare, [41], ["true"], ("--carry", "a" * 12))
    check("herman --carry has no path rules: needs proof on new main", (p.returncode, "herman has no path" in p.stdout), (0, True))

    p = prove(tmp, "../x", bare, [41], ["true"])
    check("a repo name with a path is refused", p.returncode, 2)

    lock, ran = tmp / "heavy.lock", tmp / "ran-under-own-lock"
    argv, env = argv_env(tmp, "herman", bare, [41], [f"touch {ran}"])
    start = time.monotonic()
    outer = subprocess.Popen(["flock", "-o", str(lock), *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, env=env, start_new_session=True)
    _, err = wait_group(outer, 10)
    check("under its caller's flock it exits 2 at once", (outer.returncode, time.monotonic() - start < 5), (2, True))
    check("the refusal names the lock and the ancestor pid", (str(lock) in err, f"pid {outer.pid}" in err),
          (True, True))
    check("nothing runs or is cloned under its caller's lock", (ran.exists(), list((tmp / "work").iterdir())),
          (False, []))

    held, release = tmp / "held", tmp / "release"
    holder = subprocess.Popen(["flock", str(lock), "sh", "-c",
                               f"touch {held}; while [ ! -e {release} ]; do sleep 0.1; done"], text=True,
                              start_new_session=True)
    deadline = time.monotonic() + 10
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    ran = tmp / "ran-after-release"
    argv, env = argv_env(tmp, "herman", bare, [41], [f"touch {ran}"])
    waiting = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                               start_new_session=True)
    time.sleep(2)
    check("a lock held by an unrelated process is a normal wait", (waiting.poll(), ran.exists()), (None, False))
    release.touch()
    wait_group(holder, 10)
    wait_group(waiting, 60)
    check("the run proceeds once the unrelated holder releases", (waiting.returncode, ran.exists()), (0, True))

    held, release, ran = tmp / "held-total", tmp / "release-total", tmp / "ran-past-total"
    holder = subprocess.Popen(["flock", str(lock), "sh", "-c",
                               f"touch {held}; while [ ! -e {release} ]; do sleep 0.1; done"], text=True,
                              start_new_session=True)
    deadline = time.monotonic() + 10
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    gh_runs.unlink(missing_ok=True)
    start = time.monotonic()
    p = prove(tmp, "herman", bare, [41], [f"touch {ran}"], ("--total", "2"))
    took = time.monotonic() - start
    release.touch()
    wait_group(holder, 10)
    check("the wait for a held heavy lock counts toward --total: the proof fails within seconds, posting TIMEOUT (#2501)",
          (p.returncode, took < 10, ran.exists(),
           re.findall(r"state=(\w+) -f context=prove/pr-plus-main -f description=(TIMEOUT total=2s) ",
                      gh_runs.read_text()) if gh_runs.exists() else None),
          (1, True, False, [("failure", "TIMEOUT total=2s")]))

    held, release, ran = tmp / "proof-held", tmp / "proof-release", tmp / "ran-second-proof"
    argv, env = argv_env(tmp, "herman", bare, [41], [f"touch {held}; while [ ! -e {release} ]; do sleep 0.1; done"])
    first = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                             start_new_session=True)
    deadline = time.monotonic() + 30
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    start = time.monotonic()
    p = prove(tmp, "herman", bare, [41], [f"touch {ran}"])
    check("a second proof on the host exits 7 at once",
          (held.exists(), p.returncode, time.monotonic() - start < 5), (True, 7, True))
    check("it says a proof is already running on this host",
          p.stdout.strip(), f"prove-pr: proof already running on {os.uname().nodename}")
    check("the second proof clones nothing, runs no check and leaves the first one's clone",
          (ran.exists(), [d.name for d in (tmp / "work").iterdir()]), (False, ["prove-herman-41"]))
    release.touch()
    wait_group(first, 60)
    p = prove(tmp, "herman", bare, [41], [f"touch {ran}"])
    check("the first proof ends green and the next one then runs", (first.returncode, p.returncode, ran.exists()),
          (0, 0, True))
    argv, env = argv_env(tmp, "herman", bare, [41], ["true"])
    argv[argv.index("--proof-lock") + 1] = str(tmp / "no-proof.lock")
    p = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60)
    check("a host without the proof lock file says so and proves unserialised",
          (p.returncode, "not serialised" in p.stderr, (tmp / "no-proof.lock").exists()), (0, True, False))

    herman_src, herman = tmp / "pinned-src", tmp / "pinned.git"
    git(tmp, "init", "-q", "-b", "main", str(herman_src))
    revs = [commit(herman_src, {"h": f"{i}\n"}, f"c{i}") for i in range(5)]
    git(herman_src, "checkout", "-q", "-b", "side")
    side = commit(herman_src, {"s": "1\n"}, "side")
    git(herman_src, "checkout", "-q", "main")
    commit(herman_src, {"h": "5\n"}, "c5")
    git(herman_src, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    git(tmp, "init", "-q", "--bare", "-b", "main", str(herman))
    git(herman_src, "push", "-q", str(herman), "main")
    url = "ssh://git@github.com/sammasak/herman"
    gitconfig = tmp / "gitconfig"
    gitconfig.write_text(f'[url "{herman}"]\n\tinsteadOf = {url}\n')

    def flake(rev: str, ref: str = "") -> str:
        return f'{{\n  inputs = {{\n    herman.url = "git+{url}?{ref}rev={rev}";\n    herman.flake = false;\n  }};\n}}\n'

    def lock(rev: str, nixpkgs: str = "n1", inner: str = "t1", at: str = url) -> str:
        return json.dumps({"root": "root", "version": 7, "nodes": {
            "root": {"inputs": {"herman": "herman", "nixpkgs": "nixpkgs"}},
            "herman": {"locked": {"ref": "refs/heads/main", "rev": rev, "type": "git", "url": at},
                       "original": {"type": "git", "url": at}},
            "nixpkgs": {"inputs": {"inner": "nixpkgs_2"}, "locked": {"rev": nixpkgs}},
            "nixpkgs_2": {"locked": {"rev": inner}}}}, indent=2) + "\n"

    heads = {n: f"{n}" * 40 for n in (5, 6, 7, 8)}
    graded = {5: [], 6: [], 7: [f"LGTM\nGrade: 6/10 (head {heads[7][:12]})", f"Grade: 10/10 (head {heads[7][:12]})\nEvidence: `t` -> ok"],
              8: [f"Grade: 10/10 (head {'f' * 12})"]}
    files = {5: ["src/a.rs"], 6: ["README.md", "docs/x.md"], 7: ["src/b.rs"], 8: ["src/c.rs"]}
    gh = {"api repos/sammasak/herman": {"fork": False}}
    for n, rev in zip((5, 6, 7, 8), revs[1:], strict=True):
        gh[f"api repos/sammasak/herman/commits/{rev}/pulls"] = [
            {"number": n, "merged_at": "2026-12-24T00:00:00Z", "merge_commit_sha": rev, "head": {"sha": heads[n]},
             "user": {"login": "sammasak"}}]
        gh[f"pr view {n} -R sammasak/herman --json comments,files"] = {
            "comments": [{"author": {"login": "sammasak"}, "body": b} for b in graded[n]], "files": [{"path": f} for f in files[n]]}
    (tmp / "gh.json").write_text(json.dumps(gh))
    (tmp / "bin" / "gh").write_text(f"#!{sys.executable}\nimport json, sys\nk = ' '.join(sys.argv[1:])\n"
                                    f"t = json.load(open({str(tmp / 'gh.json')!r}))\n"
                                    f"'/statuses/' in k and (open({str(gh_runs)!r}, 'a').write(k + '\\n'), sys.exit(0))\n"
                                    "k.endswith(' --jq .state') and (print('open'), sys.exit(0))\n"
                                    "sys.exit(f'gh: no fixture for {k}') if k not in t else print(json.dumps(t[k]))\n")
    (tmp / "bin" / "nix").write_text(f"#!/bin/sh\necho \"$*\" >> {tmp / 'nix-runs'}\n"
                                     "echo /nix/store/x-nixos-system-acer-swift.drv\n")
    for b in ("gh", "nix"):
        (tmp / "bin" / b).chmod(0o755)
    cfg, cfg_heads = remote(tmp, "pins", {"flake.nix": flake(revs[1]), "flake.lock": lock(revs[1])}, {
        61: {"flake.nix": flake(revs[4]), "flake.lock": lock(revs[4])},
        62: {"flake.nix": flake(revs[3]), "flake.lock": lock(revs[3], "n2")},
        63: {"flake.nix": flake(revs[3]), "flake.lock": lock(revs[3]), "other": "x\n"},
        64: {"flake.nix": flake(revs[0]), "flake.lock": lock(revs[0])},
        65: {"flake.nix": flake(revs[3]), "flake.lock": lock(revs[3])},
        66: {"flake.nix": flake(side), "flake.lock": lock(side)},
        68: {"flake.nix": flake(revs[3]), "flake.lock": lock(revs[3], inner="t2")},
        69: {"flake.lock": lock(revs[3])}})
    before = refs(cfg)
    dev, _ = remote(tmp, "pins-dev", {"flake.nix": flake(revs[1], "ref=dev&"), "flake.lock": lock(revs[1])},
                    {67: {"flake.nix": flake(revs[3], "ref=dev&"), "flake.lock": lock(revs[3])}})
    unpinned = f'{{\n  inputs = {{\n    herman.url = "git+{url}";\n    herman.flake = false;\n  }};\n}}\n'
    lockonly, _ = remote(tmp, "pins-lock", {"flake.nix": unpinned, "flake.lock": lock(revs[1])}, {
        71: {"flake.lock": lock(revs[3])},
        72: {"flake.lock": lock(revs[3], "n2")},
        73: {"flake.lock": lock(revs[3], inner="t2")},
        74: {"flake.lock": lock(revs[3], at="ssh://git@github.com/sammasak/other")},
        76: {"flake.lock": lock("main")}})

    def relock(rev: str, original: object) -> str:
        nodes = json.loads(lock(rev))
        nodes["nodes"]["herman"]["original"] = original
        return json.dumps(nodes, indent=2) + "\n"

    shapes = {77: {"type": "git", "url": url, "rev": revs[1]}, 78: "git+" + url}
    odd = {k: remote(tmp, f"pins-orig-{k}", {"flake.nix": unpinned, "flake.lock": relock(revs[1], o)},
                     {k: {"flake.lock": relock(revs[3], o)}})[0] for k, o in shapes.items()}
    foreign_url = "ssh://git@github.com/someone/herman"
    foreign_nix = unpinned.replace(url, foreign_url)
    foreign, _ = remote(tmp, "pins-foreign", {"flake.nix": foreign_nix, "flake.lock": lock(revs[1], at=foreign_url)},
                        {75: {"flake.lock": lock(revs[3], at=foreign_url)}})

    def pin(n: int, checks: tuple[str, ...] = (), at: Path = cfg, path: str = "") -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, "-I", str(SCRIPT), "--remote", str(at), "--workdir", str(tmp / "work"),
                "--lock", str(tmp / "heavy.lock"), "--proof-lock", str(tmp / "proof.lock"),
                *(a for c in checks for a in ("--check", c)), "nixos-config",
                "--pin", str(n)]
        env = {**GIT_ENV, "GIT_CONFIG_GLOBAL": str(gitconfig), "HOME": str(tmp / "home"),
               "PATH": path or f"{tmp / 'bin'}:{GIT_ENV['PATH']}"}
        return subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60)

    p = pin(65)
    out = p.stdout
    check("pin: a clean range exits 0", (p.returncode, p.stderr), (0, ""))
    p = pin(65, path=str(nogh))
    check("pin: a host without gh exits 2 before cloning, never 9, no traceback",
          (p.returncode, "this host has none" in p.stderr, "Traceback" in p.stderr, list((tmp / "work").iterdir())),
          (2, True, False, []))
    check("pin: posts success on the PR head", f"statuses/{cfg_heads[65]} -f state=success" in gh_runs.read_text(),
          True)
    check("pin: the input with old and new rev", f"herman {revs[1]} -> {revs[3]}" in out, True)
    check("pin: only the input's lock node and rev moved", "only flake.lock's herman node and its rev=" in out, True)
    check("pin: the ancestry fact", (f"git merge-base --is-ancestor {revs[1]} {revs[3]}` rc=0" in out,
                                     "on origin/main's first-parent history" in out), (True, True))
    check("pin: each range PR with its newest grade on its head, or prose-only",
          (f"#7 Grade: 10/10 (head {heads[7][:12]})" in out, "#6 prose-only" in out, "#5 " not in out),
          (True, True, True))
    check("pin: the consumer eval on the head and its rc",
          ("nix eval --raw .#nixosConfigurations.acer-swift.config.system.build.toplevel.drvPath` rc=0" in out,
           (tmp / "nix-runs").read_text() if (tmp / "nix-runs").exists() else None),
          (True, "eval --raw .#nixosConfigurations.acer-swift.config.system.build.toplevel.drvPath\n"))
    p = pin(61)
    check("pin: an ungraded PR exits 1 and is named", (p.returncode, "#8 no grade found on head" in p.stdout),
          (1, True))
    p = pin(64)
    check("pin: a backward move exits 1", (p.returncode, "is not an ancestor" in p.stdout), (1, True))
    p = pin(62)
    check("pin: a second lock node exits 1",
          (p.returncode, "moves a root input's lock other than herman's" in p.stdout), (1, True))
    p = pin(68)
    check("pin: a changed transitive lock node exits 1",
          (p.returncode, "changes a flake.lock node other than herman's own node herman" in p.stdout), (1, True))
    p = pin(63)
    check("pin: another file exits 2", (p.returncode, "not a pin bump" in p.stdout + p.stderr), (2, True))
    p = pin(65, ("exit 4",))
    check("pin: a failed eval exits 1", (p.returncode, "`exit 4` rc=4" in p.stdout), (1, True))
    p = pin(66)
    check("pin: a new rev off the input's first-parent main exits 1",
          (p.returncode, "is not on sammasak/herman origin/main's first-parent history" in p.stdout), (1, True))
    p = pin(67, at=dev)
    check("pin: an input pinned off main exits 1", (p.returncode, "is not a sammasak repository's main" in p.stdout),
          (1, True))

    p = pin(71, at=lockonly)
    out = p.stdout
    check("pin: a lock-only bump of an input without a rev exits 0", (p.returncode, p.stderr), (0, ""))
    check("pin: lock-only old and new rev come from the lock node", f"herman {revs[1]} -> {revs[3]}" in out, True)
    check("pin: lock-only names only the input's lock node",
          "only flake.lock's herman node changes; flake.nix pins no rev for it" in out, True)
    check("pin: lock-only keeps the ancestry and range facts",
          (f"git merge-base --is-ancestor {revs[1]} {revs[3]}` rc=0" in out,
           f"#7 Grade: 10/10 (head {heads[7][:12]})" in out, "#6 prose-only" in out), (True, True, True))
    check("pin: lock-only runs the consumer eval", "toplevel.drvPath` rc=0" in out, True)
    p = pin(72, at=lockonly)
    check("pin: a lock-only bump moving two root inputs is not a pin bump",
          (p.returncode, "moves 2 root inputs' lock nodes" in p.stdout), (2, True))
    p = pin(73, at=lockonly)
    check("pin: a lock-only bump with a changed transitive node exits 1",
          (p.returncode, "changes a flake.lock node other than herman's own node herman" in p.stdout), (1, True))
    p = pin(74, at=lockonly)
    check("pin: a lock-only move of the node to another repository is not a pin bump",
          (p.returncode, "not a pin bump" in p.stdout), (2, True))
    p = pin(75, at=foreign)
    check("pin: a lock-only bump of a non-sammasak input exits 1",
          (p.returncode, "is not a sammasak repository's main" in p.stdout), (1, True))
    for k, at, what in ((69, cfg, "of an input flake.nix pins by rev"), (76, lockonly, "to a rev that is not 40 hex"),
                        (77, odd[77], "of a node whose original has a rev"),
                        (78, odd[78], "of a node whose original is not a dict")):
        p = pin(k, at=at)
        check(f"pin: a lock-only bump {what} is not a pin bump", (p.returncode, "not a pin bump" in p.stdout,
              p.stderr), (2, True, ""))

    def pin_with(change: dict[str, object]) -> subprocess.CompletedProcess[str]:
        (tmp / "gh.json").write_text(json.dumps(copy.deepcopy(gh) | change))
        try:
            return pin(65)
        finally:
            (tmp / "gh.json").write_text(json.dumps(gh))

    view7 = gh["pr view 7 -R sammasak/herman --json comments,files"]
    p = pin_with({"pr view 7 -R sammasak/herman --json comments,files": {**view7, "comments": [
        {"author": {"login": "sammasak"}, "body": f"Grade: 10/10 (head {heads[7][:12]})"},
        {"author": {"login": "sammasak"}, "body": f"Grade: 6/10 (head {heads[7][:12]})"}]}})
    check("pin: a newest grade below 9 exits 1", (p.returncode, f"#7 Grade: 6/10 (head {heads[7][:12]}): below 9, "
                                                  "REFUSED" in p.stdout), (1, True))
    p = pin_with({"pr view 7 -R sammasak/herman --json comments,files": {**view7, "comments": [
        {"author": {"login": "sammasak"}, "body": f"Grade: 10/10 (head {heads[7][:12]})\nEvidence: ran it"}]}})
    check("pin: a range grade of 10 with no Evidence: line naming a result exits 1",
          (p.returncode, f"#7 Grade: 10/10 (head {heads[7][:12]}): no Evidence: line, REFUSED" in p.stdout), (1, True))
    p = pin_with({"pr view 7 -R sammasak/herman --json comments,files": {**view7, "comments": [
        {"author": {"login": "sammasak"}, "body": f"> Grade: 10/10 (head {heads[7][:12]})\nEvidence: `t` -> ok"}]}})
    check("pin: a quoted range grade is no grade",
          (p.returncode, f"#7 no grade found on head {heads[7][:12]}: REFUSED" in p.stdout), (1, True))
    p = pin_with({"pr view 7 -R sammasak/herman --json comments,files": {**view7, "comments": [
        {"author": {"login": "mallory"}, "body": f"Grade: 10/10 (head {heads[7][:12]})"},
        {"author": None, "body": f"Grade: 10/10 (head {heads[7][:12]})"},
        {"body": f"Grade: 10/10 (head {heads[7][:12]})"}]}})
    check("pin: a grade in another login's or an authorless comment is no grade",
          (p.returncode, f"#7 no grade found on head {heads[7][:12]}: REFUSED" in p.stdout), (1, True))
    pulls7 = gh[f"api repos/sammasak/herman/commits/{revs[3]}/pulls"]
    assert isinstance(pulls7, list)
    p = pin_with({f"api repos/sammasak/herman/commits/{revs[3]}/pulls": [{**pulls7[0], "user": {"login": "mallory"}}]})
    check("pin: a range commit merged only by another login's PR exits 1",
          (p.returncode, f"{revs[3][:12]} reached main without a PR: REFUSED" in p.stdout), (1, True))
    p = pin_with({f"api repos/sammasak/herman/commits/{revs[2]}/pulls": []})
    check("pin: a range commit without a PR exits 1",
          (p.returncode, f"{revs[2][:12]} reached main without a PR: REFUSED" in p.stdout), (1, True))
    p = pin_with({"pr view 6 -R sammasak/herman --json comments,files": {
        "comments": [], "files": [{"path": "fixtures/captures/msi/level1.txt"}]}})
    check("pin: an ungraded .txt fixture PR is not prose-only",
          (p.returncode, f"#6 no grade found on head {heads[6][:12]}: REFUSED" in p.stdout), (1, True))
    for kind, path in (("a skill", "skills/x/SKILL.md"), ("a root rule file", "global-context.md"),
                       ("a fixture .md", "fixtures-impact/include_targets/docs/guide.md"),
                       ("an agent file", ".claude/agents/x.md"), ("a nested CLAUDE.md", "docs/CLAUDE.md"),
                       ("a skill under docs", "docs/skills/x/SKILL.md"), ("an agent under docs", "docs/agents/x.md"),
                       ("a .claude file under docs", "docs/.claude/x.md")):
        p = pin_with({"pr view 6 -R sammasak/herman --json comments,files": {
            "comments": [], "files": [{"path": "README.md"}, {"path": path}]}})
        check(f"pin: an ungraded PR with {kind} is not prose-only",
              (p.returncode, f"#6 no grade found on head {heads[6][:12]}: REFUSED" in p.stdout), (1, True))
    real_git = shutil.which("git")
    (tmp / "bin" / "git").write_text(f'#!/bin/sh\ncase "$*" in *--reverse*) exit 128;; esac\nexec {real_git} "$@"\n')
    (tmp / "bin" / "git").chmod(0o755)
    p = pin(65)
    (tmp / "bin" / "git").unlink()
    check("pin: a failed range listing exits 1, never 0 commits",
          (p.returncode, "rev-list --first-parent" in p.stdout and "REFUSED" in p.stdout, "0 commits" in p.stdout),
          (1, True, False))
    gh["api repos/sammasak/herman"] = {"fork": True}
    (tmp / "gh.json").write_text(json.dumps(gh))
    p = pin(65)
    check("pin: a fork input exits 1", (p.returncode, "is a fork" in p.stdout), (1, True))
    p = pin(71, at=lockonly)
    check("pin: a lock-only bump of a fork exits 1", (p.returncode, "is a fork" in p.stdout), (1, True))
    check("pin: nothing pushed, the clones deleted", (refs(cfg), list((tmp / "work").iterdir())), (before, []))

sys.exit(1 if FAILED else 0)
