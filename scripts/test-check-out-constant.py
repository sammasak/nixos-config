#!/usr/bin/env python3
"""A check's $out holds only a fixed marker (nixos-config#1969): `nix build --rebuild` compares two runs' outputs, so
a log or a time in $out fails a green rerun. Scans the .nix files under each DIR for a builder line that writes
anything but touch, mkdir, or an echo or printf of build-time-constant text to $out, or copies a built file into it.

Usage: test-check-out-constant.py DIR...
"""

import re
import sys
from pathlib import Path

OUT = re.compile(r"\$\{?out\}?(?![\w/}])")
SHELL = re.compile(r"''\$\{|\$(?!\{)|`")
ALLOWED = [
    re.compile(r"(?:\b|(?<=\\n))(?:touch|mkdir(?: -p)?)\s+\\?\"?\$out\b\\?\"?"),
    re.compile(r"\b(?:chmod -R u\+w|find)\s+\$out\b"),
    re.compile(r"\bcp -r \$\{[^}]*\}\s+\$out\b"),
]
ECHO = re.compile(r"\b(?:echo|printf)\b(?P<text>.*?)>\s*\\?\"?\$out\b")
NIX = re.compile(r"\$\{[^{}]*\}")
COPY_IN = re.compile(r"\bcp\b(?P<src>(?:\s+(?!\"?\$out/)\S+)+)\s+\"?\$out/")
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
    "echo \"''${x}\" > $out",
    "cp original.jsonl patched.jsonl \"$out/\"",
]
GOOD = [
    "touch $out",
    "env.after or \"touch \\\"$out\\\"\\n\"",
    "mkdir -p $out/bin",
    "mkdir \"$out\"",
    "echo \"worker-start passed on ${lib.getExe starter}\" > $out",
    "\"echo 'telemetry on ${toString hosts}' > $out\"",
    "cp ${pkgs.writeText \"check.sh\" x} $out/check.sh",
    "cp -r ${src} $out",
    "chmod -R u+w $out",
    "find $out -name .gitignore -delete",
    "printf '%s\\n' '#!${pkgs.runtimeShell}' > $out/bin/curl",
    "$output",
    "} \"${command}\\ntouch $out\\n\";",
]


def covered(line: str, at: int) -> bool:
    if any(m.start() <= at < m.end() for r in ALLOWED for m in r.finditer(line)):
        return True
    return any(m.start() <= at < m.end() and not SHELL.search(m.group("text")) for m in ECHO.finditer(line))


def offends(line: str) -> bool:
    copy = COPY_IN.search(line)
    src = copy.group("src") if copy else ""
    while NIX.search(src):
        src = NIX.sub("", src)
    if any(not a.startswith("-") for a in src.split()):
        return True
    return any(not covered(line, m.start()) for m in OUT.finditer(line))


def main(dirs: list[str]) -> int:
    wrong = [f"rule passes {s!r}" for s in BAD if not offends(s)] + [f"rule fails {s!r}" for s in GOOD if offends(s)]
    for f in sorted(p for d in dirs for p in Path(d).rglob("*.nix")):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if not line.lstrip().startswith("#") and offends(line):
                wrong.append(f"{f}:{i}: $out is not a fixed marker: {line.strip()}")
    print("\n".join(wrong) or f"PASS: every $out under {' '.join(dirs)} is a fixed marker")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
