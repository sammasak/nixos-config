#!/usr/bin/env python3
"""Ratchets on tracked .nix, .py, YAML and TOML files against scripts/lint-baseline.json, one entry per file.

  lint_ratchet.py comments [FILE...]  comment lines and the comment rules below (`comments`, `shapes`)
  lint_ratchet.py nix [FILE...]       statix and deadnix findings (`statix`, `deadnix`), .nix only
  lint_ratchet.py baseline            rewrite the baseline: entries only go down, a deleted file's goes, a new
                                      (or renamed) file's is its counts; with no baseline, today's counts

A count may not exceed the file's entry; in a file the change touches, one under it fails until `baseline` lowers
the entry (an untouched file under its entry, two merged lowerings of one file, waits for its next change). A file
without an entry may hold NEW_FILE_COMMENTS comment lines and no finding. The baseline may not rise against the one
at the merge base with origin/main. The comment lines of the files touched since that merge base may not total more
than there (moved comments count: a new file over NEW_FILE_COMMENTS passes only while the total holds), and a
comment rule finding on a line the change adds fails even within the entry. With FILE arguments (the pre-commit
hook's staged files) only those files are checked per file; without, every tracked file, and an entry naming none
fails.
Each finding prints `file:line: rule: text`. Exit 0 clean, 1 on a finding, 2 when a file, a tool or origin/main
cannot be read: unknown is never a pass. Standard library only, no Nix evaluation."""

import ast
import io
import json
import pathlib
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = "scripts/lint-baseline.json"
NEW_FILE_COMMENTS = 3
COVERED = ("*.nix", "*.py", "*.yaml", "*.yml", "*.toml")
KEYS = {"comments": ("comments", "shapes"), "nix": ("statix", "deadnix")}
PRAGMA = re.compile(r"^(noqa|type:|pragma|fmt:|pylint:|ruff:|mypy:)")
HISTORY = re.compile(r"\b(previously|formerly|originally|no longer|was)\b|(?<!\bis )(?<!\bare )(?<!\bbe )"
                     r"(?<!\bbeen )\bused to\b", re.I)
ISSUE = re.compile(r"(?<![\w/])#\d{1,5}\b|\b(PR|pull request|issue)\s*#?\d+", re.I)
DATE = re.compile(r"(?<![\w/.-])\d{4}-\d{2}-\d{2}(?![\w/-])")
NIX_BINDING = re.compile(r"^(inherit( \([\w.]+\))?[\w\s'-]*;|[A-Za-z_][\w.'\"-]*\s*=\s*.*[;{\[(]|[}\]]\s*;?)$")
BINDING = re.compile(r"^\s*(inherit\b|[\w.'\"-]+\s*[=:])")
BLOCK_SCALAR = re.compile(r"(^\s*-|:)\s+[|>]([+-]?\d?|\d[+-])\s*$")
YAML_KEY = re.compile(r"^-\s+[a-z_][\w.-]*:(\s.*)?$"
                      r"|^[a-z_][\w.-]*:(\s+(true|false|null|~|-?\d[\w.:]*|\"[^\"]*\"|'[^']*'|\[.*\]|\{.*\}))?$")
PY_CODE = (ast.Assign, ast.AugAssign, ast.Call, ast.Import, ast.ImportFrom, ast.Return, ast.FunctionDef,
           ast.ClassDef, ast.If, ast.For, ast.While, ast.With, ast.Raise, ast.Assert, ast.Delete)
Counts = dict[str, int]


class Unreadable(Exception):
    pass


@dataclass
class Comment:
    line: int
    text: str
    full: bool


@dataclass
class Finding:
    line: int
    rule: str
    text: str


def nix_comments(src: str) -> tuple[list[Comment], int]:
    """Comments in code state, as scripts/nix-comment-metrics.awk scans: `''` and "..." bodies and their
    antiquotations tracked, so a `#` in an embedded script is not Nix. Also the count of code-state lines."""
    stack: list[str] = []
    out: list[Comment] = []
    code_lines = 0
    in_block = False
    for no, line in enumerate(src.splitlines(), 1):
        if in_block:
            out.append(Comment(no, line.strip(), True))
        elif not stack or stack[-1] not in ("indented", "quoted"):
            code_lines += 1
        i = 0
        while i < len(line):
            if in_block:
                end = line.find("*/", i)
                if end < 0:
                    break
                in_block, i = False, end + 2
                continue
            state = stack[-1] if stack else "code"
            char, pair = line[i], line[i : i + 2]
            if state in ("indented", "quoted"):
                if state == "indented" and pair == "''":
                    if line[i : i + 3] in ("'''", "''\\", "''$"):
                        i += 3
                        continue
                    stack.pop()
                    i += 2
                elif pair == "$$" or char == "\\":
                    i += 2
                elif pair == "${":
                    stack.append("antiquote")
                    i += 2
                else:
                    if state == "quoted" and char == '"':
                        stack.pop()
                    i += 1
            elif pair == "''" and i > 0 and (line[i - 1].isalnum() or line[i - 1] in "_'-"):
                i += 2
            elif pair == "''":
                stack.append("indented")
                i += 2
            elif char == '"':
                stack.append("quoted")
                i += 1
            elif char == "{" and state in ("antiquote", "brace"):
                stack.append("brace")
                i += 1
            elif char == "}" and state in ("antiquote", "brace"):
                stack.pop()
                i += 1
            elif char == "#":
                out.append(Comment(no, line[i + 1 :].strip(), not line[:i].strip()))
                break
            elif pair == "/*":
                out.append(Comment(no, line[i + 2 :].strip(), not line[:i].strip()))
                in_block, i = True, i + 2
            else:
                i += 1
    if stack or in_block:
        raise Unreadable("unbalanced string or comment state at end of file")
    return out, code_lines


def py_comments(src: str) -> list[Comment]:
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type != tokenize.COMMENT or (tok.start[0] == 1 and tok.string.startswith("#!")):
                continue
            text = tok.string[1:].strip()
            if not PRAGMA.match(text):
                out.append(Comment(tok.start[0], text, not tok.line[: tok.start[1]].strip()))
    except (tokenize.TokenError, SyntaxError) as e:
        raise Unreadable(str(e)) from e
    return out


def data_comments(src: str, toml: bool) -> list[Comment]:
    """YAML and TOML: a `#` opening a line or after a blank, outside a quoted value, a YAML block scalar and a TOML
    triple-quoted string. A quote opens a value only where one starts (after `:`, `-`, `[`, `{`, `,`, TOML's `=`,
    or at the line's start), so the apostrophe in it's, or a quote inside a plain YAML scalar, opens nothing."""
    out = []
    openers = "=[{," if toml else ":-[{,"
    block: int | None = None
    quote = ""
    for no, line in enumerate(src.splitlines(), 1):
        indent = len(line) - len(line.lstrip())
        if block is not None and (not line.strip() or indent > block):
            continue
        block = None
        i, code = 0, line
        while i < len(line):
            triple = line[i : i + 3]
            if toml and triple in ('"""', "'''") and quote in ("", triple):
                quote = "" if quote else triple
                i += 3
                continue
            char = line[i]
            if quote:
                if char == "\\" and quote == '"' or quote == "'" and line[i : i + 2] == "''":
                    i += 1
                elif char == quote:
                    quote = ""
            elif char in "\"'" and (not line[:i].strip() or line[:i].rstrip()[-1] in openers):
                quote = char
            elif char == "#" and (i == 0 or line[i - 1] in " \t"):
                out.append(Comment(no, line[i + 1 :].strip(), not line[:i].strip()))
                code = line[:i]
                break
            i += 1
        if toml and len(quote) == 1:
            quote = ""
        if not quote and BLOCK_SCALAR.search(code.rstrip()):
            block = indent
    if quote:
        raise Unreadable("unclosed quote at end of file")
    return out


def words(text: str) -> list[str]:
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [word.lower().removesuffix("s") for word in re.findall(r"[A-Za-z0-9]+", split)]


FILLER = set(words("a an and the of for to this it is config configuration module modules file settings setting "
                   "options option nix py script enable enabled"))


def is_code(text: str, yaml: bool) -> bool:
    """A Nix binding, a YAML `key: scalar` (in YAML), or Python that parses to a statement and carries code
    punctuation (or is an import), so "return early" stays prose."""
    if NIX_BINDING.match(text) or yaml and YAML_KEY.match(text):
        return True
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    nodes = list(ast.walk(tree))
    if any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in nodes):
        return True
    return any(isinstance(node, PY_CODE) for node in nodes) and bool(set(text) & set("=()[]{}.:"))


def entries(lines: list[str], start: int) -> int:
    """Bindings at the indentation of lines[start] (0-based) in its run of code lines."""
    indent = len(lines[start]) - len(lines[start].lstrip())
    count = 0
    for line in lines[start:]:
        depth = len(line) - len(line.lstrip())
        if not line.strip() or line.strip().startswith("#") or depth < indent:
            break
        count += depth == indent and bool(BINDING.match(line))
    return count


def shapes(path: str, lines: list[str], comments: list[Comment]) -> list[Finding]:
    found = []
    full = {c.line for c in comments if c.full}
    file = pathlib.PurePosixPath(path)
    name = file.parent.name if file.stem in ("default", "__init__") else file.stem
    own = set(words(name)) | set(words(str(file.parent))) | FILLER
    shebang = 1 if lines and lines[0].startswith("#!") else 0
    first_code = next((no for no, text in enumerate(lines, 1) if text.strip() and no not in full and no > shebang),
                      len(lines) + 1)
    for c in comments:
        said = set(words(c.text))
        if c.full and is_code(c.text, file.suffix in (".yaml", ".yml")):
            found.append(Finding(c.line, "commented-out-code", c.text))
        if c.full and c.line < first_code and c.line == min(full) and said and not said - own:
            found.append(Finding(c.line, "path-header", c.text))
        dated = DATE.search(c.text) and "revisit" not in c.text.lower()
        if HISTORY.search(c.text) or dated or ISSUE.search(c.text) and "FIXME" not in c.text:
            found.append(Finding(c.line, "history", c.text))
        if c.full and {c.line - 1, c.line - 2, c.line - 3} <= full and c.line - 4 not in full:
            found.append(Finding(c.line, "long-block", "a fourth comment line in a row"))
        lone = c.full and c.line - 1 not in full and c.line + 1 not in full and c.line < len(lines)
        named = said - FILLER
        if lone and named and named <= set(words(lines[c.line])) and entries(lines, c.line) < 4:
            found.append(Finding(c.line, "label-comment", c.text))
    return sorted(found, key=lambda f: (f.line, f.rule))


def scan(path: str, src: str) -> tuple[list[Comment], int]:
    """A file's comments and, for .nix, its code-state lines."""
    try:
        if path.endswith(".nix"):
            return nix_comments(src)
        if path.endswith(".py"):
            return py_comments(src), 0
        return data_comments(src, path.endswith(".toml")), 0
    except Unreadable as e:
        raise Unreadable(f"{path}: {e}") from e


def read(path: str) -> str:
    try:
        return (ROOT / path).read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"{path}: {e}") from e


def comment_lines(path: str, src: str) -> int:
    return len({c.line for c in scan(path, src)[0]})


def run(argv: list[str], ok: tuple[int, ...] = (0,), quiet: bool = False) -> str:
    """argv's stdout; a status outside ok, undecodable output, or with quiet any stderr, is Unreadable."""
    try:
        proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
    except UnicodeDecodeError as e:
        raise Unreadable(f"{' '.join(argv[:3])}: {e}") from e
    if proc.returncode not in ok or quiet and proc.stderr.strip():
        raise Unreadable(f"{' '.join(argv[:3])} exited {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def statix(path: str) -> list[Finding]:
    found = []
    text, i = run(["statix", "check", "-u", "-o", "json", path], ok=(0, 1), quiet=True), 0
    while text[i:].strip():
        i += len(text[i:]) - len(text[i:].lstrip())
        obj, i = json.JSONDecoder().raw_decode(text, i)
        for report in obj["report"]:
            where = report["diagnostics"][0]
            line = where["at"]["from"]["line"]
            if report["code"] == 0:
                raise Unreadable(f"{path}:{line}: statix: {where['message']}")
            found.append(Finding(line, f"statix-W{report['code']:02}", report["note"]))
    return found


def deadnix(paths: list[str]) -> dict[str, list[Finding]]:
    found: dict[str, list[Finding]] = {path: [] for path in paths}
    for line in run(["deadnix", "-o", "json", *paths]).splitlines() if paths else []:
        obj = json.loads(line)
        for result in obj["results"]:
            if "line" not in result:
                raise Unreadable(f"{obj['file']}: deadnix: {result['message']}")
            found[obj["file"]].append(Finding(result["line"], "deadnix", result["message"]))
    return found


def measure(mode: str, paths: list[str]) -> dict[str, tuple[Counts, dict[str, list[Finding]]]]:
    """Per file, its counts and its findings by key."""
    out = {}
    if mode == "comments":
        for path in paths:
            src = read(path)
            comments = scan(path, src)[0]
            found = shapes(path, src.splitlines(), comments)
            out[path] = ({"comments": len({c.line for c in comments}), "shapes": len(found)}, {"shapes": found})
        return out
    nix = [path for path in paths if path.endswith(".nix")]
    linted = {path: statix(path) for path in nix}
    dead = deadnix(nix)
    for path in nix:
        found = {"statix": linted[path], "deadnix": dead[path]}
        out[path] = ({key: len(value) for key, value in found.items()}, found)
    return out


def tracked() -> list[str]:
    return run(["git", "ls-files", "-z", *COVERED]).split("\0")[:-1]


def load(text: str | None) -> dict[str, Counts]:
    try:
        return json.loads(text) if text else {}
    except ValueError as e:
        raise Unreadable(f"{BASELINE}: {e}") from e


def merge_base() -> str:
    if subprocess.run(["git", "rev-parse", "-q", "--verify", "origin/main"], cwd=ROOT, capture_output=True).returncode:
        raise Unreadable("no origin/main: fetch it, the ratchet compares with it")
    return run(["git", "merge-base", "origin/main", "HEAD"]).strip()


def at(ref: str, path: str) -> str | None:
    """path's text at ref; None where it does not exist there."""
    try:
        return run(["git", "show", f"{ref}:{path}"])
    except Unreadable:
        if run(["git", "ls-tree", "-z", "--name-only", ref, "--", path]):
            raise
        return None


def renames(base: str) -> dict[str, str]:
    """New path -> old path, for the files renamed since base."""
    out = {}
    fields = run(["git", "diff", "-z", "--name-status", "-M", "--diff-filter=R", base]).split("\0")[:-1]
    for i in range(0, len(fields), 3):
        out[fields[i + 2]] = fields[i + 1]
    return out


def added_lines(base: str, path: str, old: str) -> set[int]:
    diff = run(["git", "diff", "--no-ext-diff", "--no-color", "-U0", "-M", base, "--", old, path])
    added: set[int] = set()
    for hunk in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.M):
        first, count = int(hunk[1]), int(hunk[2] or 1)
        added |= set(range(first, first + count))
    return added


def check(mode: str, files: list[str]) -> int:
    base_sha = merge_base()
    moved_from = renames(base_sha)
    path = ROOT / BASELINE
    base = load(path.read_text() if path.exists() else None)
    then = at(base_sha, BASELINE)
    every = tracked()
    paths = [f for f in files if f in every] if files else every
    if mode == "nix":
        paths = [f for f in paths if f.endswith(".nix")]
    problems = []
    touched = run(["git", "diff", "-z", "--name-only", "--no-renames", base_sha, "--", *COVERED]).split("\0")[:-1]
    moved = True
    if mode == "comments":
        before = sum(comment_lines(p, at(base_sha, p) or "") for p in touched)
        after = sum(comment_lines(p, read(p)) for p in touched if (ROOT / p).exists())
        moved = after <= before
        if not moved:
            problems.append(f"comment lines over the {len(touched)} file(s) touched since the merge base with "
                            f"origin/main rise from {before} to {after}: {' '.join(touched)}")
    for file, (counts, found) in measure(mode, paths).items():
        entry = base.get(file) or base.get(moved_from.get(file, ""))
        for key in KEYS[mode]:
            cap = NEW_FILE_COMMENTS if entry is None and key == "comments" else (entry or {}).get(key, 0)
            if counts[key] > cap and not (entry is None and key == "comments" and moved):
                problems.append(f"{file}: {key} {counts[key]} over its limit {cap}")
                problems += [f"{file}:{f.line}: {f.rule}: {f.text}" for f in found.get(key, [])]
            elif entry is not None and counts[key] < cap and file in touched:
                problems.append(f"{file}: {key} {counts[key]} under its entry {cap}: lower it, "
                                "devenv tasks run nixos:lint-baseline")
        if mode == "comments" and file in touched:
            new = added_lines(base_sha, file, moved_from.get(file, file))
            problems += [f"{file}:{f.line}: {f.rule}: {f.text} (a line this change adds)"
                         for f in found["shapes"] if f.line in new]
    if not files:
        problems += [f"{p}: baseline entry names no tracked file: devenv tasks run nixos:lint-baseline"
                     for p in sorted(set(base) - set(every))]
    if then is None:
        print(f"lint-ratchet: the merge base has no {BASELINE}: day one, the baseline is not compared")
    else:
        was_base = load(then)
        for file, entry in sorted(base.items()):
            was_entry = was_base.get(file) or was_base.get(moved_from.get(file, ""))
            for key in KEYS[mode]:
                was = NEW_FILE_COMMENTS if was_entry is None and key == "comments" else (was_entry or {}).get(key, 0)
                if entry.get(key, 0) > was and not (was_entry is None and key == "comments" and moved):
                    problems.append(f"{BASELINE}: {file} {key} {entry.get(key, 0)} rises over {was} "
                                    f"({'the merge base' if was_entry else 'the new-file limit'})")
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        print(f"lint-ratchet {mode}: {len(problems)} problem(s); the rules are in CLAUDE.md's Comment Policy",
              file=sys.stderr)
        return 1
    print(f"lint-ratchet {mode}: {len(paths)} file(s) within {BASELINE}")
    return 0


def regenerate() -> int:
    path = ROOT / BASELINE
    old = load(path.read_text()) if path.exists() else None
    every = tracked()
    counts = {file: dict(c) for file, (c, _) in measure("comments", every).items()}
    for file, (c, _) in measure("nix", every).items():
        counts[file].update(c)
    new = {}
    for file in every:
        prior = None if old is None else old.get(file)
        new[file] = counts[file] if prior is None else {k: min(v, prior.get(k, 0)) for k, v in counts[file].items()}
    body = ",\n".join(f"  {json.dumps(file)}: {json.dumps(new[file])}" for file in sorted(new))
    path.write_text("{\n" + body + "\n}\n")
    print(f"lint-ratchet: {BASELINE}: {len(new)} entries")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["baseline"]:
        return regenerate()
    if argv[:1] in (["comments"], ["nix"]):
        return check(argv[0], argv[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Unreadable as e:
        print(f"lint-ratchet: {e}", file=sys.stderr)
        sys.exit(2)
