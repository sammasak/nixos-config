#!/usr/bin/env python3
"""The glue ratchet on each file changed since the merge base with UPSTREAM (LINT_RATCHET_UPSTREAM, default origin/main),
held to its own text there (the blob of the same path, or of the path it was renamed from).

  lint_ratchet.py glue [FILE...]    python statements, shell commands, Nix shell writers, extendModules names,
                                    inline-shell Exec* values, failed-assertion filters outside CHECKS, hasInfix
                                    names in flake-modules/ and os.replace calls in a Python file with a
                                    `# HELP ` or `# TYPE ` str constant (a hand-rolled Prometheus textfile writer)

The pre-commit hook (STAGED set) reads the index; with FILE arguments only those files are checked; without either it
also prints the repo's totals. Without a merge base the hook compares with HEAD and the gate exits 2. Exit 0 clean,
1 on a finding, 2 when a file, a tool or git cannot be read, on an unknown option or on a FILE git does not track.
The policy is in CLAUDE.md, Comment Ban."""

import argparse
import ast
import os
import re
import shlex
import pathlib
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
STAGED = "LINT_RATCHET_STAGED"
UPSTREAM = os.environ.get("LINT_RATCHET_UPSTREAM", "origin/main")


class Unreadable(Exception):
    pass


def read(path: str) -> str:
    try:
        return (ROOT / path).read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"{path}: {e}") from e


def run(argv: list[str], ok: tuple[int, ...] = (0,), quiet: bool = False, env: dict[str, str] | None = None) -> str:
    """argv's stdout (env None: this process's environment); a status outside ok, undecodable output, or with quiet any
    stderr, is Unreadable."""
    try:
        proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
    except UnicodeDecodeError as e:
        raise Unreadable(f"{' '.join(argv[:3])}: {e}") from e
    except FileNotFoundError as e:
        raise Unreadable(f"{argv[0]} not found on PATH: run this inside `devenv shell`, which provides it") from e
    if proc.returncode not in ok or quiet and proc.stderr.strip():
        raise Unreadable(f"{' '.join(argv[:3])} exited {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def git_lines(argv: list[str]) -> list[str]:
    return [f for f in run(["git", *argv]).split("\0") if f]


def staged() -> bool:
    return bool(os.environ.get(STAGED))


def head_text(path: str) -> str:
    """path's text as checked: in the hook (STAGED set) the index's, else the working tree's."""
    return run(["git", "show", f":{path}"]) if staged() else read(path)


def verified(ref: str) -> bool:
    return subprocess.run(["git", "rev-parse", "-q", "--verify", ref], cwd=ROOT, capture_output=True).returncode == 0


def base_ref() -> str:
    """The merge base with UPSTREAM; while the hook commits a merge, the one with the commit being merged in, so
    the merged branch's own changes are not this branch's. Without one: the pre-commit hook (STAGED set) compares
    with HEAD (the empty tree before a first commit) and says so; the gate cannot tell what changed, Unreadable."""
    tip = "MERGE_HEAD" if staged() and verified("MERGE_HEAD") else "HEAD"
    probe = subprocess.run(["git", "merge-base", UPSTREAM, tip], cwd=ROOT, capture_output=True, text=True)
    if probe.returncode == 0:
        return probe.stdout.strip()
    if staged():
        print(f"lint-ratchet: no merge base with {UPSTREAM}, comparing the staged files with HEAD", file=sys.stderr)
        return "HEAD" if verified("HEAD") else run(["git", "hash-object", "-t", "tree", "/dev/null"]).strip()
    raise Unreadable(f"no merge base with {UPSTREAM}: fetch it, the ratchet compares with it")


def diff_args() -> list[str]:
    return ["diff", "--cached"] if staged() else ["diff"]


def changes(base: str, covers: Callable[[str, str | None], bool], follow: bool = False
            ) -> tuple[dict[str, str | None], set[str]]:
    """Each covered path changed since base (the index in the hook, else the working tree) -> its path at base
    (None: new), and the deleted ones; with follow also a covered path renamed to an uncovered one. covers(path,
    ref) reads path at ref, None for the checked side."""
    fields = git_lines([*diff_args(), "-z", "--name-status", "-M", base, "--"])
    out: dict[str, str | None] = {}
    gone = set()
    i = 0
    while i < len(fields):
        status = fields[i]
        if status.startswith(("R", "C")):
            old, new, i = fields[i + 1], fields[i + 2], i + 3
        else:
            old = new = fields[i + 1]
            i += 2
        if status.startswith("D"):
            if covers(old, base):
                out[old] = old
                gone.add(old)
            continue
        held = not status.startswith(("A", "C")) and covers(old, base)
        if covers(new, None):
            out[new] = old if held else None
        elif follow and status.startswith("R") and held:
            out[new] = old
    return out, gone


def blob(ref: str, path: str) -> str:
    return run(["git", "show", f"{ref}:{path}"])


GLUE_COVERED = (".nix", ".py", ".sh")
NIX_STRING = re.compile(r'"(?:\\.|[^"\\])*"')
NIX_COUNTED = re.compile(r"\b(writeShellScript|writeShellApplication|extendModules)\b")
NIX_EXEC = re.compile(r"\bExec\w+ = ")
ASSERTION_FILTER = re.compile(r"!\s*\(?\w+\)?\.assertion\b")
HAS_INFIX = re.compile(r"\bhasInfix\b")
CHECKS = "modules/core/checks.nix"
INLINE_SHELL = re.compile(r"\b(?:ba)?sh -[a-z]*c[a-z]*\b")
SHEBANG = re.compile(r"#!\s*(?:\S*/)?(?:env\s+(?:-\S+\s+)*)?(sh|bash|python[0-9.]*)(?:\s|$)")
LANGS = {".nix": "nix", ".py": "python", ".sh": "shell"}
ALLOW = "scripts/glue-ratchet"
LEGACY = "scripts/glue-ratchet.allow"


def present(path: str) -> bool:
    return (subprocess.run(["git", "cat-file", "-e", f":{path}"], cwd=ROOT, capture_output=True).returncode == 0
            if staged() else (ROOT / path).is_file())


def allowed(ref: str | None = None) -> dict[tuple[str, str], int]:
    if ref and verified(f"{ref}:{LEGACY}") and not verified(f"{ref}:{ALLOW}"):
        return {(f[0], f[1]): int(f[2]) for f in (line.split("\t") for line in blob(ref, LEGACY).splitlines())}
    files = (sorted(str(f.relative_to(ROOT)) for f in (ROOT / ALLOW).rglob("*") if f.is_file())
             if ref is None and not staged() else
             git_lines(["ls-tree", "-r", "-z", "--name-only", ref, "--", ALLOW] if ref
                       else ["ls-files", "-z", "--", ALLOW]))
    return {k: n for name in files for k, n in allow_rows(name, blob(ref, name) if ref else head_text(name)).items()}


def allow_rows(name: str, text: str) -> dict[tuple[str, str], int]:
    if not name.endswith(".allow") or not text.strip():
        raise Unreadable(f"{name}: want {ALLOW}/<path>.allow with one row or more")
    path = name.removeprefix(f"{ALLOW}/").removesuffix(".allow")
    out: dict[tuple[str, str], int] = {}
    for n, line in enumerate(text.splitlines(), 1):
        fields = line.split("\t")
        if len(fields) != 4 or not all(f.strip() for f in fields) or not re.fullmatch(r"\+?[0-9]+", fields[1]) or not (
                re.fullmatch(r"(python|shell|textfile-writer)(-test)?|writeShell(Script|Application)|extendModules"
                             r"|exec-inline-shell|assertion-filter|hasInfix", fields[0])
        ) or not (
                re.fullmatch(r"#[0-9]+", fields[2]) or (ROOT / fields[2]).resolve().parent == (ROOT / "docs" / "adr")
                .resolve() and (ROOT / fields[2]).is_file()):
            raise Unreadable(f"{name}:{n}: want category, count, #issue or docs/adr/ file, retire condition")
        if (inc := fields[1][0] == "+") != ((key := (path, fields[0])) in out) or not inc and out and key < max(out):
            raise Unreadable(f"{name}:{n}: {fields[0]} " + ("increment with no base row above it" if inc else
                                                             "listed twice or out of LC_ALL=C sort order"))
        out[key] = out.get(key, 0) + int(fields[1])
    return out


def first_line(path: str, ref: str | None) -> str:
    """path's first line at ref, None for the checked side; empty when it is not a file there."""
    if ref is None and not staged():
        try:
            with (ROOT / path).open("rb") as f:
                return f.readline().decode("latin-1")
        except OSError:
            return ""
    proc = subprocess.run(["git", "cat-file", "blob", f"{ref or ''}:{path}"], cwd=ROOT, capture_output=True)
    return proc.stdout.split(b"\n", 1)[0].decode("latin-1") if proc.returncode == 0 else ""


def glue_lang(path: str, first: str) -> str | None:
    """nix, python or shell by path's extension, else by a sh, bash or python shebang on its first line."""
    m = SHEBANG.match(first)
    return LANGS.get(pathlib.PurePosixPath(path).suffix) or m and ("python" if "py" in m.group(1) else "shell")


def glue_covers(path: str, ref: str | None) -> bool:
    return path.endswith(GLUE_COVERED) or glue_lang(path, first_line(path, ref)) is not None


def is_test(path: str) -> bool:
    name = pathlib.PurePosixPath(path)
    return name.name.startswith(("test-", "test_")) or "tests" in name.parts


def shell_commands(text: str) -> int:
    count = 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            tokens = list(shlex.shlex(line, posix=True, punctuation_chars=True))
        except ValueError:
            tokens = re.findall(r";|&&|\|\|", line)
        count += 1 + sum(t in (";", "&&", "||") for t in tokens)
    return count


def nix_glue(name: str, text: str) -> Counter:
    with tempfile.TemporaryDirectory() as tmp:
        pathlib.Path(tmp, "f.nix").write_text(text)
        parsed = run(["nix-instantiate", "--parse", f"{tmp}/f.nix"], env=os.environ | {"HEAVY_LOCK_HELD": "1"})
    code = NIX_STRING.sub('""', parsed)
    found = Counter(m.group(1) for m in NIX_COUNTED.finditer(code))
    for cat, pattern, held in (("assertion-filter", ASSERTION_FILTER, name != CHECKS),
                               ("hasInfix", HAS_INFIX, name.startswith("flake-modules/"))):
        if held:
            found[cat] = len(pattern.findall(code))
    for m in NIX_EXEC.finditer(parsed):
        value, depth, i = [], 0, m.end()
        while i < len(parsed) and not (parsed[i] == ";" and depth == 0):
            if parsed[i] == '"':
                end = NIX_STRING.match(parsed, i)
                if not end:
                    raise Unreadable(f"{name}: an unterminated string in nix-instantiate --parse output")
                value.append(end.group())
                i = end.end()
                continue
            depth += parsed[i] in "([{"
            depth -= parsed[i] in ")]}"
            i += 1
        found["exec-inline-shell"] += any(INLINE_SHELL.search(v) for v in value)
    return found


def glue(path: str, text: str) -> Counter:
    """path's glue per category; a test's categories end in -test."""
    test = "-test" if is_test(path) else ""
    lang = glue_lang(path, text.partition("\n")[0])
    if lang == "nix":
        return nix_glue(path, text)
    if lang == "python":
        try:
            tree = ast.parse(text, path)
        except SyntaxError as e:
            raise Unreadable(f"{path}: {e}") from e
        return Counter({f"python{test}": sum(isinstance(n, ast.stmt) for n in ast.walk(tree)),
                        f"textfile-writer{test}": sum(
                            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "replace"
                            and isinstance(n.func.value, ast.Name) and n.func.value.id == "os" for n in ast.walk(tree))
                        if any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                               and ("# HELP " in n.value or "# TYPE " in n.value) for n in ast.walk(tree)) else 0})
    return Counter({f"shell{test}": shell_commands(text)}) if lang == "shell" else Counter()


def stale_allowances(allow: dict[tuple[str, str], int], base: str) -> list[str]:
    """A row whose path is gone, or one this diff adds or edits at or below the file's count at base: it grants
    nothing; or below the file's count now: the next commit reads it as its base's row, under the count it must hold
    (#1953). A row as base has it stands, above a fallen count too; a row main dropped that a merge brings back is
    one this diff adds."""
    problems = []
    listed = allowed(base)
    for (path, cat), ceiling in sorted(allow.items()):
        if not present(path):
            problems.append(f"{ALLOW}/{path}.allow: {path} is gone, drop its row file")
            continue
        if listed.get((path, cat)) != ceiling and (ceiling <= (
                then := glue(path, blob(base, path))[cat] if verified(f"{base}:{path}") else 0)
                or ceiling < (now := glue(path, head_text(path))[cat])):
            problems.append(f"{ALLOW}/{path}.allow: {cat} ceiling {ceiling} " + (
                f"at or below {then} at {base[:12]}, "
                f"{'edited' if (path, cat) in listed else 'not in its rows there'}, grants nothing: drop its row"
                if ceiling <= then else f"below {now} now: raise it to {now} or drop its row"))
    return problems


def glue_check(files: list[str]) -> int:
    base = base_ref()
    changed, gone = changes(base, glue_covers, follow=True)
    scope = [p for p in changed if p not in gone and (not files or p in files)]
    allow = allowed()
    problems = stale_allowances(allow, base)
    counts: dict[str, tuple[Counter, Counter]] = {}
    for path, old in changed.items():
        if path not in gone and not glue_covers(path, None):
            if path in scope:
                problems.append(f"{path}: renamed from {old}, a name the glue ratchet does not read")
            continue
        now = Counter() if path in gone else glue(path, head_text(path))
        if old and is_test(path) and not is_test(old):
            now = Counter({cat.removesuffix("-test"): n for cat, n in now.items()})
        counts[path] = now, glue(old, blob(base, old)) if old else Counter()
    shrunk: Counter = Counter()
    for now, was in counts.values():
        shrunk += Counter({cat: n - now[cat] for cat, n in was.items() if not cat.endswith("-test") and n > now[cat]})
    for path in (p for p in scope if p in counts):
        now, was = counts[path]
        for cat, n in sorted(now.items()):
            if n <= max(was[cat], allow.get((path, cat), 0)):
                continue
            held = cat.removesuffix("-test")
            if held == cat:
                problems.append(f"{path}: {cat} {n}, {was[cat]} at {base[:12]}")
            elif shrunk[held]:
                problems.append(f"{path}: {cat} {n}, {was[cat]} at {base[:12]} while held {held} glue shrank by "
                                f"{shrunk[held]} in this diff: a move into a test")
    if not files and not staged():
        totals: Counter = Counter()
        for path in git_lines(["ls-files", "-z"]):
            if (ROOT / path).is_file() and glue_covers(path, None):
                top = path.split("/", 1)[0] if "/" in path else "."
                totals += Counter({cat if path.endswith(".nix") else f"{top}-{cat}": n
                                   for cat, n in glue(path, read(path)).items()})
        for cat, n in [*sorted(totals.items()), ("allow-rows", len(allow)), ("allow-ceiling", sum(allow.values()))]:
            print(f"totals {cat}: {n}")
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        print(f"lint-ratchet glue: {len(problems)} problem(s); replace the glue, in this order: an upstream option, a "
              "typed option, a systemd or Linux primitive, or nothing (the deglue skill). Only as an exception that "
              f"needs an issue: a {ALLOW}/<path>.allow row with its category, count, #issue or ADR and retirement",
              file=sys.stderr)
        return 1
    print(f"lint-ratchet glue: {len(scope)} changed file(s) checked against {base[:12]}")
    return 0


def main(argv: list[str]) -> int:
    cli = argparse.ArgumentParser("lint_ratchet.py", description=__doc__, allow_abbrev=False,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("check", choices=["glue"])
    cli.add_argument("files", nargs="*", metavar="FILE")
    files = cli.parse_args(argv).files
    if untracked := sorted(set(files) - set(git_lines(["ls-files", "-z", "--", *files]))):
        cli.error(f"not a tracked file (a path from the repo root): {', '.join(untracked)}")
    return glue_check(files)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Unreadable as e:
        print(f"lint-ratchet: {e}", file=sys.stderr)
        sys.exit(2)
