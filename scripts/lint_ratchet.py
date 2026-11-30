#!/usr/bin/env python3
"""Ratchets on tracked .nix, .py, YAML and TOML files against scripts/lint-baseline.json, one entry per file.

  lint_ratchet.py comments [FILE...]  comment lines and the comment rules below (`comments`, `shapes`)
  lint_ratchet.py nix [FILE...]       statix and deadnix findings (`statix`, `deadnix`), .nix only
  lint_ratchet.py baseline            rewrite the baseline: entries only go down, a deleted file's entry goes,
                                      a new file's entry is its counts (checked as above); no baseline: today's

A file's count may not exceed its entry; one under its entry fails until the entry is lowered (`baseline`), so the
baseline stays the ceiling it is. A file without an entry may hold NEW_FILE_COMMENTS comment lines and no rule
finding, statix or deadnix finding. The baseline itself is compared with origin/main's: an entry that rises, or a
new entry over those limits, fails. The comment lines of every file touched since the merge base with origin/main,
deleted ones as 0, may not total more than they did there; a new file over NEW_FILE_COMMENTS passes when that total
holds (comments moved, not added). With FILE arguments (the pre-commit hook: the staged files) only those files and
the baseline are checked; without, every tracked file, and an entry naming no tracked file fails.

Comment rules (`shapes`): commented-out-code (a comment that parses as Python or reads as a Nix binding),
path-header (a file's first comment restates its path or name), long-block (more than three comment lines in a row),
label-comment (a one-line comment whose words all appear in the setting below it, above fewer than four entries),
history (previously, formerly, originally, used to, no longer, was; a bare #N or PR/issue N outside a FIXME; a date
outside a revisit trigger). Each finding prints `file:line: rule: text`. Exit 0 clean, 1 on a finding, 2 when a
file cannot be read or a tool fails: unknown is never a pass. Standard library only, no Nix evaluation."""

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
HISTORY = re.compile(r"\b(previously|formerly|originally|used to|no longer|was)\b", re.I)
ISSUE = re.compile(r"(?<![\w/])#\d+\b|\b(PR|pull request|issue)\s*#?\d+", re.I)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
NIX_BINDING = re.compile(r"^(inherit( \([\w.]+\))?[\w\s'-]*;|[A-Za-z_][\w.'\"-]*\s*=\s*.*[;{\[(]|[}\]]\s*;?)$")
FILLER = set("a an and the of for to this it is config configuration module modules file settings setting "
             "options option nix py script enable enabled".split())
PY_CODE = (ast.Assign, ast.AugAssign, ast.Call, ast.Import, ast.ImportFrom, ast.Return, ast.FunctionDef,
           ast.ClassDef, ast.If, ast.For, ast.While, ast.With, ast.Raise, ast.Assert, ast.Delete)


class Unreadable(Exception):
    pass


@dataclass
class Comment:
    line: int
    text: str
    full: bool


def nix_comments(src: str) -> tuple[list[Comment], int]:
    """Comments in code state, as scripts/nix-comment-metrics.awk scans: `''` and "..." bodies and their
    antiquotations tracked, so a `#` in an embedded script is not Nix. Also the count of code-state lines."""
    stack: list[str] = []
    out: list[Comment] = []
    code_lines = 0
    in_block = False
    for no, line in enumerate(src.splitlines(), 1):
        top = stack[-1] if stack else "code"
        if in_block:
            out.append(Comment(no, line.strip(), True))
        elif top in ("code", "antiquote", "brace"):
            code_lines += 1
        i, n = 0, len(line)
        while i < n:
            if in_block:
                end = line.find("*/", i)
                if end < 0:
                    break
                in_block, i = False, end + 2
                continue
            top = stack[-1] if stack else "code"
            c, c2 = line[i], line[i : i + 2]
            if top == "indented":
                if c2 == "''":
                    if line[i : i + 3] in ("'''", "''\\", "''$"):
                        i += 3
                        continue
                    stack.pop()
                    i += 2
                elif c2 == "${":
                    stack.append("antiquote")
                    i += 2
                else:
                    i += 2 if c == "\\" else 1
            elif top == "quoted":
                if c == "\\":
                    i += 2
                elif c2 == "${":
                    stack.append("antiquote")
                    i += 2
                else:
                    if c == '"':
                        stack.pop()
                    i += 1
            elif c2 == "''":
                stack.append("indented")
                i += 2
            elif c == '"':
                stack.append("quoted")
                i += 1
            elif c == "{" and top in ("antiquote", "brace"):
                stack.append("brace")
                i += 1
            elif c == "}" and top in ("antiquote", "brace"):
                stack.pop()
                i += 1
            elif c == "#":
                out.append(Comment(no, line[i + 1 :].strip(), not line[:i].strip()))
                break
            elif c2 == "/*":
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


def data_comments(src: str) -> list[Comment]:
    """YAML and TOML: a `#` opening a line or after a blank, outside a quoted value (a quote opens one only
    after a blank or `:[{,=-`, so it's in plain text does not), a YAML block scalar and a TOML triple-quoted string."""
    out = []
    block: int | None = None
    triple = ""
    for no, line in enumerate(src.splitlines(), 1):
        indent = len(line) - len(line.lstrip())
        if block is not None and (not line.strip() or indent > block):
            continue
        block = None
        quote, i = triple, 0
        while i < len(line):
            if line[i : i + 3] in ('"""', "'''") and quote in ("", line[i : i + 3]):
                quote = "" if quote else line[i : i + 3]
                i += 3
                continue
            c = line[i]
            if quote:
                if c == quote:
                    quote = ""
                elif c == "\\" and quote == '"':
                    i += 1
            elif c in "\"'" and (i == 0 or line[i - 1] in " \t:[{,=-"):
                quote = c
            elif c == "#" and (i == 0 or line[i - 1] in " \t"):
                out.append(Comment(no, line[i + 1 :].strip(), not line[:i].strip()))
                break
            i += 1
        triple = quote if len(quote) == 3 else ""
        if re.search(r"[:-]\s*[|>][+-]?\d*\s*(#.*)?$", line):
            block = indent
    return out


def words(text: str) -> list[str]:
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w.lower().removesuffix("s") for w in re.findall(r"[A-Za-z0-9]+", split)]


def is_code(text: str) -> bool:
    if NIX_BINDING.match(text):
        return True
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    return any(isinstance(node, PY_CODE) for node in ast.walk(tree))


def shapes(path: str, lines: list[str], comments: list[Comment]) -> list[tuple[int, str, str]]:
    found = []
    commented = {c.line for c in comments if c.full}
    p = pathlib.PurePosixPath(path)
    name = p.parent.name if p.stem in ("default", "__init__") else p.stem
    own = set(words(name)) | set(words(str(p.parent))) | FILLER
    first_code = next((i for i, text in enumerate(lines, 1) if text.strip() and i not in commented), len(lines) + 1)
    for c in comments:
        if c.full and is_code(c.text):
            found.append((c.line, "commented-out-code", c.text))
        if c.full and c.line < first_code and c.line == min(commented) and words(c.text) \
                and not set(words(c.text)) - own:
            found.append((c.line, "path-header", c.text))
        fixme = "FIXME" in c.text
        if (HISTORY.search(c.text) or (ISSUE.search(c.text) and not fixme)
                or (DATE.search(c.text) and "revisit" not in c.text.lower())):
            found.append((c.line, "history", c.text))
        if c.full and c.line - 1 in commented and c.line - 2 in commented and c.line - 3 in commented \
                and c.line - 4 not in commented:
            found.append((c.line - 3, "long-block", "more than three comment lines in a row"))
        if c.full and c.line - 1 not in commented and c.line + 1 not in commented and c.line < len(lines):
            said = set(words(c.text)) - FILLER
            if said and said <= set(words(lines[c.line])) and entries(lines, c.line) < 4:
                found.append((c.line, "label-comment", c.text))
    return sorted(found)


def entries(lines: list[str], start: int) -> int:
    """Lines at the indentation of lines[start] (0-based) in its run of code lines."""
    indent = len(lines[start]) - len(lines[start].lstrip())
    n = 0
    for line in lines[start:]:
        body = line.strip()
        depth = len(line) - len(line.lstrip())
        if not body or body.startswith("#") or depth < indent:
            break
        n += depth == indent
    return n


def owner(rule: str) -> str:
    return "statix" if rule.startswith("statix-") else "deadnix" if rule == "deadnix" else "shapes"


def scan(path: str, src: str) -> tuple[list[Comment], int]:
    """A file's comments and, for .nix, its code-state lines."""
    try:
        if path.endswith(".nix"):
            return nix_comments(src)
        return (py_comments(src) if path.endswith(".py") else data_comments(src)), 0
    except Unreadable as e:
        raise Unreadable(f"{path}: {e}") from e


def comment_counts(path: str) -> tuple[dict[str, int], list[tuple[int, str, str]], int]:
    """(counts, rule findings, code lines) of one file."""
    try:
        src = (ROOT / path).read_text()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"{path}: {e}") from e
    comments, code_lines = scan(path, src)
    found = shapes(path, src.splitlines(), comments)
    return {"comments": len({c.line for c in comments}), "shapes": len(found)}, found, code_lines


def lines_at(ref: str | None, path: str) -> int:
    """Comment lines of path at ref (None: the working tree); 0 where it does not exist."""
    if ref is None:
        if not (ROOT / path).exists():
            return 0
        return comment_counts(path)[0]["comments"]
    proc = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return len({c.line for c in scan(path, proc.stdout)[0]}) if proc.returncode == 0 else 0


def pr_total() -> tuple[int, int, list[str]] | None:
    """Comment lines over the files touched since the merge base with origin/main: (there, now, files)."""
    proc = subprocess.run(["git", "merge-base", "origin/main", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    base = proc.stdout.strip()
    touched = run(["git", "diff", "--name-only", "--no-renames", base, "--", *COVERED]).stdout.splitlines()
    return sum(lines_at(base, p) for p in touched), sum(lines_at(None, p) for p in touched), touched


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode not in (0, 1):
        raise Unreadable(f"{argv[0]} exited {proc.returncode}: {proc.stderr.strip()}")
    return proc


def statix(path: str) -> list[tuple[int, str, str]]:
    found = []
    dec = json.JSONDecoder()
    text, i = run(["statix", "check", "-o", "json", path]).stdout, 0
    while text[i:].strip():
        i += len(text[i:]) - len(text[i:].lstrip())
        obj, i = dec.raw_decode(text, i)
        for r in obj["report"]:
            found.append((r["diagnostics"][0]["at"]["from"]["line"], f"statix-W{r['code']:02}", r["note"]))
    return found


def deadnix(paths: list[str]) -> dict[str, list[tuple[int, str, str]]]:
    found: dict[str, list[tuple[int, str, str]]] = {p: [] for p in paths}
    if paths:
        for line in run(["deadnix", "-o", "json", *paths]).stdout.splitlines():
            obj = json.loads(line)
            found[obj["file"]] = [(r["line"], "deadnix", r["message"]) for r in obj["results"]]
    return found


def measure(mode: str, paths: list[str]) -> dict[str, tuple[dict[str, int], list[tuple[int, str, str]]]]:
    if mode == "comments":
        return {p: comment_counts(p)[:2] for p in paths}
    nix = [p for p in paths if p.endswith(".nix")]
    dead = deadnix(nix)
    out = {}
    for p in nix:
        sx = statix(p)
        out[p] = ({"statix": len(sx), "deadnix": len(dead[p])}, sorted(sx + dead[p]))
    return out


def tracked() -> list[str]:
    return run(["git", "ls-files", *COVERED]).stdout.splitlines()


def load(text: str | None) -> dict[str, dict[str, int]]:
    return json.loads(text) if text else {}


def main_baseline() -> dict[str, dict[str, int]] | None:
    proc = subprocess.run(["git", "show", f"origin/main:{BASELINE}"], cwd=ROOT, capture_output=True, text=True)
    return load(proc.stdout) if proc.returncode == 0 else None


def limit(entry: dict[str, int] | None, key: str) -> int:
    if entry is None:
        return NEW_FILE_COMMENTS if key == "comments" else 0
    return entry.get(key, 0)


def check(mode: str, files: list[str]) -> int:
    path = ROOT / BASELINE
    base = load(path.read_text() if path.exists() else None)
    keys = KEYS[mode]
    every = tracked()
    paths = [f for f in files if f in every] if files else every
    if mode == "nix":
        paths = [p for p in paths if p.endswith(".nix")]
    problems = []
    total = pr_total() if mode == "comments" else None
    moved = total is not None and total[1] <= total[0]
    if total is None and mode == "comments":
        print("lint-ratchet: no merge base with origin/main, the touched files' total is not checked")
    elif total is not None and not moved:
        problems.append(f"comment lines over the {len(total[2])} file(s) touched since origin/main rise from "
                        f"{total[0]} to {total[1]}: {' '.join(total[2])}")
    for p, (counts, found) in measure(mode, paths).items():
        entry = base.get(p)
        for key in keys:
            cap = limit(entry, key)
            if counts[key] > cap and not (entry is None and key == "comments" and moved):
                problems.append(f"{p}: {key} {counts[key]} over its limit {cap}")
                problems += [f"{p}:{no}: {rule}: {text}" for no, rule, text in found if owner(rule) == key]
            elif entry is not None and counts[key] < cap:
                problems.append(f"{p}: {key} {counts[key]} under its entry {cap}: lower it, "
                                "devenv tasks run nixos:lint-baseline")
    if not files:
        problems += [f"{p}: baseline entry names no tracked file: devenv tasks run nixos:lint-baseline"
                     for p in sorted(set(base) - set(every))]
    main = main_baseline()
    if main is None:
        print(f"lint-ratchet: no origin/main:{BASELINE}, the baseline is not compared with main")
    else:
        for p, entry in sorted(base.items()):
            for key in keys:
                was = limit(main.get(p), key)
                if entry.get(key, 0) > was and not (p not in main and key == "comments" and moved):
                    problems.append(f"{BASELINE}: {p} {key} {entry.get(key, 0)} rises over {was} "
                                    f"({'origin/main' if p in main else 'the new-file limit'})")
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
    new = {}
    every = tracked()
    counts = {p: dict(c) for p, (c, _) in measure("comments", every).items()}
    for p, (c, _) in measure("nix", every).items():
        counts[p].update(c)
    for p in every:
        now = counts[p]
        if old is None:
            new[p] = now
        else:
            new[p] = {k: min(v, old[p].get(k, 0)) for k, v in now.items()} if p in old else now
    body = ",\n".join(f"  {json.dumps(p)}: {json.dumps(new[p])}" for p in sorted(new))
    path.write_text("{\n" + body + "\n}\n")
    print(f"lint-ratchet: {BASELINE}: {len(new)} entries")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["baseline"] and len(argv) == 1:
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
