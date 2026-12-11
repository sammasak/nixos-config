"""nix-find: read-only lookups for one pi-nix run, built for one host at one base commit.

nix-find options REGEX    option names and descriptions declared on the host
nix-find option NAME      one option: type, description, declaring files
nix-find packages REGEX   attribute, version and description in the pinned nixpkgs
"""

import json
import re
import sys

OPTIONS = "@options@"
PACKAGES = "@packages@"
HOST = "@host@"
LIMIT = 15


def text(description: object) -> str:
    if isinstance(description, dict):
        description = description.get("text", "")
    return re.sub(r"\s+", " ", str(description or "")).strip()


def show(rows: list[tuple[str, str, str]], rx: re.Pattern, what: str) -> None:
    hits = [r for r in rows if rx.search(r[0]) or rx.search(r[2])]
    hits.sort(key=lambda r: (not rx.search(r[0]), len(r[0])))
    print(f"{len(hits)} {what} match on {HOST}" + (f", first {LIMIT}:" if len(hits) > LIMIT else ":"))
    for name, kind, desc in hits[:LIMIT]:
        print(f"{name}  [{kind}]  {desc[:160]}")


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("options", "option", "packages"):
        print(__doc__, file=sys.stderr)
        return 64
    mode, query = sys.argv[1], sys.argv[2]
    try:
        rx = re.compile(query if mode != "option" else re.escape(query), re.IGNORECASE)
    except re.error as e:
        print(f"nix-find: not a valid regex: {e}", file=sys.stderr)
        return 2
    if mode == "packages":
        with open(PACKAGES) as f:
            rows = [(a, v or "", text(d)) for a, v, d in json.load(f)]
        show(rows, rx, "packages")
        return 0
    with open(OPTIONS) as f:
        options = json.load(f)
    if mode == "option":
        o = options.get(query)
        if o is None:
            print(f"no option {query} on {HOST}; search with: nix-find options REGEX")
            return 1
        print(f"{query}  [{o.get('type', '')}]{'  read-only' if o.get('readOnly') else ''}")
        print(text(o.get("description"))[:1500])
        print("declared in: " + ", ".join(str(d).split("-source/", 1)[-1] for d in o.get("declarations", [])))
        return 0
    show(
        [(k, o.get("type", ""), text(o.get("description"))) for k, o in options.items()],
        rx,
        "options",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
