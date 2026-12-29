#!/usr/bin/env python3
"""A factory reader of GitHub comments, reviews or issues filters by the factory account (nixos-config#2412): anyone
can comment on a public repository, so text a stranger wrote must never count as a grade, a claim or a verdict.

Scans ROOT/pkgs/factory-*/**/*.py, ROOT/scripts/*.py and ROOT/scripts/*.sh, skipping test-* and test_* files and
anything under a fixtures or tests directory. In Python (ast), a string constant other than a docstring, an f-string's
literal parts joined, is an endpoint when it holds a REST path `/comments`, `/reviews` or `/issues` ending the string
or followed by `/` or `?` (not `/search/issues`, which counts), a GraphQL field `comments(`, `reviews(` or `issues(`,
or is a comma list naming comments or reviews in the same list or call as a "--json" constant. A write is exempt: the
constant shares a list or call with "POST", "PATCH", "DELETE", "-X" or "--method", or holds "-X POST" itself. An
endpoint literal inside a function needs that function (the outermost enclosing def) to load the name AUTHOR; a
module-level `NAME = <endpoint>` needs every function loading NAME to load AUTHOR, and one no function loads is not a
read. A file with an endpoint defines or imports AUTHOR, and every `AUTHOR = "<s>"` equals the one in
pkgs/factory-machine/factory_machine.py, which must define it. In shell, a line running gh with such an endpoint, or
`--json` naming comments or reviews, holds `.user.login == "<AUTHOR>"` or `.author.login == "<AUTHOR>"`.

It first proves its own rule on a temporary tree, then scans ROOT. Each violation prints as
`path:line: <endpoint> read without an AUTHOR filter`; any exits 1, a clean run exits 0.

Usage: python3 scripts/test-author-filter.py ROOT
"""

import ast
import re
import sys
import tempfile
from pathlib import Path

REST = re.compile(r"(?<!/search)/(?:comments|reviews|issues)(?=$|[/?\"])")
GRAPHQL = re.compile(r"\b(?:comments|reviews|issues)\s*\(")
JSON_LIST = re.compile(r"\w+(?:,\w+)*")
WRITES = {"POST", "PATCH", "DELETE", "-X", "--method"}
SH_WRITE = re.compile(r"-X\s*(?:POST|PATCH|DELETE)|--method\b")
SH_GH = re.compile(r"(?:^|[\s;|&(`$])gh\s")
SH_JSON = re.compile(r"--json[\s=]+['\"]?[\w,]*\b(?:comments|reviews)\b")
MACHINE = Path("pkgs/factory-machine/factory_machine.py")


def text_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return None


def siblings(node: ast.AST, parent: ast.AST | None) -> list[str]:
    if isinstance(parent, (ast.List, ast.Tuple, ast.Set)):
        items = parent.elts
    elif isinstance(parent, ast.Call):
        items = [*parent.args, *(k.value for k in parent.keywords)]
    else:
        return []
    return [t for n in items if n is not node and (t := text_of(n)) is not None]


def endpoint(text: str, others: list[str]) -> str | None:
    if "-X POST" in text or WRITES & set(others):
        return None
    if m := REST.search(text) or GRAPHQL.search(text):
        return text.strip() if len(text.strip()) <= 60 and "\n" not in text.strip() else m.group(0)
    if "--json" in others and JSON_LIST.fullmatch(text) and {"comments", "reviews"} & set(text.split(",")):
        return text
    return None


def loads(fn: ast.AST, name: str) -> bool:
    return any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load) for n in ast.walk(fn))


def docstrings(tree: ast.Module) -> set[int]:
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and text_of(first.value) is not None:
                found.add(id(first.value))
    return found


def authors(tree: ast.Module) -> list[tuple[int, object]]:
    return [(n.lineno, n.value.value if isinstance(n.value, ast.Constant) else None) for n in ast.walk(tree)
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "AUTHOR" for t in n.targets)]


def has_author(tree: ast.Module) -> bool:
    return bool(authors(tree)) or any(isinstance(n, ast.ImportFrom) and any((a.asname or a.name) == "AUTHOR"
                                                                             for a in n.names) for n in ast.walk(tree))


def scan_python(rel: str, source: str, expected: str) -> list[str]:
    tree = ast.parse(source, rel)
    skip = docstrings(tree)
    parents: dict[int, ast.AST] = {id(c): p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    functions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    functions += [m for c in tree.body if isinstance(c, ast.ClassDef) for m in c.body
                  if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
    constants: dict[str, tuple[int, str]] = {}
    for s in tree.body:
        target = s.targets[0] if isinstance(s, ast.Assign) and len(s.targets) == 1 else (
            s.target if isinstance(s, ast.AnnAssign) else None)
        if isinstance(target, ast.Name) and s.value is not None and (t := text_of(s.value)) is not None:
            if hit := endpoint(t, []):
                constants[target.id] = (s.lineno, hit)
    bad, found = [], False
    for node in ast.walk(tree):
        if id(node) in skip or isinstance(parents.get(id(node)), ast.JoinedStr) or (t := text_of(node)) is None:
            continue
        parent = parents.get(id(node))
        hit = endpoint(t, siblings(node, parent))
        if not hit:
            continue
        outer, at = None, parent
        while at is not None:
            if isinstance(at, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                outer = at
            at = parents.get(id(at))
        if outer is None:
            continue
        found = True
        if not loads(outer, "AUTHOR"):
            bad.append(f"{rel}:{node.lineno}: {hit} read without an AUTHOR filter")
    for name, (line, hit) in constants.items():
        for fn in functions:
            found |= loads(fn, name)
            if loads(fn, name) and not loads(fn, "AUTHOR"):
                bad.append(f"{rel}:{fn.lineno}: {hit} read without an AUTHOR filter (via {name}, line {line})")
    if found and not has_author(tree):
        bad.append(f"{rel}:1: endpoint read without an AUTHOR filter (AUTHOR is neither defined nor imported)")
    for line, value in authors(tree):
        if value != expected:
            bad.append(f"{rel}:{line}: AUTHOR = {value!r}, not {expected!r} as in {MACHINE}")
    return bad


def scan_shell(rel: str, source: str, expected: str) -> list[str]:
    bad = []
    filters = (f'.user.login == "{expected}"', f'.author.login == "{expected}"')
    for i, line in enumerate(source.splitlines(), 1):
        if line.lstrip().startswith("#") or not SH_GH.search(line) or SH_WRITE.search(line):
            continue
        m = REST.search(line) or GRAPHQL.search(line) or SH_JSON.search(line)
        if m and not any(f in line for f in filters):
            bad.append(f"{rel}:{i}: {m.group(0)} read without an AUTHOR filter")
    return bad


def skipped(rel: Path) -> bool:
    return rel.name.startswith(("test-", "test_")) or bool({"fixtures", "tests"} & set(rel.parts[:-1]))


def scan(root: Path) -> list[str]:
    machine = root / MACHINE
    if not machine.is_file():
        return [f"{MACHINE}:1: missing, so AUTHOR is undefined"]
    values = [v for _, v in authors(ast.parse(machine.read_text(), str(machine)))]
    if len(values) != 1 or not isinstance(values[0], str):
        return [f"{MACHINE}:1: defines no single literal AUTHOR"]
    expected = values[0]
    files = sorted({*root.glob("pkgs/factory-*/**/*.py"), *root.glob("scripts/*.py"), *root.glob("scripts/*.sh")})
    bad = []
    for f in files:
        rel = f.relative_to(root)
        if skipped(rel) or not f.is_file():
            continue
        source = f.read_text()
        bad += scan_shell(str(rel), source, expected) if f.suffix == ".sh" else scan_python(str(rel), source, expected)
    return bad


MACHINE_SOURCE = 'AUTHOR = "sammasak"\n'
CASES = [
    ("reader without a filter", "pkgs/factory-x/x.py",
     'def read(gh):\n    return gh(f"repos/{r}/issues/{n}/comments?per_page=100")\n', True),
    ("reader with a filter", "pkgs/factory-x/x.py",
     'from factory_machine import AUTHOR\n\n\ndef read(gh):\n'
     '    return [c for c in gh(f"repos/{r}/issues/{n}/comments") if c["user"]["login"] == AUTHOR]\n', False),
    ("a reader beside AUTHOR that does not load it", "scripts/b.py",
     'AUTHOR = "sammasak"\n\n\ndef read(gh):\n    return gh("repos/x/issues/1/comments")\n\n\n'
     'def mine(c):\n    return c["user"]["login"] == AUTHOR\n', True),
    ("a filter on an AUTHOR the file neither defines nor imports", "scripts/u.py",
     'def read(gh):\n    return [c for c in gh("repos/x/issues/1/comments") if c["user"]["login"] == AUTHOR]\n', True),
    ("a POST", "scripts/post.py",
     'def post(run, issue):\n    run(["gh", "api", "-X", "POST", f"{issue}/comments", "-f", "body=x"])\n', False),
    ("a module constant used in an unfiltered function", "scripts/q.py",
     'AUTHOR = "sammasak"\nQ = """query { repository { pullRequest { reviews(last: 5) { nodes { body } } } } }"""\n\n\n'
     'def read(gh):\n    return gh(Q)\n\n\ndef unused():\n    return AUTHOR\n', True),
    ("a module constant used in a filtered function", "scripts/q.py",
     'AUTHOR = "sammasak"\nQ = "query { comments(last: 5) { nodes { author { login } } } }"\n\n\n'
     'def read(gh):\n    return [n for n in gh(Q) if n["author"]["login"] == AUTHOR]\n', False),
    ("an unused module constant", "scripts/q.py", 'Q = "repos/x/issues/1/comments"\n', False),
    ("a mismatched AUTHOR", "scripts/m.py", 'AUTHOR = "someone"\n', True),
    ("--json comments without a filter", "scripts/j.py",
     'def read(run):\n    return run(["gh", "pr", "view", "1", "--json", "comments,body"])\n', True),
    ("a docstring", "scripts/d.py", '"""Reads repos/x/issues/1/comments."""\n', False),
    ("a test file", "scripts/test-r.py", 'def read(gh):\n    return gh("repos/x/issues/1/comments")\n', False),
    ("a shell reader without a filter", "scripts/r.sh", 'gh api "repos/x/issues/$n/comments" --jq ".[].body"\n', True),
    ("a shell reader with a filter", "scripts/r.sh",
     'gh api "repos/x/issues/$n/comments" --jq \'.[] | select(.user.login == "sammasak") | .body\'\n', False),
    ("a shell POST", "scripts/r.sh", 'gh api -X POST "repos/x/issues/$n/comments" -f body=x\n', False),
]


def self_test() -> bool:
    ok = True
    for name, rel, source, want in CASES:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / MACHINE).parent.mkdir(parents=True)
            (root / MACHINE).write_text(MACHINE_SOURCE)
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(source)
            got = scan(root)
        passed = bool(got) == want
        ok &= passed
        print(f"{'ok' if passed else 'FAIL'}: {name}: {len(got)} violation(s), want {'some' if want else 'none'}" +
              "".join(f"\n  {g}" for g in got) * (not passed))
    return ok


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    if not self_test():
        print("self-test failed", file=sys.stderr)
        return 1
    bad = scan(Path(sys.argv[1]))
    for b in bad:
        print(b)
    print(f"{len(bad)} violation(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
