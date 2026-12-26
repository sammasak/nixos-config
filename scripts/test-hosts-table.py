#!/usr/bin/env python3
"""scripts/hosts-table.py on seeded tables (nodes, hostnames, check NAME, exit 2 when no entry is read, HOSTS_TABLE),
its shape (shebang, stdlib only, no process started), the shell version gone with its baseline entry, its glue-ratchet
allowance, its callers (the Justfile's HOST recipes, scripts/ssh-known-hosts-verify.sh) naming the port, and #1746's
file limits against the merge base with origin/main. Every process runs under a timeout, and a timeout is a named
failure. scripts/test-ssh-known-hosts.py holds the real table to the evaluated deploy nodes."""
import ast
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/hosts-table.py"
TIMEOUT = 60
FAILED = False
SEED = object()

TABLE = """{ lib, ... }:
{
  configurations.nixos = {
    lenovo = { hostDir = "lenovo-21CB001PMX"; roles = [ "base" ]; deploy = { hostname = "localhost"; }; };
    acer-swift = { roles = [ "base" ]; deploy.remoteBuild = true; };
    black-pi = {
      hostDir = "not-on-the-entry-line";
      system = "aarch64-linux";
      deploy = {
        sshUser = "deploy";
      };
    };
    Pi4 = { };
    tight = { hostDir="tight-dir"; };
    wide = { hostDir  =  "wide-dir"; };
    tabbed = { hostDir\t= "tab-dir"; };
    blank = { hostDir = ""; };
    nested = { meta.hostDir = "nested-dir"; };
    twice = { hostDir = "first-dir"; hostDir = "second-dir"; };
   three = { };
    -lead = { };
    snake_case = { };
    dotted.name = { };
    twospace  = { };
  };
}
"""
NODES = ["lenovo", "acer-swift", "black-pi", "Pi4", "tight", "wide", "tabbed", "blank", "nested", "twice"]
HOSTNAMES = ["lenovo-21CB001PMX", "acer-swift", "black-pi", "Pi4", "tight", "wide", "tabbed", "blank", "nested-dir", "first-dir"]
PORT_FILES = ["Justfile", "comment-ban-baseline.json", "scripts/glue-ratchet.allow", "scripts/hosts-table.py",
              "scripts/hosts-table.sh", "scripts/ssh-known-hosts-verify.sh"]
RED_FILES = ["devenv.nix", "scripts/test-hosts-table.py", "scripts/test-ssh-known-hosts.py"]
RED_SUBJECT = "test: red for #1746"
OLD_CHECK = '    @{{quote(justfile_directory() / "scripts/hosts-table.sh")}} check {{quote(HOST)}}\n'
CHECK_LINE = '    @python3 -I {{quote(justfile_directory() / "scripts/hosts-table.py")}} check {{quote(HOST)}}'
VERIFY_LINE = 'names=$(python3 -I "$here/scripts/hosts-table.py" hostnames) || { echo "UNCHECKED: the hosts table could not be read"; exit 2; }'
NO_ENTRY = ["{ }\n", None, "  configurations.nixos = {\n      deep = {\n   three = {\n    snake_case = {\n"]
PROCESS_MODULES = {"subprocess", "pty", "multiprocessing", "concurrent", "asyncio", "socket", "ssl", "urllib", "http",
                   "ftplib", "smtplib", "telnetlib", "xmlrpc", "webbrowser", "ctypes"}
PROCESS_CALLS = re.compile(r"(system|popen|fork|forkpty|exec\w*|spawn\w*|posix_spawn\w*|startfile)")


def check(ok, what):
    global FAILED
    print(("ok   " if ok else "FAIL ") + what)
    FAILED |= not ok


def proc(argv, what, **kw):
    """argv in its own process group under TIMEOUT; a timeout kills the group and is a FAIL naming what, exit 124."""
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, **kw)
    try:
        out, err = p.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        check(False, f"{what}: timed out after {TIMEOUT}s")
        return subprocess.CompletedProcess(argv, 124, "", "")
    return subprocess.CompletedProcess(argv, p.returncode, out.decode(errors="backslashreplace"), err.decode(errors="backslashreplace"))


def run(*args, table=TABLE, var=SEED):
    """hosts-table.py ARGS from an empty working directory, with HOSTS_TABLE the seeded file holding TABLE's text (var
    SEED), unset (None) or the string var: (exit code, stdout, stderr with the seeded path written {table}), bytes as
    written, no newline translated."""
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "hosts.nix"
        if table is not None:
            path.write_text(table)
        env = {k: v for k, v in os.environ.items() if k != "HOSTS_TABLE"}
        if var is SEED:
            env["HOSTS_TABLE"] = str(path)
        elif var is not None:
            env["HOSTS_TABLE"] = var
        r = proc([sys.executable, "-I", str(SCRIPT), *args], f"hosts-table.py {list(args)}", env=env, cwd=tmp)
    return r.returncode, r.stdout, r.stderr.replace(str(path), "{table}")


def lines(items):
    return "".join(f"{item}\n" for item in items)


def git(*args):
    """git ARGS in ROOT under TIMEOUT: (exit code, stdout bytes); 124 on a timeout, 127 when git cannot start."""
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return 124, b""
    except OSError:
        return 127, b""
    return r.returncode, r.stdout


def blob(rev, path):
    rc, out = git("cat-file", "blob", f"{rev}:{path}")
    return out if rc == 0 else None


def worktree(path):
    file = ROOT / path
    return file.read_bytes() if file.is_file() else None


def changed_lines(*revs, path):
    """The lines `git diff -U0 REVS -- PATH` removes and adds, hunk positions left out; None when git fails."""
    rc, out = git("diff", "-U0", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames", *revs, "--", path)
    if rc != 0:
        return None
    body = out.split(b"\n@@", 1)[1] if b"\n@@" in out else b""
    return [l for l in body.split(b"\n")[1:] if not l.startswith(b"@@")]


def scope_checks():
    """#1746's file limits while origin/main still has the shell version: only the port's and the red commit's files
    differ from the merge base with origin/main, the red files carry only the red commit's change, and each
    bookkeeping file changes only where the ticket says."""
    rc, out = git("merge-base", "HEAD", "origin/main")
    base = out.decode().strip()
    if rc != 0 or not base:
        check(False, f"scope: no merge base of HEAD and origin/main (git exit {rc}): fetch origin main and run again")
        return
    if blob(base, "scripts/hosts-table.sh") is None:
        check(True, f"scope: the merge base {base[:12]} has no scripts/hosts-table.sh, the port is on origin/main: #1746's limits are retired")
        return
    rc_diff, diffed = git("diff", "--name-only", "--no-renames", "-z", base)
    rc_new, untracked = git("ls-files", "--others", "--exclude-standard", "-z")
    changed = {os.fsdecode(p) for p in (diffed + b"\0" + untracked).split(b"\0") if p}
    outside = sorted(changed - set(PORT_FILES) - set(RED_FILES))
    check(rc_diff == 0 and rc_new == 0 and not outside,
          f"scope: no file outside the port's {PORT_FILES} and the red {RED_FILES} differs from the merge base {base[:12]} "
          f"(git exits {rc_diff}, {rc_new}; outside: {outside})")
    rc, out = git("rev-list", f"--grep=^{RED_SUBJECT}$", f"{base}..HEAD")
    reds = out.decode().split()
    check(rc == 0 and len(reds) == 1, f"scope: one {RED_SUBJECT!r} commit after the merge base ({rc}, {reds})")
    for path in RED_FILES if rc == 0 and len(reds) == 1 else ():
        want = changed_lines(f"{reds[0]}^", reds[0], path=path)
        check(want is not None and changed_lines(base, path=path) == want,
              f"scope: {path} differs from the merge base by the red commit's change only")
    just = blob(base, "Justfile")
    check(just is not None and just.count(OLD_CHECK.encode()) == 2
          and worktree("Justfile") == just.replace(OLD_CHECK.encode(), CHECK_LINE.encode() + b"\n"),
          "scope: the Justfile differs from the merge base in its two hosts-table check lines only")
    entry = b'"scripts/hosts-table.sh"'
    baseline = blob(base, "comment-ban-baseline.json")
    kept = [l for l in (baseline or b"").splitlines(True) if entry not in l]
    check(baseline is not None and len(kept) == len(baseline.splitlines(True)) - 1 and worktree("comment-ban-baseline.json") == b"".join(kept),
          "scope: comment-ban-baseline.json differs from the merge base by its scripts/hosts-table.sh line only")
    allow = blob(base, "scripts/glue-ratchet.allow")
    now = (worktree("scripts/glue-ratchet.allow") or b"").splitlines(True)
    added = [l for l in now if l.startswith(b"scripts/hosts-table.py\t")]
    check(allow is not None and len(added) == 1 and [l for l in now if l not in added] == allow.splitlines(True),
          "scope: scripts/glue-ratchet.allow differs from the merge base by its one added scripts/hosts-table.py line only")
    verify_base = (blob(base, "scripts/ssh-known-hosts-verify.sh") or b"").splitlines(True)
    verify_now = (worktree("scripts/ssh-known-hosts-verify.sh") or b"").splitlines(True)
    calls = [i for i, l in enumerate(verify_base) if b'"$here/scripts/hosts-table.sh" hostnames' in l]
    notes = [i for i, l in enumerate(verify_base[:calls[0]] if calls else []) if l.lstrip().startswith(b"#") and b"scripts/hosts-table.sh" in l]
    same = len(calls) == 1 and len(notes) == 1 and len(verify_now) == len(verify_base)
    if same:
        call, note = calls[0], notes[-1]
        indent = verify_base[call][:len(verify_base[call]) - len(verify_base[call].lstrip())]
        same = (verify_now[call] == indent + VERIFY_LINE.encode() + b"\n" and verify_now[note].lstrip().startswith(b"#")
                and all(a == b for i, (a, b) in enumerate(zip(verify_base, verify_now)) if i not in (call, note)))
    check(same, "scope: scripts/ssh-known-hosts-verify.sh differs from the merge base in its hosts-table call line and the comment naming it only")


def shape(source):
    """The problems of the port's source: its first line, a non-stdlib or process-starting import, a process call."""
    problems = []
    if source.splitlines()[:1] != ["#!/usr/bin/env python3"]:
        problems.append("its first line is not #!/usr/bin/env python3")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return problems + [f"it does not parse ({e})"]
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
            if node.module == "os":
                problems += [f"it imports os.{a.name}" for a in node.names if PROCESS_CALLS.fullmatch(a.name)]
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names:
                problems.append(f"it imports {name}, not the standard library")
            elif top in PROCESS_MODULES:
                problems.append(f"it imports {name}, which starts a process or opens the network")
        if isinstance(node, ast.Attribute) and PROCESS_CALLS.fullmatch(node.attr):
            problems.append(f"it names .{node.attr}")
        if isinstance(node, ast.Name) and node.id in ("__import__", "eval", "exec"):
            problems.append(f"it calls {node.id}")
    if "curl" in source:
        problems.append("it names curl")
    return problems


def port_checks():
    check(SCRIPT.is_file(), "scripts/hosts-table.py exists")
    if SCRIPT.is_file():
        problems = shape(SCRIPT.read_text())
        check(not problems, f"scripts/hosts-table.py starts with #!/usr/bin/env python3, is stdlib only and starts no process ({problems})")
    check(not (ROOT / "scripts/hosts-table.sh").exists(), "scripts/hosts-table.sh is deleted")
    check("scripts/hosts-table.sh" not in (ROOT / "comment-ban-baseline.json").read_text(),
          "comment-ban-baseline.json has no scripts/hosts-table.sh entry")
    rows = [l.split("\t") for l in (ROOT / "scripts/glue-ratchet/scripts/hosts-table.py.allow").read_text().splitlines()]
    try:
        count = sum(isinstance(n, ast.stmt) for n in ast.walk(ast.parse(SCRIPT.read_text())))
    except (OSError, SyntaxError):
        count = None
    check(len(rows) == 1 and len(rows[0]) == 4 and rows[0][0] == "python" and rows[0][1].isdigit() and count is not None
          and int(rows[0][1]) >= count and rows[0][2] == "#295" and rows[0][3].strip(),
          f"scripts/glue-ratchet/scripts/hosts-table.py.allow has one row: python, a ceiling at or above its {count} statements, #295, a retirement ({rows})")


def cli_checks():
    nodes = run("nodes")
    check(nodes == (0, lines(NODES), ""), f"nodes: the entry names in table order, one per line, the entry pattern only ({nodes})")
    hostnames = run("hostnames")
    check(hostnames == (0, lines(HOSTNAMES), ""),
          f"hostnames: the first `hostDir = \"...\"` on an entry's own line, that spacing only, else its name ({hostnames})")
    for name in NODES:
        got = run("check", name)
        check(got == (0, "", ""), f"check accepts the entry {name!r} ({got})")
    for bad in ("acer", "lenovo-21CB001PMX", "lenovo;true", "", "system", "three", "deploy", "pi4", "snake_case", "acer.swift", ".*",
                " acer-swift", "acer-swift ", "\tacer-swift", "acer-swift\n", "nested-dir", "tight-dir"):
        got = run("check", bad)
        want = f"unknown host '{bad}': not an entry of flake-modules/hosts.nix ({' '.join(NODES)})\n"
        check(got == (1, "", want), f"check refuses {bad!r} with exit 1, naming the entries ({got})")
    for args in (("check",), ("check", "acer-swift", "x"), ("bogus",), ()):
        rc, out, err = run(*args)
        check(rc == 2 and out == "" and err.startswith("usage: "), f"{list(args)}: a usage error, exit 2 ({rc}, {err!r})")
    for table in NO_ENTRY:
        for args in (("nodes",), ("hostnames",), ("check", "acer-swift"), ("check",), ("bogus",), ()):
            got = run(*args, table=table)
            check(got == (2, "", "hosts-table: no entry read from {table}\n"),
                  f"{list(args)} on a table {'that is absent' if table is None else repr(table)}: exit 2 naming the file, before the arguments ({got})")
    real = re.findall(r"^    ([A-Za-z0-9][A-Za-z0-9-]*) = \{", (ROOT / "flake-modules/hosts.nix").read_text(), re.M)
    for var in (None, ""):
        got = run("nodes", var=var)
        check(real and got == (0, lines(real), ""),
              f"with HOSTS_TABLE {'unset' if var is None else 'empty'}, from another directory, it reads flake-modules/hosts.nix next to the script ({got})")


def caller_checks():
    justfile = (ROOT / "Justfile").read_text()
    firsts = dict(re.findall(r"^([a-z-]+) HOST:\n([^\n]*)", justfile, re.M))
    check(sorted(firsts) == ["deploy", "dry-activate"] and set(firsts.values()) == {CHECK_LINE} and "hosts-table.sh" not in justfile,
          f"every HOST recipe starts with python3 -I scripts/hosts-table.py check ({firsts})")
    for recipe in ("deploy", "dry-activate"):
        with tempfile.TemporaryDirectory() as tmp:
            r = proc([shutil.which("just") or "just", "--justfile", str(ROOT / "Justfile"), "--working-directory", tmp,
                      recipe, f"bogus; touch {tmp}/ran"], f"just {recipe}")
            check(r.returncode not in (0, 124) and "unknown host 'bogus; touch" in r.stderr and not (pathlib.Path(tmp) / "ran").exists(),
                  f"`just {recipe}` refuses a name outside the table and runs nothing it carries ({r.returncode}, {r.stderr[-200:]!r})")
    verify = (ROOT / "scripts/ssh-known-hosts-verify.sh").read_text()
    check(VERIFY_LINE in [l.strip() for l in verify.splitlines()] and "hosts-table.sh" not in verify,
          "scripts/ssh-known-hosts-verify.sh reads its default hosts with python3 -I scripts/hosts-table.py hostnames, same error handling")
    with tempfile.TemporaryDirectory() as tmp:
        fakes = pathlib.Path(tmp)
        for tool in ("ssh-keygen", "ssh-to-age", "curl", "jq"):
            (fakes / tool).write_text("#!/bin/sh\nexit 0\n")
            (fakes / tool).chmod(0o755)
        (fakes / "known").write_text("")
        (fakes / "hosts.nix").write_text(TABLE)
        env = dict(os.environ, PATH=f"{fakes}:{os.environ['PATH']}", KNOWN_HOSTS=str(fakes / "known"), USER_KNOWN_HOSTS=str(fakes / "known"))
        r = proc([str(ROOT / "scripts/ssh-known-hosts-verify.sh")], "ssh-known-hosts-verify.sh on an absent table",
                 env=dict(env, HOSTS_TABLE=str(fakes / "absent.nix")))
        check(r.returncode == 2 and "UNCHECKED: the hosts table could not be read" in r.stdout,
              f"ssh-known-hosts-verify.sh: an unreadable table is UNCHECKED, exit 2 ({r.returncode})")
        r = proc([str(ROOT / "scripts/ssh-known-hosts-verify.sh")], "ssh-known-hosts-verify.sh on the seeded table",
                 env=dict(env, HOSTS_TABLE=str(fakes / "hosts.nix")))
        hosts = [l.split(":")[0].removeprefix("UNCHECKED ") for l in r.stdout.splitlines()]
        check(r.returncode == 2 and hosts == ["github.com", *HOSTNAMES],
              f"ssh-known-hosts-verify.sh without arguments checks the table's host directories in order ({r.returncode}, {hosts})")


def main():
    port_checks()
    cli_checks()
    caller_checks()
    scope_checks()
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
