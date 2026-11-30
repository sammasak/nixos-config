#!/usr/bin/env python3
"""Ratchets on .nix, .py, YAML and TOML files: each file changed since the merge base with UPSTREAM
(LINT_RATCHET_UPSTREAM, default origin/main) is held to its own text there (git's blob of the same path, or of the
path it was renamed from). No data file.

  lint_ratchet.py comments [FILE...]  comment lines and the comment rules
  lint_ratchet.py nix [FILE...]       statix and deadnix findings, .nix only

A changed file may not hold more comment lines, statix or deadnix findings than at the merge base; a new file may
hold NEW_FILE_COMMENTS comment lines and no statix or deadnix finding. The comment lines of all changed files
(deleted ones as 0, a new one within NEW_FILE_COMMENTS as 0) may not total more than there: moved comments count, so
a new file over NEW_FILE_COMMENTS passes only while the total holds. A comment rule finding on a line the change
adds (any line of a long block) fails. The pre-commit hook (STAGED set) reads the index; with FILE arguments the
per-file checks cover those files alone. Without arguments and outside the pre-commit hook (STAGED unset) it also
prints the repo's totals and fails a rule finding anywhere when the merge base has none of that rule. The hook,
without UPSTREAM, compares with HEAD and says so; the gate exits 2. While the hook commits a merge, the base is
the merge base with the commit merged in.
Each finding prints `file:line: rule: text`. Exit 0 clean, 1 on a finding, 2 when a file, a tool or git cannot be
read: unknown is never a pass. Standard library only, no Nix evaluation."""

import ast
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import tokenize
from collections import Counter
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parent.parent
NEW_FILE_COMMENTS = 3
COVERED = (".nix", ".py", ".yaml", ".yml", ".toml")
STAGED = "LINT_RATCHET_STAGED"
UPSTREAM = os.environ.get("LINT_RATCHET_UPSTREAM", "origin/main")
RULES = ("commented-out-code", "path-header", "long-block", "label-comment", "history")
FOLDERS = ("modules/core", "modules/roles", "modules/hardware", "modules/homelab", "modules/homelab/monitoring",
           "modules/workers", "modules/programs", "modules/home", "modules/desktop", "hosts", "flake-modules", "lib",
           "scripts", "pkgs")
PRAGMA = re.compile(r"^(noqa|type:|pragma|fmt:|pylint:|ruff:|mypy:)")
HISTORY = re.compile(r"\b(previously|formerly|originally|no longer|was)\b|(?<!\bis )(?<!\bare )(?<!\bbe )"
                     r"(?<!\bbeen )\bused to\b", re.I)
ISSUE = re.compile(r"(?<![\w/])#\d{1,5}\b|\b(PR|pull request|issue)\s*#?\d+", re.I)
COLOUR = re.compile(r"\b(colou?r|background|foreground|border|theme)\b", re.I)
DATE = re.compile(r"(?<![\w/.-])\d{4}-\d{2}-\d{2}(?![\w/-])")
URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+")
NIX_BINDING = re.compile(r"^(inherit( \([\w.]+\))?[\w\s'-]*;|[A-Za-z_][\w.'\"-]*\s*=\s*.*[;{\[(]|[}\]]\s*;?)$")
BINDING = re.compile(r"^\s*(inherit\b|[\w.'\"-]+\s*[=:])")
BLOCK_SCALAR = re.compile(r"(^\s*-|:)\s+([!&]\S*\s+)*[|>]([+-]?\d?|\d[+-])\s*$")
LIST_KEY = re.compile(r"^(\s*(-\s+)+([!&]\S*\s+)*)[^\s|>!&-]")
YAML_KEY = re.compile(r"^(-\s+)?[a-z_][\w.-]*:\s+(\"[^\"]*\"|'[^']*'|\[.*\]|\{.*\}|[\w./:~-]+)$")
PY_CODE = (ast.Assign, ast.AugAssign, ast.Call, ast.Import, ast.ImportFrom, ast.Return, ast.FunctionDef,
           ast.ClassDef, ast.If, ast.For, ast.While, ast.With, ast.Raise, ast.Assert, ast.Delete)


class Unreadable(Exception):
    pass


@dataclass
class Comment:
    line: int
    text: str
    full: bool


@dataclass
class Finding:
    """A rule's finding at line; a long block spans first..last, and an added line anywhere in it counts."""

    line: int
    rule: str
    text: str
    first: int = 0
    last: int = 0

    def lines(self) -> range:
        return range(self.first or self.line, (self.last or self.line) + 1)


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
                elif pair == "$$" or char == "\\" and state == "quoted":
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
            item = LIST_KEY.match(code)
            block = len(item[1]) if item else indent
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
        prose = URL.sub(" ", c.text)
        dated = DATE.search(prose) and "revisit" not in prose.lower()
        issue = ISSUE.search(prose) and "fixme" not in prose.lower() and not COLOUR.search(prose)
        if HISTORY.search(prose) or dated or issue:
            found.append(Finding(c.line, "history", c.text))
        if c.full and {c.line - 1, c.line - 2, c.line - 3} <= full and c.line - 4 not in full:
            last = c.line
            while last + 1 in full:
                last += 1
            found.append(Finding(c.line, "long-block", f"{last - c.line + 4} comment lines in a row", c.line - 3, last))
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


def run(argv: list[str], ok: tuple[int, ...] = (0,), quiet: bool = False, stdin: str | None = None) -> str:
    """argv's stdout; a status outside ok, undecodable output, or with quiet any stderr, is Unreadable."""
    try:
        proc = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, input=stdin)
    except UnicodeDecodeError as e:
        raise Unreadable(f"{' '.join(argv[:3])}: {e}") from e
    except FileNotFoundError as e:
        raise Unreadable(f"{argv[0]} not found on PATH: run this inside `devenv shell`, which provides it") from e
    if proc.returncode not in ok or quiet and proc.stderr.strip():
        raise Unreadable(f"{' '.join(argv[:3])} exited {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def comments_of(path: str, src: str) -> tuple[int, list[Finding]]:
    """Comment lines and rule findings of path's text."""
    comments = scan(path, src)[0]
    return len({c.line for c in comments}), shapes(path, src.splitlines(), comments)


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


def changes(base: str) -> tuple[dict[str, str | None], set[str]]:
    """Each covered path changed since base (the index in the hook, else the working tree) -> its path at base
    (None: new), and the deleted ones."""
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
        if new.endswith(COVERED):
            out[new] = old if old.endswith(COVERED) and not status.startswith(("A", "C")) else None
            if status.startswith("D"):
                gone.add(new)
    return out, gone


def blob(ref: str, path: str) -> str:
    return run(["git", "show", f"{ref}:{path}"])


def added_lines(base: str, path: str, old: str | None) -> set[int]:
    if old is None:
        return set(range(1, len(head_text(path).splitlines()) + 1))
    diff = run(["git", *diff_args(), "--no-ext-diff", "--no-color", "-U0", "-M", base, "--", old, path])
    added: set[int] = set()
    for hunk in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.M):
        first, count = int(hunk[1]), int(hunk[2] or 1)
        added |= set(range(first, first + count))
    return added


def tree_texts(ref: str | None) -> dict[str, str]:
    """Every covered file's text at ref (None: the tracked files in the working tree), read in one git process."""
    if ref is None:
        return {path: read(path) for path in git_lines(["ls-files", "-z"])
                if path.endswith(COVERED) and (ROOT / path).exists()}
    paths = [p for p in git_lines(["ls-tree", "-r", "-z", "--name-only", ref]) if p.endswith(COVERED)]
    proc = subprocess.run(["git", "cat-file", "--batch"], cwd=ROOT, capture_output=True,
                          input="".join(f"{ref}:{p}\n" for p in paths).encode())
    out, data, at = {}, proc.stdout, 0
    for path in paths:
        header_end = data.index(b"\n", at)
        size = int(data[at:header_end].split()[2])
        try:
            out[path] = data[header_end + 1 : header_end + 1 + size].decode()
        except UnicodeDecodeError as e:
            raise Unreadable(f"{ref}:{path}: {e}") from e
        at = header_end + 2 + size
    return out


def check(mode: str, files: list[str]) -> int:
    base = base_ref()
    changed, gone = changes(base)
    scope = [p for p in changed if p not in gone and (not files or p in files)]
    if mode == "nix":
        scope = [p for p in scope if p.endswith(".nix")]
    unchanged = [f for f in files if f.endswith(COVERED) and f not in changed]
    if unchanged:
        print(f"lint-ratchet: unchanged since {base[:12]}, not checked: {' '.join(unchanged)}")
    problems: list[str] = []
    if mode == "comments":
        before = sum(comments_of(old, blob(base, old))[0] for old in changed.values() if old)
        counts = {path: comments_of(path, head_text(path))[0] for path in changed if path not in gone}
        after = sum(n for path, n in counts.items() if changed[path] or n > NEW_FILE_COMMENTS)
        moved = after <= before
        if not moved:
            problems.append(f"comment lines over the {len(changed)} file(s) changed since {base[:12]} rise from "
                            f"{before} to {after}: {' '.join(changed)}")
        for path in scope:
            old = changed[path]
            count, found = comments_of(path, head_text(path))
            was = comments_of(old, blob(base, old))[0] if old else None
            if was is not None and count > was:
                problems.append(f"{path}: {count} comment lines, {was} at {base[:12]} ({old})")
            if was is None and count > NEW_FILE_COMMENTS and not moved:
                problems.append(f"{path}: a new file with {count} comment lines, over {NEW_FILE_COMMENTS}")
            added = added_lines(base, path, old)
            problems += [f"{path}:{f.line}: {f.rule}: {f.text}" for f in found if added & set(f.lines())]
    else:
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
        problems += totals(mode, base)
    for line in problems:
        print(line, file=sys.stderr)
    if problems:
        print(f"lint-ratchet {mode}: {len(problems)} problem(s); the rules are in CLAUDE.md's Comment Policy",
              file=sys.stderr)
        return 1
    print(f"lint-ratchet {mode}: {len(scope)} changed file(s) checked against {base[:12]}")
    return 0


def totals(mode: str, base: str) -> list[str]:
    """Print the repo's totals for the tracker; a comment rule with no finding at base may have none now."""
    head = tree_texts(None)
    if mode == "nix":
        nix = nix_findings({path: text for path, text in head.items() if path.endswith(".nix")})
        found = Counter(f.rule == "deadnix" for fs in nix.values() for f in fs)
        print(f"totals statix: {found[False]}\ntotals deadnix: {found[True]}")
        return []
    counts = {path: comments_of(path, text) for path, text in head.items()}
    print(f"totals comment lines: {sum(n for n, _ in counts.values())}")
    for folder in FOLDERS:
        print(f"totals {folder}: {sum(n for p, (n, _) in counts.items() if p.startswith(folder + '/'))}")
    now = Counter(f.rule for _, found in counts.values() for f in found)
    was = Counter(f.rule for p, text in tree_texts(base).items() for f in comments_of(p, text)[1])
    for rule in RULES:
        print(f"totals rule {rule}: {now[rule]} ({was[rule]} at {base[:12]})")
    return [f"{p}:{f.line}: {f.rule}: {f.text} (none at {base[:12]}: the rule is absolute)"
            for p, (_, found) in sorted(counts.items()) for f in found if not was[f.rule]]


def main(argv: list[str]) -> int:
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
