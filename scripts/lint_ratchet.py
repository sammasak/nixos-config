#!/usr/bin/env python3
"""Ratchets on each file changed since the merge base with UPSTREAM (LINT_RATCHET_UPSTREAM, default origin/main),
held to its own text there (the blob of the same path, or of the path it was renamed from).

  lint_ratchet.py nix [FILE...]     statix and deadnix findings per .nix file
  lint_ratchet.py glue [FILE...]    python statements, shell commands, Nix shell writers and inline-shell Exec* values

The pre-commit hook (STAGED set) reads the index; with FILE arguments only those files are checked; without either it
also prints the repo's totals. Without a merge base the hook compares with HEAD and the gate exits 2. Exit 0 clean,
1 on a finding, 2 when a file, a tool or git cannot be read. The policy is in CLAUDE.md, Comment Ban."""

import ast
import json
import os
import re
import shlex
import pathlib
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from typing import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
COVERED = (".nix",)
STAGED = "LINT_RATCHET_STAGED"
UPSTREAM = os.environ.get("LINT_RATCHET_UPSTREAM", "origin/main")


class Unreadable(Exception):
    pass


@dataclass
class Finding:
    line: int
    rule: str
    text: str


def read(path: str) -> str:
    try:
        return (ROOT / path).read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"{path}: {e}") from e


def run(argv: list[str], ok: tuple[int, ...] = (0,), quiet: bool = False) -> str:
    """argv's stdout; a status outside ok, undecodable output, or with quiet any stderr, is Unreadable."""
    try:
        proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
    except UnicodeDecodeError as e:
        raise Unreadable(f"{' '.join(argv[:3])}: {e}") from e
    except FileNotFoundError as e:
        raise Unreadable(f"{argv[0]} not found on PATH: run this inside `devenv shell`, which provides it") from e
    if proc.returncode not in ok or quiet and proc.stderr.strip():
        raise Unreadable(f"{' '.join(argv[:3])} exited {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def statix(path: str, name: str) -> list[Finding]:
    found = []
    text, i = run(["statix", "check", "-u", "-o", "json", path], ok=(0, 1), quiet=True), 0
    while text[i:].strip():
        i += len(text[i:]) - len(text[i:].lstrip())
        obj, i = json.JSONDecoder().raw_decode(text, i)
        for report in obj["report"]:
            where = report["diagnostics"][0]
            line = where["at"]["from"]["line"]
            if report["code"] == 0:
                raise Unreadable(f"{name}:{line}: statix: {where['message']}")
            found.append(Finding(line, f"statix-W{report['code']:02}", report["note"]))
    return found


def deadnix(paths: dict[str, str]) -> dict[str, list[Finding]]:
    """deadnix findings per name, for {file on disk: name}."""
    found: dict[str, list[Finding]] = {name: [] for name in paths.values()}
    for line in run(["deadnix", "-o", "json", *paths]).splitlines() if paths else []:
        obj = json.loads(line)
        name = paths[obj["file"]]
        for result in obj["results"]:
            if "line" not in result:
                raise Unreadable(f"{name}: deadnix: {result['message']}")
            found[name].append(Finding(result["line"], "deadnix", result["message"]))
    return found


def nix_findings(texts: dict[str, str]) -> dict[str, list[Finding]]:
    """statix and deadnix findings of {name: Nix text}, each linted as a temporary file of its own."""
    with tempfile.TemporaryDirectory() as tmp:
        files = {}
        for n, (name, text) in enumerate(texts.items()):
            files[f"{tmp}/{n}.nix"] = name
            pathlib.Path(tmp, f"{n}.nix").write_text(text)
        linted = {name: statix(file, name) for file, name in files.items()}
        dead = deadnix(files)
        return {name: linted[name] + dead[name] for name in linted}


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


def nix_covers(path: str, ref: str | None) -> bool:
    return path.endswith(COVERED)


def changes(base: str, covers: Callable[[str, str | None], bool] = nix_covers, follow: bool = False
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


def tree_texts() -> dict[str, str]:
    """Every tracked covered file's text in the working tree."""
    return {path: read(path) for path in git_lines(["ls-files", "-z"])
            if path.endswith(COVERED) and (ROOT / path).exists()}


def check(files: list[str]) -> int:
    base = base_ref()
    changed, gone = changes(base)
    scope = [p for p in changed if p not in gone and (not files or p in files)]
    unchanged = [f for f in files if f.endswith(COVERED) and f not in changed]
    if unchanged:
        print(f"lint-ratchet: unchanged since {base[:12]}, not checked: {' '.join(unchanged)}")
    problems: list[str] = []
    head = nix_findings({p: head_text(p) for p in scope})
    then = nix_findings({p: blob(base, old) for p in scope if (old := changed[p])})
    for path in scope:
        for tool in ("statix", "deadnix"):
            now = [f for f in head[path] if (f.rule == "deadnix") == (tool == "deadnix")]
            was = len([f for f in then.get(path, []) if (f.rule == "deadnix") == (tool == "deadnix")])
            if len(now) > was:
                problems.append(f"{path}: {tool} {len(now)} finding(s), {was} at {base[:12]}")
                problems += [f"{path}:{f.line}: {f.rule}: {f.text}" for f in now]
    if not files and not staged():
        found = Counter(f.rule == "deadnix" for fs in nix_findings(tree_texts()).values() for f in fs)
        print(f"totals statix: {found[False]}\ntotals deadnix: {found[True]}")
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        print(f"lint-ratchet nix: {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print(f"lint-ratchet nix: {len(scope)} changed file(s) checked against {base[:12]}")
    return 0


GLUE_COVERED = (".nix", ".py", ".sh")
NIX_STRING = re.compile(r'"(?:\\.|[^"\\])*"')
NIX_WRITER = re.compile(r"\b(writeShellScript|writeShellApplication)\b")
NIX_EXEC = re.compile(r"\bExec\w+ = ")
INLINE_SHELL = re.compile(r"\b(?:ba)?sh -[a-z]*c[a-z]*\b")
SHEBANG = re.compile(r"#!\s*(?:\S*/)?(?:env\s+(?:-\S+\s+)*)?(sh|bash|python[0-9.]*)(?:\s|$)")
LANGS = {".nix": "nix", ".py": "python", ".sh": "shell"}
ALLOW = "scripts/glue-ratchet.allow"


def allowed() -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    if staged():
        if subprocess.run(["git", "cat-file", "-e", f":{ALLOW}"], cwd=ROOT, capture_output=True).returncode:
            return out
    elif not (ROOT / ALLOW).exists():
        return out
    adr = (ROOT / "docs" / "adr").resolve()
    for n, line in enumerate(head_text(ALLOW).splitlines(), 1):
        fields = line.split("\t")
        if len(fields) != 5 or not all(f.strip() for f in fields) or not re.fullmatch(r"[0-9]+", fields[2]) or not (
                re.fullmatch(r"#[0-9]+", fields[3])
                or (ROOT / fields[3]).resolve().parent == adr and (ROOT / fields[3]).is_file()):
            raise Unreadable(f"{ALLOW}:{n}: want path, category, count, #issue or docs/adr/ file, retire condition")
        if (fields[0], fields[1]) in out:
            raise Unreadable(f"{ALLOW}:{n}: {fields[0]} {fields[1]} listed twice")
        out[(fields[0], fields[1])] = int(fields[2])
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
        parsed = run(["nix-instantiate", "--parse", f"{tmp}/f.nix"])
    found = Counter(m.group(1) for m in NIX_WRITER.finditer(NIX_STRING.sub('""', parsed)))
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
        return Counter({f"python{test}": sum(isinstance(n, ast.stmt) for n in ast.walk(tree))})
    return Counter({f"shell{test}": shell_commands(text)}) if lang == "shell" else Counter()


def stale_allowances(allow: dict[tuple[str, str], int], base: str) -> list[str]:
    """An allow line whose path is gone, whose ceiling is above the file's count or, unless base is HEAD and the count
    unchanged (a gate on main), at or below its count at base."""
    problems = []
    for (path, cat), ceiling in sorted(allow.items()):
        present = (subprocess.run(["git", "cat-file", "-e", f":{path}"], cwd=ROOT, capture_output=True).returncode == 0
                   if staged() else (ROOT / path).is_file())
        if not present:
            problems.append(f"{ALLOW}: {path} is gone, drop its line")
            continue
        now = glue(path, head_text(path))[cat]
        then = glue(path, blob(base, path))[cat] if verified(f"{base}:{path}") else 0
        if ceiling > now:
            problems.append(f"{ALLOW}: {path} {cat} ceiling {ceiling} above its count {now}, lower it")
        if ceiling <= then and not (then == now and not staged() and run(["git", "rev-parse", "HEAD"]).strip() == base):
            problems.append(f"{ALLOW}: {path} {cat} ceiling {ceiling} at or below {then} at {base[:12]}, drop its line")
    return problems


def glue_check(files: list[str]) -> int:
    base = base_ref()
    changed, gone = changes(base, glue_covers, follow=True)
    scope = [p for p in changed if p not in gone and (not files or p in files)]
    problems: list[str] = []
    allow = allowed()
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
    problems += stale_allowances(allow, base)
    if not files and not staged():
        totals: Counter = Counter()
        for path in git_lines(["ls-files", "-z"]):
            if (ROOT / path).is_file() and glue_covers(path, None):
                top = path.split("/", 1)[0] if "/" in path else "."
                totals += Counter({cat if path.endswith(".nix") else f"{top}-{cat}": n
                                   for cat, n in glue(path, read(path)).items()})
        for cat, n in sorted(totals.items()):
            print(f"totals {cat}: {n}")
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        print(f"lint-ratchet glue: {len(problems)} problem(s); reduce the file, or add a {ALLOW} line with its "
              "count, issue or ADR and retirement", file=sys.stderr)
        return 1
    print(f"lint-ratchet glue: {len(scope)} changed file(s) checked against {base[:12]}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["nix"]:
        return check(argv[1:])
    if argv[:1] == ["glue"]:
        return glue_check(argv[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Unreadable as e:
        print(f"lint-ratchet: {e}", file=sys.stderr)
        sys.exit(2)
