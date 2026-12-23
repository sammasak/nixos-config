"""List option and systemd unit names removed in a unified diff."""

import os
import re
import subprocess
import sys

_OPTION_RE = re.compile(
    r"^\s*([a-zA-Z0-9_.\"'-]+)\s*=\s*(?:lib\.)?mk(?:Enable)?Option\b"
)
_UNIT_RE = re.compile(
    r"^\s*(?:config\.)?systemd\.(?:services|timers|sockets|paths)\.(?:\"([^\"]+)\"|([a-zA-Z0-9_-]+))(?:\.[a-zA-Z0-9_\"-]+)*\s*="
)

_ITEM_RE = re.compile(r"\s*[-*|]")
_RECORDED_RE = re.compile(r"\b(?:removed|deleted|gone|dropped|retired|replaced|renamed|undone)\b", re.I)


def _extract(diff: str, sign: str) -> set[str]:
    names = set()
    for line in diff.splitlines():
        if not line.startswith(sign) or line.startswith(sign * 3):
            continue
        content = line[1:]
        if content.lstrip().startswith(("#", "/*")):
            continue
        m = _OPTION_RE.match(content)
        if m:
            names.add(m.group(1).split(".")[-1].strip("\"'"))
            continue
        m = _UNIT_RE.match(content)
        if m:
            names.add(m.group(1) or m.group(2))
    return names


def removed_names(diff: str) -> set[str]:
    return _extract(diff, "-") - _extract(diff, "+")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def _recorded(lines: list[str], line: int, name: str) -> bool:
    start = end = line - 1
    while start and lines[start - 1].strip() and not _ITEM_RE.match(lines[start]):
        start -= 1
    while end + 1 < len(lines) and lines[end + 1].strip() and not _ITEM_RE.match(lines[end + 1]):
        end += 1
    text = " ".join(lines[start:end + 1])
    lo = len(" ".join(lines[start:line - 1])) + (line - 1 > start)
    hi = lo + len(lines[line - 1])
    cuts = [0] + [m.end() for m in re.finditer(r"[.!?](?=\s|$)", text)] + [len(text)]
    said = [text[a:b] for a, b in zip(cuts, cuts[1:]) if a < hi and b > lo and name in text[a:b]]
    return bool(said) and all(_RECORDED_RE.search(x) for x in said)


def _grep(*args: str) -> str | None:
    r = _git("grep", *args)
    if r.returncode > 1:
        print(r.stderr, end="", file=sys.stderr)
        return None
    return r.stdout


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: removed-names.py BASE", file=sys.stderr)
        return 2
    top = _git("rev-parse", "--show-toplevel")
    if top.returncode:
        print("removed-names: not in a git repository", file=sys.stderr)
        return 2
    os.chdir(top.stdout.strip())
    diff = _git("diff", "--no-ext-diff", f"{argv[0]}...HEAD")
    if diff.returncode:
        print(diff.stderr, end="", file=sys.stderr)
        return 2
    names = removed_names(diff.stdout)
    left, docs = [], {}
    for name in sorted(names):
        code = _grep("-l", "-w", "-F", "-e", name, "HEAD", "--", ":!*.md")
        hits = _grep("-n", "-w", "-F", "-e", name, "HEAD", "--", "*.md", ":!docs/records/")
        if code is None or hits is None:
            return 2
        if code:
            continue
        for hit in hits.splitlines():
            _, path, line, _ = hit.split(":", 3)
            if not _recorded(docs.setdefault(path, _git("show", f"HEAD:{path}").stdout.splitlines()), int(line), name):
                left.append(f"{path}:{line}: removed name {name}")
    if left:
        print("\n".join(sorted(left)))
        return 1
    print(f"removed names: {len(names)} removed, none left in docs")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
