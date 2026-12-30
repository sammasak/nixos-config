#!/usr/bin/env python3
"""Fail a factory marker pattern typed outside pkgs/factory-machine/factory_machine.py (#2436).

  lint-marker-grammar.py [--base REF] [FILE...]

A marker pattern is a string literal reaching the pattern argument of a `re` call (compile, search, match, fullmatch,
findall, finditer, sub, subn, split; through `import re as x` or `from re import ...`, and through a module-level
name bound to a literal) that spells `Grade:`, `Slot:`, `Done:` or `Live:`, alone or in an alternation such as
`(?:Slot|Live):`, after a regex escape too. FILE defaults to `git ls-files '*.py'`; tests (test-*, test_*, tests/) are not read. Each file's
count must equal its entry in scripts/marker-grammar-baseline.json (no entry holds zero): above it is a new pattern,
below it a stale entry to lower (with FILE, only FILE's entries). With --base, an entry above REF's entry, or one REF lacks, fails too, unless REF has
no baseline file. Exit 1 on a finding, 2 on a usage, read, parse or git failure."""

import ast
import json
import os
import re
import subprocess
import sys

BASELINE = "scripts/marker-grammar-baseline.json"
HOME = "pkgs/factory-machine/factory_machine.py"
CALLS = frozenset({"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split"})
MARKER = re.compile(r"(?<![\w-])(?:Grade|Slot|Done|Live)(?:\|\w+)*\)?:")
ESCAPE = re.compile(r"\\[A-Za-z]")


class Failed(Exception):
    pass


def is_test(path):
    parts = path.split("/")
    return "tests" in parts[:-1] or parts[-1].startswith(("test-", "test_"))


def literals(node, names):
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.value
        elif isinstance(n, ast.Name) and n.id in names:
            yield names[n.id]


def sites(path, text):
    tree = ast.parse(text, path)
    modules, functions, names = set(), set(), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            modules |= {a.asname or a.name for a in n.names if a.name == "re"}
        elif isinstance(n, ast.ImportFrom) and n.module == "re":
            functions |= {a.asname or a.name for a in n.names if a.name in CALLS}
    for n in tree.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            value = "".join(literals(n.value, {}))
            for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                if isinstance(t, ast.Name):
                    names[t.id] = value
    found = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if not ((isinstance(f, ast.Attribute) and f.attr in CALLS and isinstance(f.value, ast.Name)
                 and f.value.id in modules) or (isinstance(f, ast.Name) and f.id in functions)):
            continue
        pattern = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "pattern"), None)
        if pattern is not None and any(MARKER.search(ESCAPE.sub(" ", s)) for s in literals(pattern, names)):
            found.append(n.lineno)
    return found


def git(*args):
    p = subprocess.run(["git", *args], capture_output=True, text=True)
    if p.returncode:
        raise Failed(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def load(text, where):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Failed(f"{where}: {e}") from None
    if not isinstance(data, dict) or not all(type(v) is int and v > 0 for v in data.values()):
        raise Failed(f"{where}: not an object of positive counts")
    return data


def base_entries(ref):
    git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if subprocess.run(["git", "cat-file", "-e", f"{ref}:{BASELINE}"], capture_output=True).returncode:
        print(f"lint-marker-grammar: {ref} has no {BASELINE}, entries not compared with it")
        return None
    return load(git("show", f"{ref}:{BASELINE}"), f"{ref}:{BASELINE}")


def main(argv):
    base = None
    if argv[:1] == ["--base"]:
        if len(argv) < 2 or not argv[1]:
            print("usage: lint-marker-grammar.py [--base REF] [FILE...]", file=sys.stderr)
            return 2
        base, argv = argv[1], argv[2:]
    try:
        files = argv or git("ls-files", "-z", "*.py").split("\0")
        files = sorted({os.path.normpath(f) for f in files if f} - {HOME})
        with open(BASELINE, encoding="utf-8") as fh:
            entries = load(fh.read(), BASELINE)
        old = base_entries(base) if base else None
        counts = {}
        for path in files:
            if is_test(path):
                continue
            with open(path, encoding="utf-8") as fh:
                lines = sites(path, fh.read())
            if lines:
                counts[path] = lines
    except SyntaxError as e:
        print(f"lint-marker-grammar: {e.filename}:{e.lineno}: {e.msg}", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, Failed) as e:
        print(f"lint-marker-grammar: {e}", file=sys.stderr)
        return 2
    bad = []
    for path in sorted(set(counts) | set(entries)):
        have, allowed = len(counts.get(path, [])), entries.get(path, 0)
        if have > allowed:
            at = ", ".join(f"{path}:{n}" for n in counts[path])
            bad.append(f"{path}: {have} marker pattern(s), {allowed} allowed ({at}); import the grammar from {HOME}")
        elif have < allowed and (not argv or path in files):
            bad.append(f"{path}: {have} marker pattern(s) under its entry {allowed}; lower it in {BASELINE}")
        if old is not None and allowed > old.get(path, 0):
            bad.append(f"{path}: entry {allowed} above {old.get(path, 0)} at {base}; the baseline only shrinks")
    for line in bad:
        print(f"lint-marker-grammar: {line}", file=sys.stderr)
    if bad:
        return 1
    print(f"lint-marker-grammar: {len(files)} file(s), {sum(map(len, counts.values()))} marker pattern(s), "
          f"each at its entry in {BASELINE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
