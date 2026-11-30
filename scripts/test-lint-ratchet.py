#!/usr/bin/env python3
"""scripts/lint_ratchet.py: each comment rule refuses its bad sample and passes the five kinds CLAUDE.md's Comment
Policy allows (and allowed comments using the rules' trigger words), in .nix, .py, YAML and TOML; the scanners' edge
cases; then the ratchets in a scratch repo whose origin/main is its first commit, statix and deadnix real (from
PATH), each case from that commit: a comment more or fewer in a changed file, a new file over the cap, comments moved
from a .nix file into a new YAML file (passing only while the changed files' total holds), a rename, a finding on an
added line or inside a lengthened long block, statix and deadnix findings against the base blob (one fewer passes,
one more fails, a new file needs none), the gate's totals and its absolute rules, the hook's HEAD fallback without
origin/main against the gate's exit 2, statix or deadnix missing from PATH (one line, exit 2), a syntax error, a
non-ASCII name and an unreadable file."""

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

ALLOWED = {
    "consequence": "# NOT security.lockKernelModules: it breaks on-demand module loading after boot.",
    "upstream-link": "# https://wiki.hyprland.org/Configuring/Variables/#input",
    "fixme": "# FIXME: waiting on nixpkgs#123456; the module asserts on empty extraCommands.",
    "pin": "# mkForce: the desktop module sets this too and we must win.",
    "header": "# Port-scoping rules for the NixOS firewall, emitted for BOTH backends.",
    "consequence, purpose": "# the key is used to sign closures, so rotating it breaks every worker",
    "upstream link, dated": "# https://example.com/blog/2024-01-02-release",
    "upstream link, slug": "# https://nixos.org/manual/nixos/stable/#sec-what-was-changed",
    "upstream link, query": "# https://example.com/release?date=2024-01-02",
    "pin, dated": "# pinned to unstable-2026-07-17: newer breaks the parser",
    "revisit trigger": "# revisit after 2027-01-01 if the upstream fix has landed",
    "consequence, colour": "# #282828 is the bar's background: a lighter one hides the clock",
    "consequence, short colour": "# #333 is the border colour: a darker one hides the focus ring",
    "fixme, lowercase": "# fixme: nixpkgs #12345 must land before the module drops its override",
    "consequence, verb first": "# return early: the unit is not up yet",
    "consequence, listed": "# - fix: pin the image, the tag moves under us",
}
BAD_NIX = {
    "commented-out-code": "{\n  # services.foo.enable = true;\n  x = 1;\n}\n",
    "path-header": "# This is the boot module\n{\n  x = 1;\n}\n",
    "long-block": "{\n  # one\n  # two\n  # three\n  # four\n  x = 1;\n}\n",
    "label-comment": "{\n  y = 2;\n\n  # Cursor\n  cursor_shape = \"block\";\n}\n",
    "history": "{\n  y = 2;\n  # previously this ran hourly\n  x = 1;\n}\n",
}
BAD_PY = {
    "commented-out-code": "x = 1\n# print(x)\n",
    "path-header": "#!/usr/bin/env python3\n# boot.py\nx = 1\n",
    "long-block": "x = 1\n# one\n# two\n# three\n# four\ny = 2\n",
    "label-comment": "x = 1\n\n# Retry count\nretry_count = 3\n",
    "history": "x = 1\n# see #42 for why\ny = 2\n",
}
BAD_YAML = ["# enabled: true", "# - job_name: node"]
YAML_PROSE = ["# note:", "# - fix: pin the image, the tag moves"]
MORE_HISTORY = ["# this used to run hourly", "# moved here on 2026-08-25", "# the fix from PR 12"]
failures = []


def rules(path: str, src: str) -> list[str]:
    comments = ratchet.scan(path, src)[0]
    return [finding.rule for finding in ratchet.shapes(path, src.splitlines(), comments)]


def lines_of(path: str, src: str) -> list[int]:
    return [comment.line for comment in ratchet.scan(path, src)[0]]


def expect(ok: bool, what: str) -> None:
    if not ok:
        failures.append(what)


for rule in BAD_NIX:
    expect(rule in rules("modules/core/boot.nix", BAD_NIX[rule]), f"{rule}: .nix bad sample not refused")
    expect(rule in rules("scripts/boot.py", BAD_PY[rule]), f"{rule}: .py bad sample not refused")
for text in BAD_YAML:
    expect("commented-out-code" in rules("a.yaml", f"a: 1\n{text}\nb: 2\n"), f"YAML: {text} not refused")
for text in YAML_PROSE:
    expect(rules("a.yaml", f"a: 1\n{text}\nb: 2\n") == [], f"YAML prose refused: {text}")
for text in MORE_HISTORY:
    expect("history" in rules("a.nix", f"{{\n  y = 2;\n  {text}\n  x = 1;\n}}\n"), f"history: {text} not refused")
for kind, text in ALLOWED.items():
    nix = f"{text}\n{{\n  y = 2;\n\n  {text}\n  input.kb_layout = \"se\";\n}}\n"
    expect(rules("modules/core/firewall.nix", nix) == [], f"{kind}: .nix allowed sample refused")
    py = f"#!/usr/bin/env python3\n{text}\nimport os\n\n{text}\nINPUT = os.environ\n"
    expect(rules("scripts/firewall.py", py) == [], f"{kind}: .py allowed sample refused")
    for data in ("a.yaml", "a.toml"):
        sample = f"{text}\na = 1\n\n{text}\ninput = 'se'\n" if data.endswith("toml") else \
            f"{text}\na: 1\n\n{text}\ninput: se\n"
        expect(rules(data, sample) == [], f"{kind}: {data} allowed sample refused: {rules(data, sample)}")
labels = "{\n  # Cursor\n  cursor_shape = 1;\n  cursor_blink = 1;\n  cursor_size = 1;\n  cursor_theme = 1;\n}\n"
expect(rules("a.nix", labels) == [], "a label over four entries refused")
expect(lines_of("a.nix", "{\n  x = ''\n    # shell, not Nix\n  '';\n}\n") == [], "a # in a '' string read as Nix")
expect(lines_of("a.nix", "{\n  x = \"$${#a}\";\n  # one\n}\n") == [3], "$$ in a string read as an antiquotation")
expect(lines_of("a.nix", "{\n  a = ''x\\'';\n  # one\n}\n") == [3], "a backslash in a '' string read as an escape")
expect(lines_of("a.nix", "let x'' = 1; in {\n  # one\n  y = x'';\n}\n") == [2], "x'' read as a string")
expect(not any(ratchet.is_code(text, False) for text in ("return early", "del cache", "raise")), "prose read as code")
expect(not ratchet.nix_comments("{\n  x = 1; # why\n}\n")[0][0].full, "a trailing comment read as a full line")
yaml = "a: 1  # one\nb: |2-\n  # in a block scalar\nc: 'x # quoted'\nd: it's # two\ne: x=\"b # three\n" \
       "f: \"multi\n  # in a quoted scalar\n  line\"\n# four\n"
expect(lines_of("a.yaml", yaml) == [1, 5, 6, 10], f"YAML comments: {lines_of('a.yaml', yaml)}")
expect(lines_of("a.yaml", "x: a ->\n  # one\n# note: |\n  # two\n") == [2, 3, 4], "YAML: a block scalar misread")
expect(lines_of("a.yaml", "- expr: |\n    # in a block scalar\n  # one\n  for: 5m\n") == [3],
       "YAML: a list item's block scalar hides its sibling keys")
for item in ("- &a expr: |", "- - expr: |"):
    expect(lines_of("a.yaml", f"{item}\n      # in a block scalar\n    # one\n    for: 5m\n") == [3],
           f"YAML: {item} hides its sibling keys")
expect(lines_of("a.yaml", "b: !!str |\n  # in a block\nc: &a |\n  # in another\n") == [], "YAML: a tagged block scalar")
expect(rules("a.nix", "{\n  # one\n  # two\n  # three\n  # four\n  # five\n  x = 1;\n}\n").count("long-block") == 1,
       "a five-line block reported more than once")
toml = 'a = 1 # one\nb = """\n# in a string\n"""\nc = "it\'s" # two\n# three\n'
expect(lines_of("a.toml", toml) == [1, 5, 6], f"TOML comments: {lines_of('a.toml', toml)}")


CLEAN = {k: v for k, v in os.environ.items() if k != ratchet.STAGED and not k.startswith("GIT_")}


def git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True,
                   capture_output=True, env=CLEAN)


def lint(repo: pathlib.Path, *args: str, staged: bool = False) -> subprocess.CompletedProcess[str]:
    env = CLEAN | ({ratchet.STAGED: "1"} if staged else {})
    return subprocess.run([sys.executable, "scripts/lint_ratchet.py", *args], cwd=repo, capture_output=True,
                          text=True, env=env)


FIVE = "{\n  # one\n  a = 1;\n  # two\n  b = 1;\n  # three\n  c = 1;\n  # four\n  d = 1;\n  # five\n  e = 1;\n}\n"
MOVED = "# one\na: 1\n# two\nb: 1\n# three\nc: 1\n# four\nd: 1\n# five\ne: 1\n"
BLOCK = "{\n  # one\n  # two\n  # three\n  # four\n  x = 1;\n}\n"
TWO_W20 = "{\n  x.a = 1;\n  x.b = 2;\n  x.c = 3;\n  y.a = 1;\n  y.b = 2;\n  y.c = 3;\n}\n"

with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    (repo / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n}\n")
    (repo / "b.py").write_text("x = 1  # why\n")
    (repo / "f.nix").write_text(FIVE)
    (repo / "h.nix").write_text(BLOCK)
    (repo / "w.nix").write_text(TWO_W20)
    (repo / "u.nix").write_text("{ pkgs, ... }:\n{\n  x = 1;\n}\n")
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "day one")
    r = lint(repo, "comments")
    expect(r.returncode == 2 and "no merge base with origin/main" in r.stderr, f"gate, no origin/main: {r.stderr}")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n  # three\n  z = 3;\n}\n")
    git(repo, "add", "a.nix")
    r = lint(repo, "comments", "a.nix", staged=True)
    expect(r.returncode == 1 and "comparing the staged files with HEAD" in r.stderr
           and "a.nix: 3 comment lines, 2 at" in r.stderr, f"hook, no origin/main: {r.returncode} {r.stderr}")
    git(repo, "reset", "-q", "--hard")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def case() -> None:
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "clean", "-qfd")

    for mode in ("comments", "nix"):
        r = lint(repo, mode)
        expect(r.returncode == 0 and "totals" in r.stdout, f"{mode} with nothing changed: {r.stdout} {r.stderr}")
    expect("totals rule path-header: 0 (0 at" in lint(repo, "comments").stdout, "a rule at zero left out of the totals")
    git(repo, "update-ref", "refs/remotes/upstream/trunk", "HEAD")
    r = subprocess.run([sys.executable, "scripts/lint_ratchet.py", "comments"], cwd=repo, capture_output=True,
                       text=True, env=CLEAN | {"LINT_RATCHET_UPSTREAM": "upstream/trunk"})
    expect(r.returncode == 0, f"LINT_RATCHET_UPSTREAM: {r.stderr}")
    r = subprocess.run([sys.executable, "scripts/lint_ratchet.py", "comments"], cwd=repo, capture_output=True,
                       text=True, env=CLEAN | {"LINT_RATCHET_UPSTREAM": "upstream/none"})
    expect(r.returncode == 2 and "upstream/none" in r.stderr, f"a missing LINT_RATCHET_UPSTREAM: {r.stderr}")
    for tool, other in (("statix", "deadnix"), ("deadnix", "statix")):
        with tempfile.TemporaryDirectory() as bare:
            for kept in ("git", other):
                pathlib.Path(bare, kept).symlink_to(shutil.which(kept))
            r = subprocess.run([sys.executable, "scripts/lint_ratchet.py", "nix"], cwd=repo, capture_output=True,
                               text=True, env=CLEAN | {"PATH": bare})
        expect(r.returncode == 2 and len(r.stderr.splitlines()) == 1 and f"{tool} not found" in r.stderr
               and "devenv" in r.stderr, f"{tool} missing from PATH: one line, exit 2: {r.returncode} {r.stderr}")

    case()
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n  # three\n  z = 3;\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 1 and "a.nix: 3 comment lines, 2 at" in r.stderr, f"one comment more: {r.stderr}")
    expect("rise from 2 to 3: a.nix" in r.stderr, f"one comment more, the total: {r.stderr}")

    case()
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n}\n")
    r = lint(repo, "comments", "a.nix", "b.py")
    expect(r.returncode == 0 and "not checked: b.py" in r.stdout, f"one comment fewer: {r.stdout} {r.stderr}")

    case()
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n  # three\n  z = 3;\n}\n")
    git(repo, "add", "a.nix")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n}\n")
    r = lint(repo, "comments", "a.nix", staged=True)
    expect(r.returncode == 1 and "a.nix: 3 comment lines, 2 at" in r.stderr,
           f"the hook reads the index, not the working tree: {r.stderr}")
    r = lint(repo, "comments", staged=True)
    expect("totals" not in r.stdout, f"the hook with no file prints no totals: {r.stdout}")

    case()
    (repo / "c.py").write_text("x = 1\n# one\nx = 1\n# two\ny = 1\n# three\nz = 1\n")
    git(repo, "add", "c.py")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 0, f"a new file at the cap: {r.stderr}")
    (repo / "c.py").write_text("x = 1\n# one\nx = 1\n# two\ny = 1\n# three\nz = 1\n# four\nw = 1\n")
    git(repo, "add", "c.py")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 1 and "c.py: a new file with 4 comment lines, over 3" in r.stderr,
           f"a new file over the cap: {r.stderr}")

    for extra, ok in (("", True), ("# six\nf: 1\n", False)):
        case()
        (repo / "f.nix").write_text("{\n  a = 1;\n  b = 1;\n  c = 1;\n  d = 1;\n  e = 1;\n}\n")
        (repo / "g.yaml").write_text(MOVED + extra)
        git(repo, "add", "g.yaml")
        r = lint(repo, "comments")
        if ok:
            expect(r.returncode == 0, f"five comments moved from f.nix to a new g.yaml: {r.stderr}")
        else:
            expect(r.returncode == 1 and "rise from 5 to 6" in r.stderr
                   and "g.yaml: a new file with 6 comment lines, over 3" in r.stderr,
                   f"five moved and one added: {r.stderr}")

    case()
    git(repo, "rm", "-qf", "f.nix")
    (repo / "g.yaml").write_text(MOVED)
    git(repo, "add", "g.yaml")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"comments of a deleted f.nix moved to a new g.yaml: {r.stderr}")

    case()
    git(repo, "mv", "h.nix", "sub.nix")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"a renamed file is held to its old text, findings and all: {r.stderr}")
    (repo / "sub.nix").write_text(BLOCK.replace("  x = 1;", "  # five\n  x = 1;"))
    r = lint(repo, "comments", "sub.nix")
    expect(r.returncode == 1 and "sub.nix: 5 comment lines, 4 at" in r.stderr and "(h.nix)" in r.stderr,
           f"a renamed file gaining a comment: {r.stderr}")

    case()
    (repo / "h.nix").write_text("{\n  # one\n  x = 1;\n  # two\n  y = 1;\n  # three\n  z = 1;\n"
                                "  # previously four\n  w = 1;\n}\n")
    r = lint(repo, "comments", "h.nix")
    expect(r.returncode == 1 and "h.nix:8: history: previously four" in r.stderr,
           f"a long-block swapped for a history comment: {r.stderr}")

    case()
    (repo / "h.nix").write_text(BLOCK.replace("  # two\n", "  # two\n  # two and a half\n"))
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  y = 2;\n}\n")
    r = lint(repo, "comments")
    expect(r.returncode == 1 and "h.nix:5: long-block" in r.stderr, f"a long block lengthened inside: {r.stderr}")

    case()
    (repo / "h.nix").write_text(BLOCK.replace("  x = 1;", "  x = 2;"))
    r = lint(repo, "comments", "h.nix")
    expect(r.returncode == 0, f"a file with an old finding, changed elsewhere: {r.stderr}")

    case()
    (repo / "f.nix").write_text(FIVE.replace("  # five\n  e = 1;", "  # five\n  five = 1;\n  y = 2;"))
    r = lint(repo, "comments")
    expect(r.returncode == 1 and "none at" in r.stderr and "label-comment" in r.stderr and "totals rule" in r.stdout,
           f"the gate, a rule the base has none of: {r.stdout} {r.stderr}")
    r = lint(repo, "comments", "f.nix")
    expect(r.returncode == 0, f"the hook skips the absolute check: {r.stderr}")

    for text, ok, what in ((TWO_W20.replace("  y.c = 3;\n", ""), True, "one statix finding fewer"),
                           (TWO_W20.replace("}", "  z.a = 1;\n  z.b = 2;\n  z.c = 3;\n}"), False, "one more")):
        case()
        (repo / "w.nix").write_text(text)
        r = lint(repo, "nix", "w.nix")
        expect((r.returncode == 0) == ok and (ok or "w.nix: statix 3 finding(s), 2 at" in r.stderr),
               f"statix, {what}: {r.returncode} {r.stderr}")

    case()
    git(repo, "mv", "w.nix", "w2.nix")
    r = lint(repo, "nix")
    expect(r.returncode == 0, f"statix, a renamed file keeps its findings: {r.stderr}")
    (repo / "w2.nix").write_text(TWO_W20.replace("}", "  z.a = 1;\n  z.b = 2;\n  z.c = 3;\n}"))
    r = lint(repo, "nix", "w2.nix")
    expect(r.returncode == 1 and "w2.nix: statix 3 finding(s), 2 at" in r.stderr,
           f"statix, renamed, one more: {r.stderr}")

    case()
    (repo / "u.nix").write_text("{ pkgs, ... }:\n{\n  x = 2;\n}\n")
    (repo / "d.nix").write_text("{ pkgs, ... }:\n{\n  x.a = 1;\n  x.b = 2;\n  x.c = 3;\n}\n")
    git(repo, "add", "d.nix")
    r = lint(repo, "nix")
    expect(r.returncode == 1 and "u.nix" not in r.stderr, f"deadnix, an old finding kept: {r.stderr}")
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
    (repo / "b.py").write_text("x = 2  # why\n")
    git(repo, "commit", "-qam", "branch work")
    git(repo, "checkout", "-q", "--detach", "origin/main")
    (repo / "main.nix").write_text(BLOCK)
    git(repo, "add", "main.nix")
    git(repo, "commit", "-qm", "main gains a long block")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "branch")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
    r = lint(repo, "comments", "main.nix", staged=True)
    expect(r.returncode == 0, f"a merge of main, committed through the hook: {r.stderr}")
    git(repo, "merge", "--abort")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    git(repo, "checkout", "-q", "--detach", "origin/main")

    case()
    (repo / "é.nix").write_text("{\n  # previously x\n  x = 1;\n}\n")
    git(repo, "add", "é.nix")
    r = lint(repo, "comments", "é.nix", staged=True)
    expect(r.returncode == 1 and "é.nix:2: history" in r.stderr, f"a non-ASCII name: {r.returncode} {r.stderr}")

    case()
    (repo / "a.nix").write_text("{\n  x = ''\n    unclosed\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 2 and "a.nix: unbalanced" in r.stderr, f"unreadable: {r.returncode} {r.stderr}")

with tempfile.TemporaryDirectory() as tmp:
    fresh = pathlib.Path(tmp)
    (fresh / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", fresh / "scripts")
    git(fresh, "init", "-q")
    (fresh / "a.nix").write_text("{\n  # one\n  x = 1;\n}\n")
    git(fresh, "add", "a.nix")
    r = lint(fresh, "comments", "a.nix", staged=True)
    expect(r.returncode == 0 and "comparing the staged files with HEAD" in r.stderr,
           f"the hook before a first commit: {r.returncode} {r.stderr}")

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: every rule refuses its bad sample, the allowed kinds pass, the ratchets hold")
