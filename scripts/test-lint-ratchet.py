#!/usr/bin/env python3
"""scripts/lint_ratchet.py nix in a scratch repo whose origin/main is its first commit, statix and deadnix real (from
PATH), each case from that commit: statix and deadnix findings against the base blob (one fewer passes, one more
fails, a new file needs none), a deleted file, a rename, the hook reading the index, the gate's totals,
LINT_RATCHET_UPSTREAM, the hook's HEAD fallback without origin/main against the gate's exit 2, a merge committed
through the hook, statix or deadnix missing from PATH (one line, exit 2), a syntax error, a non-ASCII name, the hook
before a first commit, and the retired comments mode refused. glue in a second scratch repo: its totals, a statement
more on one line, the same shell commands joined, a renamed file that grows, one moved out of scripts/, one renamed
to a test, an extensionless or an unread name, the grown renames git sees as delete plus add (to a test name, to an
extensionless one) and a split into a test (#1153), a new extensionless script, shebangs, a new file and a test, a
Nix writer and an inline-shell Exec with flags, exceptions (at and over the ceiling, malformed, citing an ADR, staged
or not), a syntax error."""

import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lint_ratchet", HERE / "lint_ratchet.py")
assert spec and spec.loader
ratchet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ratchet)

failures = []
CLEAN = {k: v for k, v in os.environ.items() if k != ratchet.STAGED and not k.startswith("GIT_")}
TWO_W20 = "{\n  x.a = 1;\n  x.b = 2;\n  x.c = 3;\n  y.a = 1;\n  y.b = 2;\n  y.c = 3;\n}\n"
THREE_W20 = TWO_W20.replace("}", "  z.a = 1;\n  z.b = 2;\n  z.c = 3;\n}")
UNUSED = "{ pkgs, ... }:\n{\n  x = 1;\n}\n"


def expect(ok: bool, what: str) -> None:
    if not ok:
        failures.append(what)


def git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True,
                   capture_output=True, env=CLEAN)


def lint(repo: pathlib.Path, *args: str, staged: bool = False, env: dict[str, str] | None = None
         ) -> subprocess.CompletedProcess[str]:
    extra = ({ratchet.STAGED: "1"} if staged else {}) | (env or {})
    return subprocess.run([sys.executable, "scripts/lint_ratchet.py", *args], cwd=repo, capture_output=True,
                          text=True, env=CLEAN | extra)


with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    (repo / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
    (repo / "w.nix").write_text(TWO_W20)
    (repo / "u.nix").write_text(UNUSED)
    (repo / "b.py").write_text("x = 1\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "day one")
    r = lint(repo, "nix")
    expect(r.returncode == 2 and "no merge base with origin/main" in r.stderr, f"gate, no origin/main: {r.stderr}")
    (repo / "w.nix").write_text(THREE_W20)
    git(repo, "add", "w.nix")
    r = lint(repo, "nix", "w.nix", staged=True)
    expect(r.returncode == 1 and "comparing the staged files with HEAD" in r.stderr
           and "w.nix: statix 3 finding(s), 2 at" in r.stderr, f"hook, no origin/main: {r.returncode} {r.stderr}")
    git(repo, "reset", "-q", "--hard")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def case() -> None:
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "clean", "-qfd")

    r = lint(repo, "nix")
    expect(r.returncode == 0 and "totals statix: 2" in r.stdout and "totals deadnix: 1" in r.stdout,
           f"nothing changed: {r.stdout} {r.stderr}")
    r = lint(repo, "comments")
    expect(r.returncode == 2 and "lint_ratchet.py nix" in r.stderr, f"the comments mode is gone: {r.returncode}")
    git(repo, "update-ref", "refs/remotes/upstream/trunk", "HEAD")
    r = lint(repo, "nix", env={"LINT_RATCHET_UPSTREAM": "upstream/trunk"})
    expect(r.returncode == 0, f"LINT_RATCHET_UPSTREAM: {r.stderr}")
    r = lint(repo, "nix", env={"LINT_RATCHET_UPSTREAM": "upstream/none"})
    expect(r.returncode == 2 and "upstream/none" in r.stderr, f"a missing LINT_RATCHET_UPSTREAM: {r.stderr}")
    for tool, other in (("statix", "deadnix"), ("deadnix", "statix")):
        with tempfile.TemporaryDirectory() as bare:
            for kept in ("git", other):
                pathlib.Path(bare, kept).symlink_to(shutil.which(kept))
            r = lint(repo, "nix", env={"PATH": bare})
        expect(r.returncode == 2 and len(r.stderr.splitlines()) == 1 and f"{tool} not found" in r.stderr
               and "devenv" in r.stderr, f"{tool} missing from PATH: one line, exit 2: {r.returncode} {r.stderr}")

    for text, ok, what in ((TWO_W20.replace("  y.c = 3;\n", ""), True, "one statix finding fewer"),
                           (THREE_W20, False, "one more")):
        case()
        (repo / "w.nix").write_text(text)
        r = lint(repo, "nix", "w.nix", "b.py")
        expect((r.returncode == 0) == ok and (ok or "w.nix: statix 3 finding(s), 2 at" in r.stderr)
               and "not checked: b.py" not in r.stdout, f"statix, {what}: {r.returncode} {r.stderr}")

    case()
    (repo / "w.nix").write_text(THREE_W20)
    git(repo, "add", "w.nix")
    (repo / "w.nix").write_text(TWO_W20)
    r = lint(repo, "nix", "w.nix", staged=True)
    expect(r.returncode == 1 and "w.nix: statix 3 finding(s), 2 at" in r.stderr,
           f"the hook reads the index, not the working tree: {r.stderr}")
    r = lint(repo, "nix", staged=True)
    expect("totals" not in r.stdout, f"the hook with no file prints no totals: {r.stdout}")

    case()
    (repo / "u.nix").write_text(UNUSED.replace("x = 1", "x = 2"))
    r = lint(repo, "nix", "u.nix", "w.nix")
    expect(r.returncode == 0 and "not checked: w.nix" in r.stdout, f"deadnix, an old finding kept: {r.stderr}")

    case()
    git(repo, "rm", "-qf", "w.nix")
    r = lint(repo, "nix")
    expect(r.returncode == 0, f"a deleted .nix file: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "drop w.nix")
    r = lint(repo, "nix", "w.nix", staged=True)
    expect(r.returncode == 0, f"a deleted .nix file named to the hook: {r.returncode} {r.stderr}")

    case()
    git(repo, "mv", "w.nix", "w2.nix")
    r = lint(repo, "nix")
    expect(r.returncode == 0, f"statix, a renamed file keeps its findings: {r.stderr}")
    (repo / "w2.nix").write_text(THREE_W20)
    r = lint(repo, "nix", "w2.nix")
    expect(r.returncode == 1 and "w2.nix: statix 3 finding(s), 2 at" in r.stderr,
           f"statix, renamed, one more: {r.stderr}")

    case()
    (repo / "d.nix").write_text("{ pkgs, ... }:\n{\n  x.a = 1;\n  x.b = 2;\n  x.c = 3;\n}\n")
    git(repo, "add", "d.nix")
    r = lint(repo, "nix")
    expect(r.returncode == 1 and "u.nix" not in r.stderr, f"an unchanged file's findings: {r.stderr}")
    expect("d.nix: statix 1 finding(s), 0 at" in r.stderr and "d.nix:3: statix-W20" in r.stderr
           and "d.nix:1: deadnix: Unused lambda pattern: pkgs" in r.stderr, f"a new file's findings: {r.stderr}")
    expect("totals statix:" in r.stdout and "totals deadnix:" in r.stdout, f"nix totals: {r.stdout}")
    (repo / "d.nix").write_text("{ x = ;\n")
    r = lint(repo, "nix", "d.nix")
    expect(r.returncode == 2 and "d.nix:1: statix:" in r.stderr and "Traceback" not in r.stderr,
           f"a syntax error: {r.returncode} {r.stderr}")
    for tool, call in (("deadnix", lambda: ratchet.deadnix({str(repo / "d.nix"): "d.nix"})),
                       ("statix, a missing file", lambda: ratchet.statix(str(repo / "missing.nix"), "missing.nix"))):
        try:
            call()
            failures.append(f"{tool}: no Unreadable")
        except ratchet.Unreadable:
            pass

    case()
    git(repo, "checkout", "-qb", "branch")
    (repo / "b.py").write_text("x = 2\n")
    git(repo, "commit", "-qam", "branch work")
    git(repo, "checkout", "-q", "--detach", "origin/main")
    (repo / "main.nix").write_text(THREE_W20)
    git(repo, "add", "main.nix")
    git(repo, "commit", "-qm", "main gains statix findings")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "branch")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
    r = lint(repo, "nix", "main.nix", staged=True)
    expect(r.returncode == 0, f"a merge of main, committed through the hook: {r.stderr}")
    git(repo, "merge", "--abort")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    git(repo, "checkout", "-q", "--detach", "origin/main")

    case()
    (repo / "é.nix").write_text(UNUSED)
    git(repo, "add", "é.nix")
    r = lint(repo, "nix", "é.nix", staged=True)
    expect(r.returncode == 1 and "é.nix:1: deadnix" in r.stderr, f"a non-ASCII name: {r.returncode} {r.stderr}")

with tempfile.TemporaryDirectory() as tmp:
    fresh = pathlib.Path(tmp)
    (fresh / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", fresh / "scripts")
    git(fresh, "init", "-q")
    (fresh / "a.nix").write_text("{\n  x = 1;\n}\n")
    git(fresh, "add", "a.nix")
    r = lint(fresh, "nix", "a.nix", staged=True)
    expect(r.returncode == 0 and "comparing the staged files with HEAD" in r.stderr,
           f"the hook before a first commit: {r.returncode} {r.stderr}")

WRITER = '{ pkgs, ... }:\n{\n  a = pkgs.writeShellScript "a" "echo writeShellApplication";\n}\n'
EXEC = '{ pkgs, ... }:\n{\n  ExecStart = "${pkgs.bash}/bin/bash -c \'true; x\'";\n  ExecStop = "true";\n}\n'

with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    (repo / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\n")
    (repo / "scripts" / "a.sh").write_text("#!/bin/sh\n# note\necho a\necho b\n")
    (repo / "w.nix").write_text(WRITER)
    (repo / "e.nix").write_text(EXEC)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "day one")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def glue(*args: str, staged: bool = False) -> subprocess.CompletedProcess[str]:
        extra = {ratchet.STAGED: "1"} if staged else {}
        return subprocess.run([sys.executable, "scripts/lint_ratchet.py", "glue", *args], cwd=repo,
                              capture_output=True, text=True, env=CLEAN | extra)

    def reset() -> None:
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "clean", "-qfd")

    r = glue()
    expect(r.returncode == 0 and "totals scripts-shell: 2" in r.stdout
           and "totals writeShellScript: 1" in r.stdout and "totals exec-inline-shell: 1" in r.stdout
           and "writeShellApplication" not in r.stdout, f"glue totals: {r.stdout} {r.stderr}")
    (repo / "scripts" / "a.py").write_text("x = 1; y = 2; z = 3\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.py: python 3, 2 at" in r.stderr,
           f"glue, a statement more on one line: {r.returncode} {r.stderr}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = 1\n")
    (repo / "scripts" / "a.sh").write_text("echo a && echo b\n")
    r = glue()
    expect(r.returncode == 0, f"glue, fewer statements and the same commands on one line: {r.stderr}")
    (repo / "scripts" / "a.sh").write_text("echo a && echo b; echo c\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.sh: shell 3, 2 at" in r.stderr,
           f"glue, a shell command more: {r.returncode} {r.stderr}")
    reset()
    git(repo, "mv", "scripts/a.py", "scripts/b.py")
    (repo / "scripts" / "b.py").write_text("x = 1\ny = 2\nz = 3\n")
    git(repo, "add", ".")
    r = glue("scripts/b.py", staged=True)
    expect(r.returncode == 1 and "scripts/b.py: python 3, 2 at" in r.stderr,
           f"glue, a renamed file grows (hook): {r.returncode} {r.stderr}")
    reset()
    (repo / "modules").mkdir()
    git(repo, "mv", "scripts/a.sh", "modules/a.sh")
    (repo / "modules" / "a.sh").write_text("#!/bin/sh\n# note\necho a\necho b\necho c\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "modules/a.sh: shell 3, 2 at" in r.stderr,
           f"glue, a file moved out of scripts/ is still held: {r.returncode} {r.stderr}")
    reset()
    git(repo, "mv", "scripts/a.py", "scripts/test-a.py")
    (repo / "scripts" / "test-a.py").write_text("x = 1\ny = 2\nz = 3\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "scripts/test-a.py: python 3, 2 at" in r.stderr,
           f"glue, a file renamed to a test name is still held: {r.returncode} {r.stderr}")
    reset()
    git(repo, "mv", "scripts/a.sh", "scripts/a")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, a file renamed to an extensionless name keeps its count: {r.stderr}")
    reset()
    git(repo, "mv", "scripts/a.py", "scripts/a.txt")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.txt: renamed from scripts/a.py" in r.stderr,
           f"glue, a file renamed to a name without a shebang: {r.returncode} {r.stderr}")

    def split(old: str, new: str) -> str:
        git(repo, "add", ".")
        status = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--name-status", "-M", "origin/main"],
                                capture_output=True, text=True, env=CLEAN).stdout
        expect(f"D\t{old}" in status and f"A\t{new}" in status, f"git sees delete plus add: {status}")
        return glue().stderr

    reset()
    git(repo, "rm", "-q", "scripts/a.py")
    (repo / "scripts" / "test-a.py").write_text("import os\nos.getcwd()\nprint(os.sep)\n")
    err = split("scripts/a.py", "scripts/test-a.py")
    expect("scripts/test-a.py: python-test 3, 0 at" in err and "shrank by 2" in err,
           f"glue, a grown rename to a test name seen as delete plus add: {err}")
    reset()
    git(repo, "rm", "-q", "scripts/a.sh")
    (repo / "scripts" / "a").write_text("#!/usr/bin/env bash\nset -eu\ncd /tmp\nls\nexit 0\n")
    err = split("scripts/a.sh", "scripts/a")
    expect("scripts/a: shell 4, 0 at" in err, f"glue, a grown rename to an extensionless name: {err}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = 1\n")
    (repo / "scripts" / "test-b.py").write_text("y = 2\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "scripts/test-b.py: python-test 1, 0 at" in r.stderr and "shrank by 1" in r.stderr,
           f"glue, a split of a held file into a new test: {r.returncode} {r.stderr}")
    (repo / "scripts" / "a.sh").write_text("echo a\n")
    git(repo, "add", ".")
    r = glue("scripts/test-b.py", staged=True)
    expect(r.returncode == 1 and "a move into a test" in r.stderr,
           f"glue, the hook holds a named test against a shrunk file it was not passed: {r.stderr}")
    (repo / "scripts" / "glue-ratchet.allow").write_text(
        "scripts/test-b.py\tpython-test\t1\t#1153\twhen test-b.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception for a moved test: {r.returncode} {r.stderr}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = 1\n")
    (repo / "scripts" / "test-b.sh").write_text("echo b\n")
    (repo / "scripts" / "test-c.py").write_text("x = 1\n")
    git(repo, "add", "scripts/test-c.py")
    git(repo, "commit", "-qm", "a test")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "scripts" / "test-c.py").write_text("x = 1\n")
    r = glue()
    expect(r.returncode == 0, f"glue, a test of another language grows, an unchanged one: {r.returncode} {r.stderr}")
    (repo / "scripts" / "test-c.py").write_text("x = 1\ny = 2\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/test-c.py: python-test 2, 1 at" in r.stderr,
           f"glue, a grown test next to a shrunk held file: {r.returncode} {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    reset()
    (repo / "pkgs").mkdir()
    (repo / "pkgs" / "tool").write_text("#!/usr/bin/env python3\nx = 1\n")
    (repo / "pkgs" / "blob").write_bytes(b"\xff\xfe#!/bin/sh\n\x00")
    (repo / "pkgs" / "data").write_text("x = 1\n")
    (repo / "pkgs" / "new\nline").write_text("#!/bin/sh\necho\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "pkgs/tool: python 1, 0 at" in r.stderr and "totals pkgs-python: 1" in r.stdout
           and "pkgs/new\nline: shell 1, 0 at" in r.stderr
           and "blob" not in r.stderr and "data" not in r.stderr,
           f"glue, a new extensionless script by its shebang: {r.returncode} {r.stdout} {r.stderr}")
    for first, lang in (("", None), ("#!/bin/sh", "shell"), ("#!/usr/bin/env python3", "python"),
                        ("#! /usr/bin/env -S bash -eu", "shell"), ("#!/nix/store/x-bash-5/bin/bash", "shell"),
                        ("#!/usr/bin/python3.12\n", "python"), ("#!/usr/bin/env nix-shell", None),
                        ("#!/bin/shx", None), ("# !/bin/sh", None), ("\xff\xfe#!/bin/sh", None)):
        expect(ratchet.glue_lang("x", first) == lang, f"glue_lang {first!r}: {ratchet.glue_lang('x', first)}")
    expect(ratchet.glue_lang("x.sh", "#!/usr/bin/env python3") == "shell", "glue_lang: the extension wins")
    reset()
    (repo / "pkgs").mkdir()
    (repo / "pkgs" / "new.py").write_text("x = 1\n")
    (repo / "scripts" / "test-new.py").write_text("x = 1\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "pkgs/new.py: python 1, 0 at" in r.stderr and "test-new" not in r.stderr,
           f"glue, a new file holds none, a test is not held: {r.returncode} {r.stderr}")
    reset()
    (repo / "x.nix").write_text(WRITER.replace("writeShellScript", "writeShellApplication"))
    (repo / "e.nix").write_text(EXEC.replace('"true"', '"sh -euc x"'))
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "x.nix: writeShellApplication 1, 0 at" in r.stderr
           and "e.nix: exec-inline-shell 2, 1 at" in r.stderr, f"glue, Nix writers and Exec: {r.stderr}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    allow = repo / "scripts" / "glue-ratchet.allow"
    allow.write_text("scripts/a.py\tpython\t3\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception up to its count: {r.stderr}")
    allow.write_text("scripts/a.py\tpython\t2\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 1 and "python 3, 2 at" in r.stderr and "at or below 2" in r.stderr
           and "reduce the file, or add a" in r.stderr, f"glue, over the exception: {r.stderr}")
    allow.write_text("scripts/a.py\tpython\t4\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 1 and "ceiling 4 above its count 3" in r.stderr,
           f"glue, a ceiling above the count: {r.stderr}")
    allow.write_text("scripts/a.py\tpython\t3\t#1116\twhen a.py goes\nscripts/none.py\tpython\t3\t#1116\tx\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/none.py is gone" in r.stderr,
           f"glue, an allow line whose path is gone: {r.stderr}")
    for bad in ("", "scripts/a.py\tpython\tthree\t#1116\tx\n", "scripts/a.py\tpython\t3\tx\ty\n",
                "scripts/a.py\tpython\t3\t#1116\t \n", "scripts/a.py\tpython\t3\tdocs/adr/none.md\tx\n",
                "scripts/a.py\tpython\t\u00b2\t#1116\tx\n", "scripts/a.py\tpython\t3\tdocs/adr/../w.nix\tx\n",
                "scripts/a.py\tpython\t3\t#1\tx\n" * 2):
        allow.write_text(bad)
        r = glue()
        expect(r.returncode == (1 if not bad else 2), f"glue, exception {bad!r}: {r.returncode} {r.stderr}")
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "docs" / "adr" / "0001-glue.md").write_text("# glue\n")
    allow.write_text("scripts/a.py\tpython\t3\tdocs/adr/0001-glue.md\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception citing an ADR: {r.returncode} {r.stderr}")
    git(repo, "add", "scripts/a.py", "docs")
    r = glue("scripts/a.py", staged=True)
    expect(r.returncode == 1 and "python 3, 2 at" in r.stderr,
           f"glue, the hook reads the index's allow file, not an unstaged one: {r.returncode} {r.stderr}")
    git(repo, "add", str(allow))
    r = glue("scripts/a.py", staged=True)
    expect(r.returncode == 0, f"glue, the hook with the exception staged: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "an exception lands")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    r = glue()
    expect(r.returncode == 0, f"glue, on main the base is the head and its exception stands: {r.returncode} {r.stderr}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = (\n")
    r = glue()
    expect(r.returncode == 2 and "scripts/a.py" in r.stderr, f"glue, a syntax error: {r.returncode} {r.stderr}")

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: the statix, deadnix and glue ratchets hold")
