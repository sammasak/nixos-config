#!/usr/bin/env python3
"""A check's $out holds only a fixed marker (nixos-config#1969): `nix build --rebuild` compares two runs' outputs, so
a log or a time in $out fails a green rerun. Scans the .nix files under each DIR, backslash-continued lines joined, and
fails each $out that is not one of: an argument of touch, mkdir, chmod, find or a cp of store paths only; a file under
$out written by echo, printf or `sort -u` (a catalog); $out itself written by echo or printf of text with no shell
expansion; or $out read with `<`. echo and printf into a file under $out are not held: a fixture builder's ntfy token
writes one so, and `--rebuild` reruns only the named check.

Usage: test-check-out-constant.py DIR...
"""

import re
import sys
from pathlib import Path

OUT = re.compile(r"\$out\b")
SHELL = re.compile(r"\$|`")
ESCAPED = re.compile(r"''\$\{[^{}]*\}")
NIX = re.compile(r"\$\{[^{}]*\}")
QUOTED = re.compile(r"'[^']*'")
REDIRECT = re.compile(r"(?:(?P<read><)|>)\s*\\?\"?$")
SEPARATOR = re.compile(r"&&|[|;]|\\n")
OPENING = re.compile(r"(?<!\\)\"(?=\w)")
BAD = [
    "python3 test.py | tee $out",
    "python3 test.py > $out || { cat $out; exit 1; }",
    "} > $out",
    "done > $out",
    "cat update.out >> $out",
    "grep -c '^PASS' log > $out",
    "cp log $out",
    "} \"$out\" \"$unitSpecPath\"",
    "''\"$out\"''",
    "echo \"extracted $want\" > $out",
    "echo \"at $(date)\" > $out",
    "echo at `date` > $out",
    "echo \"''${x}\" > $out",
    "cp original.jsonl patched.jsonl \"$out/\"",
    "python3 test.py > $out/log",
    "python3 test.py | tee $out/log",
    "python3 test.py \"$out/x\"",
    "date > \"$out/stamp\"",
    "sort -u log > $out",
    "touch x; cat log > $out",
    "sort -u log > $out/names",
    "grep -o x log | sort -u > $out",
    "python3 t.py | tee -a $out",
]
GOOD = [
    "touch $out",
    "python3 t.py; touch $out",
    "env.after or \"touch \\\"$out\\\"\\n\"",
    "} \"${command}\\ntouch $out\\n\";",
    "mkdir -p $out",
    "mkdir \"$out\"",
    "echo \"worker-start passed on ${lib.getExe starter}\" > $out",
    "\"echo 'telemetry on ${toString hosts}' > $out\"",
    "cp ${pkgs.writeText \"check.sh\" x} $out/check.sh",
    "cp ${pkgs.writeText \"${name}.json\" x} $out/a.json",
    "cp -r ${src} $out",
    "chmod -R u+w $out",
    "find $out -name .gitignore -delete",
    "printf '%s\\n' '#!${pkgs.runtimeShell}' \\\n  'exit 0' > $out/bin/curl",
    "grep -o '^[a-z_]*' metrics/backup.prom | sort -u > \"$out/backup.prom\"",
    "promtool check metrics < \"$out/backup.prom\"",
    "$output",
]


def normal(line: str) -> str:
    line = ESCAPED.sub("$v", line)
    while NIX.search(line):
        line = NIX.sub("@", line)
    return QUOTED.sub("Q", line)


def commands(text: str) -> list[tuple[str, str]]:
    cuts = list(SEPARATOR.finditer(text))
    found = [(cuts[-1].group(0) if cuts else "", text[cuts[-1].end() if cuts else 0:])]
    if opens := list(OPENING.finditer(text)):
        found.append(("", text[opens[-1].end():]))
    return [(cut, c.strip()) for cut, c in found]


def fixed(line: str, at: int, end: int) -> bool:
    member, before = line[end:end + 1] == "/", line[:at]
    redirect = REDIRECT.search(before)
    if redirect is None:
        return any(allowed(c.split()) for _, c in commands(before))
    if redirect.group("read"):
        return True
    return any(written(cut, writer, member) for cut, writer in commands(before[:redirect.start()]))


def allowed(args: list[str]) -> bool:
    return bool(args) and args[0] in ("touch", "mkdir", "chmod", "find") or args[:1] == ["cp"] and all(
        a.startswith(("-", "@")) for a in args[1:])


def written(cut: str, writer: str, member: bool) -> bool:
    if writer.startswith("sort -u"):
        return member and cut == "|"
    text = re.match(r"(?:echo|printf)\b(.*)", writer)
    return bool(text) and (member or not SHELL.search(text.group(1)))


def offends(line: str) -> bool:
    line = normal(line)
    return any(not fixed(line, m.start(), m.end()) for m in OUT.finditer(line))


def lines(f: Path) -> list[tuple[int, str]]:
    joined: list[tuple[int, str]] = []
    for i, line in enumerate(f.read_text().splitlines(), 1):
        if joined and joined[-1][1].endswith("\\"):
            joined[-1] = (joined[-1][0], joined[-1][1] + "\n" + line)
        else:
            joined.append((i, line))
    return joined


def main(dirs: list[str]) -> int:
    wrong = [f"rule passes {s!r}" for s in BAD if not offends(s)] + [f"rule fails {s!r}" for s in GOOD if offends(s)]
    for f in sorted(p for d in dirs for p in Path(d).rglob("*.nix")):
        for i, line in lines(f):
            if offends(line):
                wrong.append(f"{f}:{i}: $out is not a fixed marker: {line.strip()}")
    print("\n".join(wrong) or f"PASS: every $out under {' '.join(dirs)} is a fixed marker")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
