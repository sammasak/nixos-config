"""The night-quiet port beside this test (night-quiet.py), the night-quiet units' decision
(modules/core/power-schedule.nix), against a fake intel_pstate directory: which state each time of day gets for the
fleet's night (21:00-08:30, across midnight), on both sides of each edge, and for a night that does not wrap. Its CLI as
the shell version had it: QUIET_NOW and QUIET_SYSFS, empty counting as unset; exit 2 and the exact stderr line for a
time that is not HH:MM (each of now, start and end, checked in that order, all three before a night that starts where it
ends); exit 1, naming the path, when either file is not writable, checked for both before either is written; fewer than
three arguments, one usage line and exit 1. The clock is read in local time: the cases that read it run under a zone
offset from UTC, the rest under TZ=UTC. Under an audit hook that logs each open of the two files and swaps in other
values before each read: quiet writes no_turbo then max_perf_pct, day the reverse, each as one line, and stdout reads
both files back. The source: the env python3 shebang, stdlib only, nothing run as a process, no comments. The shell
version is gone and the units run the port under python3 -I, the option description and the assertion message naming it.
Every run has a timeout (TimeoutExpired is a FAIL). Nix-free; it must run as a non-root user, since a QUIET_SYSFS-unset case reaches the real
intel_pstate."""
import ast
import io
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import tokenize

from gate_probe import check, finish

HERE = pathlib.Path(__file__).resolve().parent
PORT = "night-quiet.py"
SCRIPT = HERE / PORT
REAL = "/sys/devices/system/cpu/intel_pstate"
TIMEOUT = 10
HUNG = []
FILES = ("no_turbo", "max_perf_pct")
SENTINEL = {"no_turbo": "7", "max_perf_pct": "42"}
HARNESS = """
import os, runpy, sys
script, sysfs, log = sys.argv[1], sys.argv[2], sys.argv[3]
fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
swap = {"no_turbo": "7\\n", "max_perf_pct": "42\\n"}
busy = []
def hook(event, args):
    if event != "open" or busy or isinstance(args[0], int):
        return
    path = os.path.abspath(os.fsdecode(os.fspath(args[0])))
    name = os.path.basename(path)
    if os.path.dirname(path) != sysfs or name not in swap:
        return
    mode, flags = args[1], args[2]
    writing = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(flags & (os.O_WRONLY | os.O_RDWR))
    busy.append(1)
    try:
        if writing:
            os.write(fd, ("W " + name + "\\n").encode())
        else:
            with open(path) as f:
                was = f.read()
            os.write(fd, ("R " + name + " " + repr(was) + "\\n").encode())
            with open(path, "w") as f:
                f.write(swap[name])
    finally:
        busy.pop()
sys.addaudithook(hook)
sys.argv = [script] + sys.argv[4:]
runpy.run_path(script, run_name="__main__")
"""


def spawn(argv, env, cwd=None):
    """One run with a timeout; after a run that timed out, the later runs are not started, each failing its check."""
    if HUNG:
        return None, "", f"not run: an earlier run of {PORT} timed out"
    try:
        r = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=cwd,
                           timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        HUNG.append(argv)
        check(False, f"{PORT} {argv[-3:]} finishes within {TIMEOUT}s (TimeoutExpired)")
        return None, "", ""
    return r.returncode, r.stdout, r.stderr


def run(now, start="21:00", end="08:30", pct="60", present=FILES, initial=("0", "100"), sysfs_env="fake",
        readonly=(), traced=False, tz="UTC"):
    """One run under TZ tz against a fake intel_pstate holding the files in present; now None leaves QUIET_NOW unset, sysfs_env
    "fake" points QUIET_SYSFS at it (cwd its parent), None leaves it unset, any other value is passed as is (cwd the
    fake itself, so a port that writes into the cwd changes the files). Returns rc, the files' state afterwards,
    stdout, stderr (the fake's path as $SYSFS) and the audit log (traced)."""
    with tempfile.TemporaryDirectory() as t:
        d = pathlib.Path(t) / "intel_pstate"
        d.mkdir()
        for f, value in zip(FILES, initial):
            if f in present:
                (d / f).write_text(value + "\n")
                if f in readonly:
                    (d / f).chmod(0o444)
        env = {"PATH": os.environ["PATH"], "TZ": tz}
        if now is not None:
            env["QUIET_NOW"] = now
        if sysfs_env == "fake":
            env["QUIET_SYSFS"] = str(d)
        elif sysfs_env is not None:
            env["QUIET_SYSFS"] = sysfs_env
        log = pathlib.Path(t) / "open.log"
        if traced:
            argv = [sys.executable, "-I", "-c", HARNESS, str(SCRIPT), str(d), str(log), start, end, pct]
        else:
            argv = [sys.executable, "-I", str(SCRIPT), start, end, pct]
        rc, out, err = spawn(argv, env, cwd=t if sysfs_env == "fake" else str(d))
        state = tuple((d / f).read_text() if (d / f).exists() else None for f in FILES)
        opens = log.read_text().splitlines() if log.exists() else []
        return rc, state, out, err.replace(str(d), "$SYSFS"), opens


def unwritable(path):
    return f"night-quiet: {path} is not writable: no intel_pstate here\n"


def lines(state):
    return tuple(None if s is None else s.rstrip("\n") for s in state)


def in_night(hhmm, start="21:00", end="08:30"):
    n, s, e = (int(x[:2]) * 60 + int(x[3:]) for x in (hhmm, start, end))
    return s <= n < e if s < e else n >= s or n < e


QUIET, DAY = ("1", "60"), ("0", "100")
# the fleet's night: the edges, a minute either side, and midnight
for now, want in [("20:59", DAY), ("21:00", QUIET), ("21:01", QUIET), ("23:59", QUIET), ("00:00", QUIET),
                  ("00:01", QUIET), ("08:29", QUIET), ("08:30", DAY), ("08:31", DAY), ("12:00", DAY)]:
    # from the opposite state, so the script must write, not just leave a matching value
    rc, state, out, err, _ = run(now, initial=DAY if want == QUIET else QUIET)
    check(rc == 0 and lines(state) == want,
          f"{now}: {'quiet' if want == QUIET else 'day'} {state} ({out.strip()} {err.strip()})")
# a night that does not wrap midnight
for now, want in [("00:59", DAY), ("01:00", QUIET), ("04:59", QUIET), ("05:00", DAY)]:
    rc, state, _, _, _ = run(now, start="01:00", end="05:00", initial=DAY if want == QUIET else QUIET)
    check(rc == 0 and lines(state) == want, f"01:00-05:00 at {now}: {state}")
rc, state, _, _, _ = run("22:00", pct="45")
check(rc == 0 and lines(state) == ("1", "45"), f"the fleet fact's percentage is what is written ({state})")

rc, state, out, err, opens = run("22:00", traced=True)
check(rc == 0 and [o for o in opens if o.startswith("W ")] == ["W no_turbo", "W max_perf_pct"],
      f"quiet writes no_turbo, then max_perf_pct, each opened once ({rc}: {opens} {err.strip()})")
check(sorted(o for o in opens if o.startswith("R ")) == ["R max_perf_pct '60\\n'", "R no_turbo '1\\n'"],
      f"quiet writes '1\\n' and 'PCT\\n', each file read back once after the writes ({opens})")
check(opens[:2] == ["W no_turbo", "W max_perf_pct"] and len(opens) == 4,
      f"quiet reads back only after both writes ({opens})")
check(out == "night-quiet: quiet at 22:00 (night 21:00-08:30): no_turbo=7 max_perf_pct=42\n" and err == "",
      f"the quiet stdout line reads back both files, not what was written ({out!r} {err!r})")
rc, state, out, err, opens = run("12:00", traced=True, initial=QUIET)
check(rc == 0 and [o for o in opens if o.startswith("W ")] == ["W max_perf_pct", "W no_turbo"],
      f"day writes max_perf_pct, then no_turbo, each opened once ({rc}: {opens} {err.strip()})")
check(sorted(o for o in opens if o.startswith("R ")) == ["R max_perf_pct '100\\n'", "R no_turbo '0\\n'"],
      f"day writes '100\\n' and '0\\n', each file read back once after the writes ({opens})")
check(opens[:2] == ["W max_perf_pct", "W no_turbo"] and len(opens) == 4,
      f"day reads back only after both writes ({opens})")
check(out == "night-quiet: day at 12:00 (night 21:00-08:30): no_turbo=7 max_perf_pct=42\n" and err == "",
      f"the day stdout line reads back both files, not what was written ({out!r} {err!r})")
rc, state, out, err, _ = run("22:00")
check(state == ("1\n", "60\n"), f"the files hold exactly '1\\n' and '60\\n' after a plain quiet run ({state})")

ZONE, OFFSET = "XST-5:30", 5 * 3600 + 30 * 60
for unset in (None, ""):
    before = time.strftime("%H:%M", time.gmtime(time.time() + OFFSET))
    rc, state, out, err, _ = run(unset, tz=ZONE)
    after = time.strftime("%H:%M", time.gmtime(time.time() + OFFSET))
    m = re.fullmatch(r"night-quiet: (quiet|day) at (\d\d:\d\d) \(night 21:00-08:30\): "
                     r"no_turbo=(\d+) max_perf_pct=(\d+)\n", out)
    ok = (rc == 0 and m is not None and m[2] in (before, after) and m[1] == ("quiet" if in_night(m[2]) else "day")
          and (m[3], m[4]) == (QUIET if in_night(m[2]) else DAY) and lines(state) == (m[3], m[4]))
    check(ok, f"QUIET_NOW {'unset' if unset is None else 'empty'} reads the clock in local time, not UTC: "
              f"{before}-{after} under TZ={ZONE} (UTC+05:30) ({rc}: {out!r} {err!r})")

if os.geteuid() == 0:
    check(False, "the night-quiet test runs as a non-root user: as root the QUIET_SYSFS-unset cases would write "
                 "the real intel_pstate")
else:
    for unset in (None, ""):
        rc, state, out, err, _ = run("22:00", sysfs_env=unset)
        check(rc == 1 and out == "" and err == unwritable(f"{REAL}/no_turbo") and lines(state) == DAY,
              f"QUIET_SYSFS {'unset' if unset is None else 'empty'} is the real {REAL}, not the cwd "
              f"({rc}: {out!r} {err!r} {state})")

rc, state, out, err, _ = run("22:00", present=())
check(rc == 1 and out == "" and err == unwritable("$SYSFS/no_turbo"),
      f"seeded: no intel_pstate fails on stderr, naming the path ({rc}: {out!r} {err!r})")
rc, state, out, err, _ = run("22:00", present=("no_turbo",))
check(rc == 1 and out == "" and err == unwritable("$SYSFS/max_perf_pct")
      and lines(state) == ("0", None),
      f"quiet with max_perf_pct missing fails before writing no_turbo ({rc}: {err!r} {state})")
rc, state, out, err, _ = run("12:00", present=("max_perf_pct",), initial=QUIET)
check(rc == 1 and out == "" and err == unwritable("$SYSFS/no_turbo")
      and lines(state) == (None, "60"),
      f"day with no_turbo missing fails before writing max_perf_pct ({rc}: {err!r} {state})")
if os.geteuid() != 0:
    rc, state, out, err, _ = run("12:00", readonly=("no_turbo",), initial=QUIET)
    check(rc == 1 and out == "" and err == unwritable("$SYSFS/no_turbo")
          and lines(state) == QUIET,
          f"an existing but read-only no_turbo is not writable and nothing is written ({rc}: {err!r} {state})")

rc, state, out, err, _ = run("22:00", start="21:00", end="21:00")
check(rc == 2 and out == "" and err == "night-quiet: the night starts and ends at 21:00\n" and lines(state) == DAY,
      f"seeded: a night that starts where it ends is refused ({rc}: {out!r} {err!r})")
for bad in ("9:00", "24:00", "23:60", "22:00\n", " 22:00", "22:00:00", "1\u0662:3\u0660"):
    rc, state, out, err, _ = run(bad)
    check(rc == 2 and out == "" and err == f"night-quiet: not HH:MM: {bad}\n" and lines(state) == DAY,
          f"seeded: QUIET_NOW {bad!r} is not HH:MM, exit 2 ({rc}: {out!r} {err!r})")
for start, end in (("9:00", "08:30"), ("21:00", "8:30"), ("21:00", "08:30\n")):
    rc, state, out, err, _ = run("22:00", start=start, end=end)
    bad = start if start != "21:00" else end
    check(rc == 2 and out == "" and err == f"night-quiet: not HH:MM: {bad}\n" and lines(state) == DAY,
          f"a night {start!r}-{end!r} with a time that is not HH:MM is refused, exit 2 ({rc}: {out!r} {err!r})")
rc, _, out, err, _ = run("9:00", start="7:00", end="7:00")
check(rc == 2 and err == "night-quiet: not HH:MM: 9:00\n", f"now is checked before start and end ({rc}: {err!r})")
rc, _, out, err, _ = run("22:00", start="7:00", end="6:00")
check(rc == 2 and err == "night-quiet: not HH:MM: 7:00\n", f"start is checked before end ({rc}: {err!r})")
rc, _, out, err, _ = run("9:00", present=())
check(rc == 2 and err == "night-quiet: not HH:MM: 9:00\n", f"the times are checked before intel_pstate ({rc}: {err!r})")
rc, state, out, err, _ = run("12:00", start="7:00", end="7:00")
check(rc == 2 and out == "" and err == "night-quiet: not HH:MM: 7:00\n" and lines(state) == DAY,
      f"start and end are checked before a night that starts where it ends ({rc}: {out!r} {err!r})")
rc, state, out, err, _ = run("22:00", start="21:00", end="21:00", present=())
check(rc == 2 and out == "" and err == "night-quiet: the night starts and ends at 21:00\n",
      f"a night that starts where it ends is refused before intel_pstate ({rc}: {out!r} {err!r})")

source = SCRIPT.read_text() if SCRIPT.exists() else ""
check(SCRIPT.exists(), f"scripts/{PORT} exists")
check(source.startswith("#!/usr/bin/env python3\n"), f"{PORT} starts with the line #!/usr/bin/env python3")
try:
    comments = [t.start[0] for t in tokenize.generate_tokens(io.StringIO(source).readline)
                if t.type == tokenize.COMMENT and t.start != (1, 0)]
    tree = ast.parse(source)
except (SyntaxError, tokenize.TokenError) as e:
    comments, tree = ["unparsed"], ast.Module(body=[], type_ignores=[])
    check(False, f"{PORT} parses as Python ({e})")
check(comments == [], f"{PORT} has no comments, docstrings allowed (comment lines {comments})")
imported = sorted({a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
                  | {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)})
NO_PROCESS = {"subprocess", "pty", "ctypes", "importlib", "runpy", "multiprocessing", "concurrent", "asyncio"}
check(imported != [] and all(m in sys.stdlib_module_names and m not in NO_PROCESS for m in imported),
      f"{PORT} imports the standard library only, nothing that runs a process ({imported})")
SHELL_OUT = re.compile(r"system|popen|fork|forkpty|startfile|exec\w*|spawn\w*|posix_spawn\w*|__import__|eval")
calls = sorted({n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and SHELL_OUT.fullmatch(n.attr)}
               | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and SHELL_OUT.fullmatch(n.id)}
               | {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names
                  if SHELL_OUT.fullmatch(a.name)})
check(calls == [] and "curl" not in source, f"{PORT} runs no shell, process or curl ({calls})")

rc, out, err = spawn([sys.executable, "-I", str(SCRIPT), "21:00", "08:30"], dict(os.environ, TZ="UTC"))
check(rc == 1 and out == "" and err == "usage: night-quiet.py START END PCT\n",
      f"fewer than three arguments print one usage line and exit 1, no traceback ({rc}: {out!r} {err!r})")
check(not (HERE / "night-quiet.sh").exists(), "scripts/night-quiet.sh is gone")
unit = (HERE.parent / "modules/core/power-schedule.nix").read_text()
command = "${pkgs.python3}/bin/python3 -I ${../../scripts/" + PORT + "} ${night.start} ${night.end} ${"
check(f'nightQuiet = "{command}' in unit and "night-quiet.sh" not in unit and "pkgs.bash" not in unit,
      "modules/core/power-schedule.nix runs the port under python3 -I with the same arguments and names no .sh")

finish()
