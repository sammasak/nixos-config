#!/usr/bin/env python3
"""scripts/lint_ratchet.py: each comment rule refuses its bad sample and passes the five kinds CLAUDE.md's Comment
Policy allows (and allowed comments using the rules' trigger words), in .nix and .py; the scanners' edge cases; then
the ratchets in a scratch repo with a fake origin/main, statix and deadnix real (from PATH), each case from the same
commit: a count over its entry or under it, a risen entry, a new file over the cap, comments moved from a .nix file
into a new YAML file (passing only while the touched files' total holds), a finding swapped in on an added line, a
rename, a main that moved on, new statix and deadnix findings, a syntax error, FILE arguments, a stale entry, the
generator only lowering, no origin/main and an unreadable file exiting 2."""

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
    "pin, dated": "# pinned to unstable-2026-07-17: newer breaks the parser",
    "revisit trigger": "# revisit after 2027-01-01 if the upstream fix has landed",
    "consequence, colour": "# #282828 is the bar's background: a lighter one hides the clock",
    "consequence, verb first": "# return early: the unit is not up yet",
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
expect(lines_of("a.nix", "let x'' = 1; in {\n  # one\n  y = x'';\n}\n") == [2], "x'' read as a string")
expect(not any(ratchet.is_code(text, False) for text in ("return early", "del cache", "raise")), "prose read as code")
expect(not ratchet.nix_comments("{\n  x = 1; # why\n}\n")[0][0].full, "a trailing comment read as a full line")
yaml = "a: 1  # one\nb: |2-\n  # in a block scalar\nc: 'x # quoted'\nd: it's # two\ne: x=\"b # three\n" \
       "f: \"multi\n  # in a quoted scalar\n  line\"\n# four\n"
expect(lines_of("a.yaml", yaml) == [1, 5, 6, 10], f"YAML comments: {lines_of('a.yaml', yaml)}")
expect(lines_of("a.yaml", "x: a ->\n  # one\n# note: |\n  # two\n") == [2, 3, 4], "YAML: a block scalar misread")
toml = 'a = 1 # one\nb = """\n# in a string\n"""\nc = "it\'s" # two\n# three\n'
expect(lines_of("a.toml", toml) == [1, 5, 6], f"TOML comments: {lines_of('a.toml', toml)}")


def git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args], check=True,
                   capture_output=True)


def lint(repo: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "scripts/lint_ratchet.py", *args], cwd=repo, capture_output=True,
                          text=True)


def entries_of(repo: pathlib.Path) -> dict[str, dict[str, int]]:
    return json.loads((repo / ratchet.BASELINE).read_text())


FIVE = "{\n  # one\n  a = 1;\n  # two\n  b = 1;\n  # three\n  c = 1;\n  # four\n  d = 1;\n  # five\n  e = 1;\n}\n"
MOVED = "# one\na: 1\n# two\nb: 1\n# three\nc: 1\n# four\nd: 1\n# five\ne: 1\n"
BLOCK = "{\n  # one\n  # two\n  # three\n  # four\n  x = 1;\n}\n"

with tempfile.TemporaryDirectory() as tmp:
    repo = pathlib.Path(tmp)
    (repo / "scripts").mkdir()
    shutil.copy(HERE / "lint_ratchet.py", repo / "scripts")
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n}\n")
    (repo / "b.py").write_text("x = 1  # why\n")
    (repo / "f.nix").write_text(FIVE)
    (repo / "h.nix").write_text(BLOCK)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    expect(lint(repo, "baseline").returncode == 0, "baseline: day one not written")
    expect(entries_of(repo)["a.nix"] == {"comments": 2, "shapes": 0, "statix": 1, "deadnix": 0},
           f"day one a.nix: {entries_of(repo)}")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "day one")
    r = lint(repo, "comments")
    expect(r.returncode == 2 and "no origin/main" in r.stderr, f"no origin/main: {r.returncode} {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def case() -> None:
        git(repo, "reset", "-q", "--hard", "origin/main")
        git(repo, "clean", "-qfd")

    for mode in ("comments", "nix"):
        r = lint(repo, mode)
        expect(r.returncode == 0, f"{mode} on day one: {r.stderr}")

    case()
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n  # two\n  y = 2;\n  # three\n  z = 3;\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 1 and "a.nix: comments 3 over its limit 2" in r.stderr, f"one more comment: {r.stderr}")
    expect("rise from 2 to 3: a.nix" in r.stderr, f"one more comment, the total: {r.stderr}")
    lint(repo, "baseline")
    expect(entries_of(repo)["a.nix"]["comments"] == 2, "baseline raised an entry")

    case()
    (repo / "a.nix").write_text("{ ... }:\n{\n  # one\n  x = 1;\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 1 and "under its entry 2" in r.stderr, f"one comment fewer: {r.stderr}")
    r = lint(repo, "comments", "b.py", "README.md")
    expect(r.returncode == 0, f"FILE arguments check those files alone, uncovered ones skipped: {r.stderr}")
    lint(repo, "baseline")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 0, f"after lowering: {r.stderr}")

    case()
    risen = entries_of(repo)
    risen["b.py"]["comments"] = 5
    (repo / ratchet.BASELINE).write_text(json.dumps(risen))
    r = lint(repo, "comments", "b.py")
    expect(r.returncode == 1 and "b.py comments 5 rises over 1 (the merge base)" in r.stderr, f"risen: {r.stderr}")

    case()
    (repo / "c.py").write_text("x = 1\n# 1\nx = 1\n# 2\ny = 1\n# 3\nz = 1\n# 4\nw = 1\n")
    git(repo, "add", "c.py")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 1 and "c.py: comments 4 over its limit 3" in r.stderr, f"new file cap: {r.stderr}")
    lint(repo, "baseline")
    r = lint(repo, "comments", "c.py")
    expect(r.returncode == 1 and "c.py comments 4 rises over 3 (the new-file limit)" in r.stderr,
           f"new entry over the cap: {r.stderr}")

    for extra, ok in (("", True), ("# six\nf: 1\n", False)):
        case()
        (repo / "f.nix").write_text("{\n  a = 1;\n  b = 1;\n  c = 1;\n  d = 1;\n  e = 1;\n}\n")
        (repo / "g.yaml").write_text(MOVED + extra)
        git(repo, "add", "g.yaml")
        lint(repo, "baseline")
        r = lint(repo, "comments")
        if ok:
            expect(r.returncode == 0, f"five comments moved from f.nix to a new g.yaml: {r.stderr}")
        else:
            expect(r.returncode == 1 and "rise from 5 to 6: f.nix g.yaml" in r.stderr
                   and "g.yaml comments 6 rises over 3 (the new-file limit)" in r.stderr,
                   f"five moved and one added: {r.stderr}")

    case()
    (repo / "h.nix").write_text("{\n  # one\n  x = 1;\n  # two\n  y = 1;\n  # three\n  z = 1;\n"
                                "  # previously four\n  w = 1;\n}\n")
    r = lint(repo, "comments", "h.nix")
    expect(r.returncode == 1 and "h.nix:8: history: previously four (a line this change adds)" in r.stderr,
           f"a long-block swapped for a history comment: {r.stderr}")

    case()
    git(repo, "mv", "h.nix", "sub.nix")
    r = lint(repo, "comments", "sub.nix")
    expect(r.returncode == 0, f"a renamed file is held to its old path's entry: {r.stderr}")
    lint(repo, "baseline")
    expect(entries_of(repo).get("sub.nix", {}).get("shapes") == 1, f"rename: {entries_of(repo)}")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"a renamed file keeps its entry: {r.stderr}")

    case()
    git(repo, "checkout", "-qb", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "branch")
    git(repo, "checkout", "-q", "origin/main")
    (repo / "f.nix").write_text("{\n  a = 1;\n}\n")
    lint(repo, "baseline")
    git(repo, "commit", "-qam", "main lowers f.nix")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "side")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"a branch older than main's lowering: {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")

    case()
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
    (repo / "d.nix").write_text("{ x = ;\n")
    r = lint(repo, "nix", "d.nix")
    expect(r.returncode == 2 and "d.nix:1: statix:" in r.stderr and "Traceback" not in r.stderr,
           f"a syntax error: {r.returncode} {r.stderr}")
    for tool, call in (("deadnix", lambda: ratchet.deadnix([str(repo / "d.nix")])),
                       ("statix, a missing file", lambda: ratchet.statix(str(repo / "missing.nix")))):
        try:
            call()
            failures.append(f"{tool}: no Unreadable")
        except ratchet.Unreadable:
            pass

    case()
    (repo / "é.nix").write_text("{\n  # previously x\n  x = 1;\n}\n")
    git(repo, "add", "é.nix")
    r = lint(repo, "comments", "é.nix")
    expect(r.returncode == 1 and "é.nix:2: history" in r.stderr, f"a non-ASCII name: {r.returncode} {r.stderr}")

    case()
    git(repo, "rm", "-qf", "f.nix")
    (repo / "g.yaml").write_text(MOVED)
    git(repo, "add", "g.yaml")
    lint(repo, "baseline")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"comments of a deleted f.nix moved to a new g.yaml: {r.stderr}")

    case()
    (repo / "f.nix").write_text("{\n  a = 1;\n}\n")
    git(repo, "commit", "-qam", "lower f.nix without its entry")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    r = lint(repo, "comments")
    expect(r.returncode == 0, f"an untouched file under its entry: {r.stderr}")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")

    case()
    (repo / ratchet.BASELINE).write_text("{ not json")
    r = lint(repo, "comments")
    expect(r.returncode == 2 and "Traceback" not in r.stderr, f"a broken baseline: {r.returncode} {r.stderr}")

    case()
    git(repo, "rm", "-qf", "b.py")
    r = lint(repo, "comments")
    expect(r.returncode == 1 and "b.py: baseline entry names no tracked file" in r.stderr, f"stale: {r.stderr}")
    lint(repo, "baseline")
    expect("b.py" not in entries_of(repo), "baseline kept a deleted file's entry")

    case()
    (repo / "a.nix").write_text("{\n  x = ''\n    unclosed\n}\n")
    r = lint(repo, "comments", "a.nix")
    expect(r.returncode == 2 and "a.nix: unbalanced" in r.stderr, f"unreadable: {r.returncode} {r.stderr}")

for line in failures:
    print(f"FAIL {line}", file=sys.stderr)
if failures:
    sys.exit(1)
print("lint-ratchet test: every rule refuses its bad sample, the allowed kinds pass, the ratchets hold")
