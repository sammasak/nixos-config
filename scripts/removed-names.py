"""List option and systemd unit names removed in a unified diff."""

import re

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
