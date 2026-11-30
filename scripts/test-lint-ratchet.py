#!/usr/bin/env python3
"""scripts/lint_ratchet.py: each comment rule refuses its bad sample and passes the five kinds CLAUDE.md's Comment
Policy allows, in .nix and .py; YAML and TOML comments counted outside block scalars and strings; then the ratchets
in a scratch repo with a fake origin/main, statix and deadnix real (from PATH), each case from the same commit: a
count over its entry, under it, a risen entry, a new file over the new-file limits, comments moved from a .nix file
into a new YAML file (passing only while the touched files' total holds), new statix and deadnix findings, FILE
arguments scoping the check, a stale entry, the generator only lowering, and an unreadable file exiting 2."""

import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lint_ratchet", HERE / "lint_ratchet.py")
assert spec and spec.loader
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

ALLOWED = {
    "consequence": "# NOT security.lockKernelModules: it breaks on-demand module loading after boot.",
    "upstream-link": "# https://wiki.hyprland.org/Configuring/Variables/#input",
    "fixme": "# FIXME: waiting on nixpkgs#123456; the module asserts on empty extraCommands.",
    "pin": "# mkForce: the desktop module sets this too and we must win.",
    "header": "# Port-scoping rules for the NixOS firewall, emitted for BOTH backends.",
}
BAD_NIX = {
    "commented-out-code": "{\n  # services.foo.enable = true;\n  x = 1;\n}\n",
    "path-header": "# modules/core/boot.nix\n{\n  x = 1;\n}\n",
    "long-block": "{\n  # one\n  # two\n  # three\n  # four\n  x = 1;\n}\n",
    "label-comment": "{\n  y = 2;\n\n  # Cursor\n  cursor_shape = \"block\";\n}\n",
    "history": "{\n  y = 2;\n  # previously this ran hourly\n  x = 1;\n}\n",
}
BAD_PY = {
    "commented-out-code": "x = 1\n# print(x)\n",
    "path-header": "# boot.py\nx = 1\n",
    "long-block": "x = 1\n# one\n# two\n# three\n# four\ny = 2\n",
    "label-comment": "x = 1\n\n# Retry count\nretry_count = 3\n",
    "history": "x = 1\n# see #42 for why\ny = 2\n",
}
failures = []


def rules(path: str, src: str) -> list[str]:
    comments = L.nix_comments(src)[0] if path.endswith(".nix") else L.py_comments(src)
    return [rule for _, rule, _ in L.shapes(path, src.splitlines(), comments)]


def expect(ok: bool, what: str) -> None:
    if not ok:
        failures.append(what)


for rule in BAD_NIX:
    expect(rule in rules("modules/core/boot.nix", BAD_NIX[rule]), f"{rule}: .nix bad sample not refused")
    expect(rule in rules("scripts/boot.py", BAD_PY[rule]), f"{rule}: .py bad sample not refused")
for kind, text in ALLOWED.items():
    nix = f"{text}\n{{\n  y = 2;\n\n  {text}\n  input.kb_layout = \"se\";\n}}\n"
    expect(rules("modules/core/firewall.nix", nix) == [], f"{kind}: .nix allowed sample refused")
    py = f"{text}\nimport os\n\n{text}\nINPUT = os.environ\n"
    expect(rules("scripts/firewall.py", py) == [], f"{kind}: .py allowed sample refused")
expect(rules("a.nix", "{\n  x = ''\n    # shell, not Nix\n  '';\n}\n") == [], "a # in a '' string read as Nix")
expect(L.nix_comments("{\n  x = 1; # why\n}\n")[0][0].full is False, "a trailing comment read as a full line")
data = "a: 1  # one\nb: |\n  # in a block scalar\nc: 'x # quoted'\nd: it's # two\n# three\n"
expect([c.line for c in L.data_comments(data)] == [1, 5, 6], "YAML comments: block scalar, quote, plain text")
toml = 'a = 1 # one\nb = """\n# in a string\n"""\n# two\n'
expect([c.line for c in L.data_comments(toml)] == [1, 5], "TOML comments: a triple-quoted string")
labels = "{\n  # Cursor\n  cursor_shape = 1;\n  cursor_blink = 1;\n  cursor_size = 1;\n  cursor_theme = 1;\n}\n"
expect(rules("a.nix", labels) == [], "a label over four entries refused")


def git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True,
                   capture_output=True)


def lint(repo: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "scripts/lint_ratchet.py", *args], cwd=repo, capture_output=True,
                          text=True)


def entries_of(repo: pathlib.Path) -> dict[str, dict[str, int]]:
    return json.loads((repo / L.BASELINE).read_text())


FIVE = "{\n  # one\n  a = 1;\n  # two\n  b = 1;\n  # three\n  c = 1;\n  # four\n  d = 1;\n  # five\n  e = 1;\n}\n"
MOVED = "# one\na: 1\n# two\nb: 1\n# three\nc: 1\n# four\nd: 1\n# five\ne: 1\n"

with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    (repo / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n}\n")
    (repo / "b.py").write_text("x = 1  # why\n")
    (repo / "f.nix").write_text(FIVE)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    expect(lint(repo, "baseline").returncode == 0, "baseline: day one not written")
    expect(entries_of(repo)["a.nix"] == {"comments": 2, "shapes": 0, "statix": 1, "deadnix": 0},
           f"day one a.nix: {entries_of(repo)}")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "day one")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def case(name: str) -> str:
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "clean", "-qfd")
        return name

    for mode in ("comments", "nix"):
        r = lint(repo, mode)
        expect(r.returncode == 0, f"{mode} on day one: {r.stderr}")

    case("one more comment")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n  # three\n  z = 3;\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 1 and "a.nix: comments 3 over its limit 2" in r.stderr, f"one more comment: {r.stderr}")
    expect("rise from 2 to 3: a.nix" in r.stderr, f"one more comment, the total: {r.stderr}")
    lint(repo, "baseline")
    expect(entries_of(repo)["a.nix"]["comments"] == 2, "baseline raised an entry")

    case("one comment fewer")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 1 and "under its entry 2" in r.stderr, f"one comment fewer: {r.stderr}")
    lint(repo, "baseline")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 0, f"after lowering: {r.stderr}")

    case("a risen entry")
    risen = entries_of(repo)
    risen["b.py"]["comments"] = 5
    (repo / L.BASELINE).write_text(json.dumps(risen))
    r = lint(repo, "comments", "b.py")
    expect(r.returncode == 1 and "b.py comments 5 rises over 1 (origin/main)" in r.stderr, f"risen: {r.stderr}")

    case("a new file over the cap")
    (repo / "c.py").write_text("x = 1\n# 1\nx = 1\n# 2\ny = 1\n# 3\nz = 1\n# 4\nw = 1\n")
    git(repo, "add", "c.py")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 1 and "c.py: comments 4 over its limit 3" in r.stderr, f"new file cap: {r.stderr}")
    lint(repo, "baseline")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 1 and "c.py comments 4 rises over 3 (the new-file limit)" in r.stderr,
           f"new entry over the cap: {r.stderr}")

    case("comments moved into a new YAML file")
    (repo / "f.nix").write_text("{\n  a = 1;\n  b = 1;\n  c = 1;\n  d = 1;\n  e = 1;\n}\n")
    (repo / "g.yaml").write_text(MOVED)
    git(repo, "add", "g.yaml")
    lint(repo, "baseline")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"five comments moved from f.nix to a new g.yaml: {r.stderr}")
    case("comments moved into a new YAML file, and one added")
    (repo / "f.nix").write_text("{\n  a = 1;\n  b = 1;\n  c = 1;\n  d = 1;\n  e = 1;\n}\n")
    (repo / "g.yaml").write_text(MOVED + "# six\nf: 1\n")
    git(repo, "add", "g.yaml")
    lint(repo, "baseline")
    r = lint(repo, "comments")
    expect(r.returncode == 1 and "rise from 5 to 6: f.nix g.yaml" in r.stderr
           and "g.yaml comments 6 rises over 3 (the new-file limit)" in r.stderr,
           f"five moved and one added: {r.stderr}")

    case("new statix, deadnix and rule findings")
    (repo / "d.nix").write_text("{ pkgs, ... }:\n{\n  x.a = 1;\n  x.b = 2;\n  x.c = 3;\n}\n")
    (repo / "e.py").write_text("# previously hourly\nx = 1\n")
    git(repo, "add", "d.nix", "e.py")
    r = lint(repo, "nix", "d.nix")
    expect(r.returncode == 1 and "d.nix: statix" in r.stderr and "d.nix:3: statix-W20" in r.stderr,
           f"new file statix: {r.stderr}")
    expect("d.nix: deadnix 1 over its limit 0" in r.stderr and "d.nix:1: deadnix: Unused lambda pattern: pkgs"
           in r.stderr, f"new file deadnix: {r.stderr}")
    r = lint(repo, "comments", "e.py")
    expect(r.returncode == 1 and "e.py:1: history: previously hourly" in r.stderr, f"new file rule: {r.stderr}")

    case("FILE arguments")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n}\n")
    r = lint(repo, "comments", "b.py")
    expect(r.returncode == 0, f"FILE arguments check those files alone: {r.stderr}")

    case("a stale entry")
    git(repo, "rm", "-qf", "b.py")
    r = lint(repo, "comments")
    expect(r.returncode == 1 and "b.py: baseline entry names no tracked file" in r.stderr, f"stale: {r.stderr}")
    lint(repo, "baseline")
    expect("b.py" not in entries_of(repo), "baseline kept a deleted file's entry")

    case("unreadable")
    (repo / "a.nix").write_text("{\n  x = \'\'\n    unclosed\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 2 and "a.nix: unbalanced" in r.stderr, f"unreadable: {r.returncode} {r.stderr}")

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: every rule refuses its bad sample, the five allowed kinds pass, the ratchets hold")
