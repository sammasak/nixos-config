#!/usr/bin/env python3
"""Readability gates (#295): every fleet size the current docs state ("six-host", "six hosts") is the number of
entries in flake-modules/hosts.nix, and the README host table has one row per entry. docs/records/ is dated and out
of scope. Seeded cases: wrong counts and a missing README row must be caught. Option descriptions are
flake-modules/option-docs-check.nix's."""
import pathlib
import re

from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORDS = ["two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
# "one host" is a scope ("one host at a time"), not a fleet size
COUNT = re.compile(r"(?<![\w-])(" + "|".join(WORDS) + r"|[2-9]|1[0-9])[- ]hosts?\b(?!-)", re.IGNORECASE)


def number(token):
    return int(token) if token.isdigit() else WORDS.index(token.lower()) + 2


def wrong_counts(text, n):
    return [m.group(0) for m in COUNT.finditer(text) if number(m.group(1)) != n]


def readme_hosts(text):
    # | `lenovo-21CB001PMX` (`lenovo`) | … : the flake attribute where the row gives one, else the name
    return {m.group(2) or m.group(1) for m in re.finditer(r"^\| `([A-Za-z0-9-]+)`(?: \(`([a-z0-9-]+)`\))? \|", text, re.M)}


table = (ROOT / "flake-modules/hosts.nix").read_text()
hosts = set(re.findall(r"^    ([a-z0-9-]+) = \{", table, re.M))
check(len(hosts) >= 5 and "lenovo" in hosts, f"hosts.nix entries are read ({sorted(hosts)})")
n = len(hosts)

check(wrong_counts("a six-host fleet; all six hosts", 6) == [], "seeded: a matching count passes")
check(wrong_counts("One flake, a five-host homelab", 6) == ["five-host"], "seeded: a stale hyphenated count is caught")
check(wrong_counts("**Scale.** 5 hosts, with one host at a time", 6) == ["5 hosts"],
      "seeded: a stale numeric count is caught and `one host` is not a count")
check(wrong_counts("- 2026-11-12 Host reboot", 6) == [], "seeded: a date before `Host` is not a count")
check(wrong_counts("five host-journal collectors; 2 host-local tests", 6) == [],
      "seeded: host-journal and host-local qualify subsystem counts, not the fleet size")
docs = [ROOT / "README.md", ROOT / "CLAUDE.md", ROOT / "flake.nix"] + sorted((ROOT / "docs").glob("*.md"))
stale = [f"{p.relative_to(ROOT)}: {c}" for p in docs for c in wrong_counts(p.read_text(), n)]
check(not stale, f"every fleet size stated in {len(docs)} current docs is {n} ({stale})")

seeded = "| `lenovo-21CB001PMX` (`lenovo`) | Laptop | x |\n| `acer-swift` | Laptop | x |\n"
check(readme_hosts(seeded) == {"lenovo", "acer-swift"}, "seeded: README rows are read by flake attribute")
rows = readme_hosts((ROOT / "README.md").read_text())
check(rows == hosts, f"the README host table has one row per hosts.nix entry (missing {sorted(hosts - rows)}, "
      f"extra {sorted(rows - hosts)})")

finish()
