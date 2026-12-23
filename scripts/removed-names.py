"""List option and systemd unit names removed in a unified diff."""

import re
import subprocess
import sys

_OPTION_RE = re.compile(
    r"^\s*([a-zA-Z0-9_.\"'-]+)\s*=\s*(?:lib\.)?mk(?:Enable)?Option\b"
)
_UNIT_RE = re.compile(
    r"^\s*(?:config\.)?systemd\.(?:services|timers|sockets|paths)\.(?:\"([^\"]+)\"|([a-zA-Z0-9_-]+))(?:\.[a-zA-Z0-9_\"-]+)*\s*="
)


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


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: removed-names.py BASE", file=sys.stderr)
        return 2
    base = argv[0]
    if _git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode:
        print(f"removed-names: cannot resolve {base}", file=sys.stderr)
        return 2
    diff = _git("diff", "--no-ext-diff", f"{base}...HEAD")
    if diff.returncode:
        print(diff.stderr, end="", file=sys.stderr)
        return 2
    names = removed_names(diff.stdout)
    left = []
    for name in sorted(names):
        if _git("grep", "-q", "-w", "-F", "-e", name, "--", ":!*.md").returncode == 0:
            continue
        hits = _git("grep", "-n", "-w", "-F", "-e", name, "--", "*.md", ":!docs/records/").stdout
        for hit in hits.splitlines():
            path, line, _ = hit.split(":", 2)
            left.append(f"{path}:{line}: removed name {name}")
    if left:
        print("\n".join(sorted(left)))
        return 1
    print(f"removed names: {len(names)} removed, none left in docs")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
