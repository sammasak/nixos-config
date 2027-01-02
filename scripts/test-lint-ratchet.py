#!/usr/bin/env python3
"""scripts/lint_ratchet.py glue in a scratch repo: its totals (the row files' rows and ceilings too), a red pass's closing line
(the replacement before the allow row), a statement
more on one line, the same shell commands joined, a renamed file that grows, one moved out of scripts/, one renamed
to a test, an extensionless or an unread name, the grown renames git sees as delete plus add (to a test name, to an
extensionless one) and a split into a test (#1153), a new extensionless script, shebangs, a new file and a test, a
Nix writer, an extendModules call (new, in a string, held to its base, a row), a check redefining the failed-assertion
filter with a hasInfix match (outside modules/core/checks.nix, outside flake-modules/, in a string, a row), an
inline-shell Exec with flags, a new exporter with its own textfile writer (#2437: held to its base, a row, a test,
no exposition, one in a comment),
exceptions (at and over the ceiling, malformed, citing an ADR, staged or not, a line main dropped coming back,
increment rows), a syntax error, a union merge of two PRs' monitoring.md bullets, and row files kept off the union (a row main rewords or drops against an appended row conflicts)."""

import importlib.util
import os
import pathlib
import select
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


WRITER = '{ pkgs, ... }:\n{\n  a = pkgs.writeShellScript "a" "echo writeShellApplication";\n}\n'
EXTEND = '{ h, ... }:\n{\n  c = (h.extendModules { modules = [ ]; }).config;\n}\n'
FAILING = ('{ lib, c, ... }:\nrec {\n  failing = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);\n'
           '  any = lib.any (x: ! x.assertion) c.assertions;\n  ok = lib.any (lib.hasInfix "x") (failing c) && "lib.hasInfix !a.assertion" != "";\n'
           '  b = ! c.assertions;\n  d = lib.hasInfixFoo;\n}\n')
PROM = ('import os\n\n\ndef write(path, text, a):\n    with open(f"{path}.tmp", "w") as f:\n'
        '        f.write(f"# HELP x_up Up.\\nx_up 1\\n")\n    os.chmod(path, 0o644)\n    a.os.replace(path, "b")\n'
        '    text.replace("a", "b")\n    os.replace(f"{path}.tmp", path)\n')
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

    def rows(path: str, text: str) -> pathlib.Path:
        f = repo / "scripts" / "glue-ratchet" / f"{path}.allow"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return f

    r = glue()
    expect(r.returncode == 0 and "totals scripts-shell: 2" in r.stdout
           and "totals writeShellScript: 1" in r.stdout and "totals exec-inline-shell: 1" in r.stdout
           and "writeShellApplication" not in r.stdout, f"glue totals: {r.stdout} {r.stderr}")
    (repo / "scripts" / "a.py").write_text("x = 1; y = 2; z = 3\n")
    for flag in ("--help", "-h"):
        r = glue(flag)
        expect(r.returncode == 0 and "usage: lint_ratchet.py" in r.stdout and "lint_ratchet.py glue [FILE...]" in r.stdout and "file(s) checked" not in r.stdout
               and not r.stderr, f"glue {flag}: the usage, nothing checked: {r.returncode} {r.stdout} {r.stderr}")
    r = glue("--bogus")
    expect(r.returncode == 2 and "unrecognized arguments: --bogus" in r.stderr and "usage: lint_ratchet.py" in r.stderr,
           f"glue --bogus: {r.returncode} {r.stdout} {r.stderr}")
    r = glue("--he")
    expect(r.returncode == 2 and "unrecognized arguments: --he" in r.stderr, f"glue --he, no abbreviation: {r.returncode} {r.stderr}")
    r = lint(repo, "bogus")
    expect(r.returncode == 2 and "invalid choice: 'bogus'" in r.stderr, f"a check other than glue: {r.returncode} {r.stderr}")
    r = glue("--", "-y.py")
    expect(r.returncode == 2 and "not a tracked file (a path from the repo root): -y.py" in r.stderr,
           f"glue -- -y.py, a FILE after --: {r.returncode} {r.stderr}")
    r = glue("scripts/a.py", "-x")
    expect(r.returncode == 2 and "unrecognized arguments: -x" in r.stderr, f"glue FILE -x: {r.returncode} {r.stderr}")
    r = glue("no/such/file.py")
    expect(r.returncode == 2 and "not a tracked file (a path from the repo root): no/such/file.py" in r.stderr and "file(s) checked" not in r.stdout,
           f"glue no/such/file.py: {r.returncode} {r.stdout} {r.stderr}")
    (repo / "scripts" / "new.py").write_text("x = 1\n")
    r = glue("scripts/a.py", "scripts/new.py")
    expect(r.returncode == 2 and "not a tracked file (a path from the repo root): scripts/new.py" in r.stderr,
           f"glue, an untracked file among tracked ones: {r.returncode} {r.stderr}")
    (repo / "scripts" / "new.py").unlink()
    r = glue("scripts/a.py")
    expect(r.returncode == 1 and "scripts/a.py: python 3, 2 at" in r.stderr, f"glue, a tracked file: {r.returncode} {r.stderr}")
    (repo / "scripts" / "a.py").write_text("x = 1; y = 2; z = 3\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.py: python 3, 2 at" in r.stderr,
           f"glue, a statement more on one line: {r.returncode} {r.stderr}")
    closing = r.stderr.splitlines()[-1] if r.stderr else ""
    expect(r.returncode == 1 and -1 < closing.find("an upstream option, a typed option, a systemd or Linux primitive, or nothing")
           < closing.find("exception that needs an issue: a scripts/glue-ratchet/<path>.allow row"),
           f"glue, a red pass names the replacement in the deglue order before the allow row: {closing}")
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
    rows("scripts/test-b.py", "python-test\t1\t#1153\twhen test-b.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception for a moved test: {r.returncode} {r.stderr}")
    reset()
    (repo / "scripts" / "test-d.py").write_text("x = 1\ny = 2\nz = 3\n")
    rows("scripts/test-d.py", "python-test\t2\t#1953\twhen test-d.py goes\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "python-test ceiling 2 below 3 now: raise it to 3" in r.stderr,
           f"glue, a row below the file's count now, #1885's 506 at 508: {r.returncode} {r.stderr}")
    r = glue(staged=True)
    (repo / "scripts" / "test-d.py").write_text("x = 1\ny = 2\n")
    r = glue(staged=True)
    expect(r.returncode == 1 and "ceiling 2 below 3 now" in r.stderr,
           f"glue, the hook on a row below the staged count, not the working tree's: {r.returncode} {r.stderr}")
    rows("scripts/test-d.py", "python-test\t3\t#1953\twhen test-d.py goes\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, a row at the file's count now: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "test-d at its row")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "scripts" / "test-d.py").write_text("x = 1\ny = 2\nz = 3\nq = 4\n")
    r = glue()
    expect(r.returncode == 0, f"glue, a test grown past a row as main has it, not held: {r.returncode} {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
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
    (repo / "flake-modules").mkdir()
    (repo / "flake-modules" / "x-check.nix").write_text(EXTEND)
    (repo / "m.nix").write_text(EXTEND.replace("h.extendModules", '"extendModules"'))
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "flake-modules/x-check.nix: extendModules 1, 0 at" in r.stderr
           and "m.nix" not in r.stderr, f"glue, a new check file with one extendModules call: {r.returncode} {r.stderr}")
    rows("flake-modules/x-check.nix", "extendModules\t1\t#2433\twhen the check evaluates the module alone\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, an extendModules row up to its count: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "an extendModules call")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "flake-modules" / "x-check.nix").write_text(EXTEND + "\n")
    r = glue()
    expect(r.returncode == 0 and "totals extendModules: 1" in r.stdout,
           f"glue, a file kept at its base count: {r.returncode} {r.stdout} {r.stderr}")
    (repo / "flake-modules" / "x-check.nix").write_text(EXTEND.replace("[ ]", "(h.extendModules { modules = [ ]; })"))
    r = glue()
    expect(r.returncode == 1 and "flake-modules/x-check.nix: extendModules 2, 1 at" in r.stderr,
           f"glue, a second call over the base and its row: {r.returncode} {r.stderr}")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    reset()
    (repo / "flake-modules").mkdir()
    (repo / "flake-modules" / "y-check.nix").write_text(FAILING)
    (repo / "modules" / "core").mkdir(parents=True)
    (repo / "modules" / "core" / "checks.nix").write_text(FAILING)
    (repo / "y.nix").write_text(FAILING.replace("!a.assertion)", "a.assertion)").replace("! x.", "x."))
    (repo / "modules" / "x.nix").write_text(FAILING)
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "flake-modules/y-check.nix: assertion-filter 2, 0 at" in r.stderr
           and "flake-modules/y-check.nix: hasInfix 1, 0 at" in r.stderr
           and "modules/x.nix: assertion-filter 2, 0 at" in r.stderr and "modules/x.nix: hasInfix" not in r.stderr
           and "checks.nix" not in r.stderr and " y.nix" not in r.stderr and "lint-ratchet glue: 3 problem(s)" in r.stderr,
           f"glue, a check redefining failing, a filter outside flake-modules, the shared helper, hasInfix outside "
           f"flake-modules, names that only start with the counted ones: {r.returncode} {r.stderr}")
    rows("modules/x.nix", "assertion-filter\t2\t#2435\twhen it uses failedAssertions\n")
    rows("flake-modules/y-check.nix", "assertion-filter\t2\t#2435\twhen it uses failedAssertions\n"
         "hasInfix\t1\t#2435\twhen it reads facts\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, assertion-filter and hasInfix rows up to their counts: {r.returncode} {r.stderr}")
    reset()
    python_row = "python\t9\t#2437\twhen the exporter goes\n"
    (repo / "scripts" / "x-metrics.py").write_text(PROM)
    (repo / "scripts" / "test-x-metrics.py").write_text(PROM)
    (repo / "scripts" / "w-metrics.py").write_text(PROM.replace("# HELP x_up Up.", "# TYPE x_up gauge"))
    (repo / "scripts" / "y.py").write_text(PROM.replace("# HELP x_up Up.", "x_up 1"))
    (repo / "scripts" / "z.py").write_text("# HELP x_up Up.\n" + PROM.replace("# HELP", ""))
    for name in ("x-metrics.py", "w-metrics.py", "y.py", "z.py"):
        rows(f"scripts/{name}", python_row)
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 1 and "scripts/x-metrics.py: textfile-writer 1, 0 at" in r.stderr
           and "scripts/w-metrics.py: textfile-writer 1, 0 at" in r.stderr
           and "lint-ratchet glue: 2 problem(s)" in r.stderr,
           f"glue, a new exporter with its own textfile writer is refused, alone: {r.returncode} {r.stderr}")
    writer_row = "textfile-writer\t1\t#2437\twhen it writes through the shared module\n"
    rows("scripts/x-metrics.py", python_row + writer_row)
    rows("scripts/w-metrics.py", python_row + writer_row)
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, a textfile-writer row up to its count: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "an exporter")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "scripts" / "x-metrics.py").write_text(PROM + "\n")
    r = glue()
    expect(r.returncode == 0 and "totals scripts-textfile-writer: 2" in r.stdout,
           f"glue, an exporter kept at its base count: {r.returncode} {r.stdout} {r.stderr}")
    (repo / "scripts" / "x-metrics.py").write_text(PROM + '    os.replace(path, f"{path}.old")\n')
    r = glue()
    expect(r.returncode == 1 and "scripts/x-metrics.py: textfile-writer 2, 1 at" in r.stderr,
           f"glue, a second os.replace over the base and its row: {r.returncode} {r.stderr}")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    reset()
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    allow = rows("scripts/a.py", "python\t3\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception up to its count: {r.stderr}")
    allow.write_text("python\t2\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 1 and "python 3, 2 at" in r.stderr and "at or below 2" in r.stderr
           and "not in" in r.stderr
           and "allow row with its category" in r.stderr, f"glue, over the exception: {r.stderr}")
    allow.write_text("python\t4\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, a ceiling above the count stands: {r.returncode} {r.stderr}")
    allow.write_text("python\t3\t#1116\twhen a.py goes\n")
    gone = rows("scripts/none.py", "python\t3\t#1116\tx\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/none.py is gone" in r.stderr,
           f"glue, a row file whose path is gone: {r.stderr}")
    gone.unlink()
    stray = repo / "scripts" / "glue-ratchet" / "scripts" / "a.py"
    stray.write_text("python\t3\t#1116\tx\n")
    r = glue()
    expect(r.returncode == 2 and "want scripts/glue-ratchet/<path>.allow" in r.stderr,
           f"glue, a row file without .allow: {r.returncode} {r.stderr}")
    stray.unlink()
    for bad in ("", "python\tthree\t#1116\tx\n", "python\t3\tx\ty\n", "python\t3\t#1116\t \n",
                "python\t3\tdocs/adr/none.md\tx\n", "python\t\u00b2\t#1116\tx\n",
                "python\t3\tdocs/adr/../w.nix\tx\n", "scripts/a.py\tpython\t3\t#1116\tx\n",
                "python\t3\t#1\tx\n" * 2, "python\t3\t#1911\tx\nnix\t1\t#1911\tx\n", "python\t3\t#1\n",
                "pyhton\t3\t#1\tx\n"):
        allow.write_text(bad)
        r = glue()
        expect(r.returncode == 2, f"glue, exception {bad!r}: {r.returncode} {r.stderr}")
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "docs" / "adr" / "0001-glue.md").write_text("# glue\n")
    allow.write_text("python\t3\tdocs/adr/0001-glue.md\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 0, f"glue, an exception citing an ADR: {r.returncode} {r.stderr}")
    git(repo, "add", "scripts/a.py", "docs")
    r = glue("scripts/a.py", staged=True)
    expect(r.returncode == 1 and "python 3, 2 at" in r.stderr,
           f"glue, the hook reads the index's allow file, not an unstaged one: {r.returncode} {r.stderr}")
    git(repo, "add", str(allow))
    r = glue("scripts/a.py", staged=True)
    expect(r.returncode == 0, f"glue, the hook with the exception staged: {r.returncode} {r.stderr}")
    allow.write_text("python\t2\t#1116\twhen a.py goes\n")
    r = glue("scripts/a.py", staged=True)
    expect(r.returncode == 0,
           f"glue, the hook reads a staged row file, not its unstaged edit: {r.returncode} {r.stderr}")
    allow.write_text("python\t3\tdocs/adr/0001-glue.md\twhen a.py goes\n")
    git(repo, "commit", "-qm", "an exception lands")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    r = glue()
    expect(r.returncode == 0, f"glue, on main the base is the head and its exception stands: {r.returncode} {r.stderr}")
    (repo / "w.nix").write_text(WRITER + "\n")
    git(repo, "commit", "-qam", "another file")
    r = glue()
    expect(r.returncode == 0, f"glue, an unchanged file at its ceiling passes: {r.returncode} {r.stderr}")
    allow.write_text("python\t2\t#1116\twhen a.py goes\n")
    git(repo, "commit", "-qam", "a ceiling below the count")
    r = glue()
    expect(r.returncode == 1 and "ceiling 2 at or below 3" in r.stderr and "edited" in r.stderr,
           f"glue, a file below its ceiling still asks to drop: {r.returncode} {r.stderr}")
    allow.write_text("python\t3\t#1116\twhen a.py goes\n")
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nw = 3\n")
    git(repo, "commit", "-qam", "a.py rewritten at its count")
    r = glue()
    expect(r.returncode == 0, f"glue, a changed file at its unchanged ceiling passes: {r.returncode} {r.stderr}")
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nz = 3\nq = 4\n")
    git(repo, "commit", "-qam", "a.py grows")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.py: python 4, 3 at" in r.stderr,
           f"glue, a grown file past its ceiling fails: {r.returncode} {r.stderr}")
    reset()
    git(repo, "rm", "-q", str(allow))
    git(repo, "commit", "-qm", "main drops the a.py row")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    rows("scripts/a.py", "python\t3\t#1116\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 1 and "python ceiling 3 at or below 3" in r.stderr and "not in" in r.stderr
           and "grants nothing" in r.stderr,
           f"glue, a line main dropped comes back for an unchanged file at its count: {r.returncode} {r.stderr}")
    git(repo, "add", str(allow))
    r = glue(staged=True)
    expect(r.returncode == 1 and "not in" in r.stderr,
           f"glue, the hook on a line main dropped coming back: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "the dropped row back")
    r = glue()
    expect(r.returncode == 1 and "not in" in r.stderr,
           f"glue, a committed row main dropped, read against the base's rows: {r.returncode} {r.stderr}")
    git(repo, "reset", "-q", "--soft", "HEAD~1")
    allow.write_text("python\t4\t#1116\twhen a.py goes\n")
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nz = 3\nq = 4\n")
    r = glue()
    expect(r.returncode == 0, f"glue, a line main lacks that raises a ceiling: {r.returncode} {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    reset()
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    reset()
    (repo / "scripts" / "glue-ratchet.allow").write_text("scripts/a.py\tpython\t2\t#1839\twhen a.py goes\n"
                                                          "scripts/a.sh\tshell\t2\t#1839\twhen a.sh goes\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "the legacy allow file")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "rm", "-q", "scripts/glue-ratchet.allow")
    rows("scripts/a.py", "python\t2\t#1839\twhen a.py goes\n")
    rows("scripts/a.sh", "shell\t2\t#1839\twhen a.sh goes\n")
    git(repo, "add", ".")
    r = glue()
    expect(r.returncode == 0, f"glue, the legacy file's rows moved to row files: {r.returncode} {r.stderr}")
    git(repo, "commit", "-qm", "rows and a stale legacy file")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "scripts" / "glue-ratchet.allow").write_text("scripts/a.py\tpython\t2\t#1839\tx\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "the legacy file back")
    git(repo, "rm", "-q", str(repo / "scripts" / "glue-ratchet" / "scripts" / "a.py.allow"))
    git(repo, "commit", "-qm", "main drops the a.py row")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    rows("scripts/a.py", "python\t2\t#1839\twhen a.py goes\n")
    r = glue()
    expect(r.returncode == 1 and "not in" in r.stderr,
           f"glue, a base with row files ignores a legacy file that came back: {r.returncode} {r.stderr}")
    git(repo, "add", ".")
    git(repo, "rm", "-q", "scripts/glue-ratchet.allow")
    git(repo, "commit", "-qm", "rows for a.py and a.sh")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "switch", "-qc", "py")
    (repo / "scripts" / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    rows("scripts/a.py", "python\t3\t#1839\twhen a.py goes\n")
    git(repo, "commit", "-qam", "a.py grows")
    git(repo, "switch", "-qc", "sh", "origin/main")
    (repo / "scripts" / "a.sh").write_text("#!/bin/sh\n# note\necho a\necho b\necho c\n")
    rows("scripts/a.sh", "shell\t3\t#1839\twhen a.sh goes\n")
    git(repo, "commit", "-qam", "a.sh grows")
    merged = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), "merge", "-q",
                             "--no-edit", "py"], capture_output=True, text=True, env=CLEAN)
    r = glue()
    expect(merged.returncode == 0 and r.returncode == 0,
           f"glue, two branches raising different scripts merge without conflict and pass: {merged.stdout} "
           f"{merged.stderr} {r.returncode} {r.stderr}")
    git(repo, "merge", "--abort") if merged.returncode else None
    git(repo, "switch", "-q", "--detach", "origin/main")
    (repo / "scripts" / "a.py").write_text("x = 1\n")
    git(repo, "commit", "-qam", "a.py falls, its row untouched")
    r = glue()
    expect(r.returncode == 0, f"glue, a falling count needs no row edit: {r.returncode} {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~6")
    reset()
    big = "".join(f"x{i} = {i}\n" for i in range(640))
    (repo / "scripts" / "a.py").write_text(big)
    allow = rows("scripts/a.py", "python\t617\t#1\tx\npython\t+18\t#2\ty\npython\t+4\t#3\tz\n")
    r = glue()
    expect(r.returncode == 1 and "scripts/a.py: python 640, " in r.stderr,
           f"glue, 640 over 617+18+4: {r.returncode} {r.stderr}")
    (repo / "scripts" / "a.py").write_text("".join(big.splitlines(True)[:639]))
    r = glue()
    expect(r.returncode == 0, f"glue, 639 at 617+18+4: {r.returncode} {r.stderr}")
    rows("scripts/a.sh", "shell\t9\t#4\tw\n")
    r = glue()
    expect(r.returncode == 0 and "totals allow-rows: 2\n" in r.stdout and "totals allow-ceiling: 648\n" in r.stdout,
           f"glue totals, the row files' rows and ceilings 617+18+4 and 9: {r.returncode} {r.stdout} {r.stderr}")
    allow.write_text("python\t617\t#1\tx\npython\t620\t#2\ty\n")
    r = glue()
    expect(r.returncode == 2 and "listed twice" in r.stderr, f"glue, two base rows: {r.returncode} {r.stderr}")
    allow.write_text("python\t+4\t#3\tz\n")
    r = glue()
    expect(r.returncode == 2 and "no base row" in r.stderr, f"glue, an increment alone: {r.returncode} {r.stderr}")
    reset()
    (repo / "scripts" / "a.py").write_text("x = (\n")
    r = glue()
    expect(r.returncode == 2 and "scripts/a.py" in r.stderr, f"glue, a syntax error: {r.returncode} {r.stderr}")

with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    shutil.copy(HERE.parent / ".gitattributes", repo)
    (repo / "docs").mkdir()
    (repo / "docs" / "monitoring.md").write_text("# m\n\n## anchor\n\n- one\n\n## next\n")
    allow = repo / "scripts" / "glue-ratchet" / "scripts" / "a.py.allow"
    allow.parent.mkdir(parents=True)
    allow.write_text("python\t617\t#1\tx\npython\t+18\t#2\ty\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")

    def git_run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args],
                              capture_output=True, text=True, env=CLEAN)

    for b in ("A", "B"):
        git(repo, "switch", "-qc", b, "main")
        (repo / "docs" / "monitoring.md").write_text(f"# m\n\n## anchor\n\n- one\n- {b}\n\n## next\n")
        git(repo, "commit", "-qam", b)
    git(repo, "switch", "-q", "A")
    merged = git_run("merge", "-q", "--no-edit", "B")
    doc = (repo / "docs" / "monitoring.md").read_text()
    expect(merged.returncode == 0 and "- A\n" in doc and "- B\n" in doc and "## anchor\n" in doc and "## next\n" in doc,
           f"union: two bullets in monitoring.md merge clean: {merged.stdout} {merged.stderr} {doc}")
    remerge = git_run("show", "--remerge-diff", "--format=", "HEAD")
    expect(remerge.returncode == 0 and remerge.stdout == "", f"union: the remerge-diff is empty: {remerge.stdout}")
    for path in ("docs/factory-states.md", allow.relative_to(repo).as_posix(), "scripts/a.py", "a.yaml"):
        attr = git_run("check-attr", "merge", "--", path)
        expect(attr.stdout.endswith(": merge: unspecified\n"), f"union: {path} keeps the default merge: {attr.stdout}")
    git(repo, "switch", "-qc", "pr", "main")
    allow.write_text("python\t617\t#1\tx\npython\t+18\t#2\ty\npython\t+4\t#3\tz\n")
    git(repo, "commit", "-qam", "pr appends +4")
    for what, rows in (("a reworded row", "python\t617\t#1\tx\npython\t+18\t#2\tretire when #2 closes\n"),
                       ("a dropped row", "python\t617\t#1\tx\n")):
        git(repo, "switch", "-qC", "main2", "main")
        allow.write_text(rows)
        git(repo, "commit", "-qam", what)
        tree = git_run("merge-tree", "--write-tree", "main2", "pr")
        expect(tree.returncode == 1 and "CONFLICT (content): Merge conflict in scripts/glue-ratchet/" in tree.stdout,
               f"union: {what} on main against an appended row conflicts, no summed ceiling: {tree.stdout}")

wrappers = os.environ.get("HEAVY_LOCK_WRAPPERS")
expect(bool(wrappers), "heavy lock: HEAVY_LOCK_WRAPPERS unset, run devenv tasks run nixos:lint-ratchet-test")
if wrappers:
    with tempfile.TemporaryDirectory() as tmp:
        repo = pathlib.Path(tmp)
        (repo / "scripts").mkdir()
        shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
        (repo / "w.nix").write_text(WRITER)
        git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "day one")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        (repo / "w.nix").write_text(WRITER + "\n")
        lock = repo / "heavy-work.lock"
        lock.touch()
        held = {k: v for k, v in CLEAN.items() if k not in ("HEAVY_LOCK_HELD", "NIXOS_QA_LOCKED")} | {
            "PATH": f"{wrappers}:{CLEAN['PATH']}", "HEAVY_LOCK": str(lock), "HEAVY_LOCK_WAIT_MAX": "2"}
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1]); "
                                   "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(120)",
                                   str(lock)], stdout=subprocess.PIPE, text=True)
        try:
            ready = holder.stdout is not None and select.select([holder.stdout], [], [], 30)[0]
            expect(bool(ready) and holder.stdout.readline() == "held\n", "heavy lock: the holder took it within 30 s")
            plain = subprocess.run(["nix-instantiate", "--parse", "w.nix"], cwd=repo, capture_output=True, text=True,
                                   env=held, timeout=60)
            expect(plain.returncode == 0, f"heavy lock: a plain parse is no heavy job and runs while the lock is held (#2226): {plain.returncode}")
            r = subprocess.run([sys.executable, "scripts/lint_ratchet.py", "glue", "w.nix"], cwd=repo,
                               capture_output=True, text=True, env=held, timeout=60)
            expect(r.returncode == 0 and "1 changed file(s) checked" in r.stdout, f"heavy lock: the ratchet's parse runs while another process holds the lock: "
                   f"{r.returncode} {r.stdout} {r.stderr}")
        finally:
            holder.kill()
            holder.wait()

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: the glue ratchet holds")
