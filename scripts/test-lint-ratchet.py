#!/usr/bin/env python3
"""scripts/lint_ratchet.py nix in a scratch repo whose origin/main is its first commit, statix and deadnix real (from
PATH), each case from that commit: statix and deadnix findings against the base blob (one fewer passes, one more
fails, a new file needs none), a deleted file, a rename, the hook reading the index, the gate's totals,
LINT_RATCHET_UPSTREAM, the hook's HEAD fallback without origin/main against the gate's exit 2, a merge committed
through the hook, statix or deadnix missing from PATH (one line, exit 2), a syntax error, a non-ASCII name, the hook
before a first commit, and the retired comments mode refused."""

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

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: the statix and deadnix ratchets hold")
