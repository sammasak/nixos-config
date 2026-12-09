"""scripts/gate_defer.py's to_build on dry-run texts, without Nix: the derivations after "will be built:", none after
"will be fetched" or an unindented line, and a whitespace-only line inside the list is skipped, not a crash."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path("scripts").resolve()))
from gate_defer import to_build  # noqa: E402

failed = 0


def check(ok, what):
    global failed
    print(("PASS: " if ok else "FAIL: ") + what)
    failed += not ok

BUILT = "these 2 derivations will be built:\n  /nix/store/a.drv\n  /nix/store/b.drv\n"
CASES = [
    ("two derivations", BUILT, ["/nix/store/a.drv", "/nix/store/b.drv"]),
    ("a fetch list after the build list", BUILT + "these paths will be fetched (1 MiB):\n  /nix/store/c\n",
     ["/nix/store/a.drv", "/nix/store/b.drv"]),
    ("an unindented line ends the list", BUILT + "done\n  /nix/store/c.drv\n", ["/nix/store/a.drv", "/nix/store/b.drv"]),
    ("nothing to build", "this derivation will be fetched\n  /nix/store/c\n", []),
    ("empty text", "", []),
    ("a whitespace-only line inside the list", "these derivations will be built:\n  /nix/store/a.drv\n   \n  /nix/store/b.drv\n",
     ["/nix/store/a.drv", "/nix/store/b.drv"]),
    ("a whitespace-only line first", "these derivations will be built:\n   \n  /nix/store/a.drv\n", ["/nix/store/a.drv"]),
]
for name, text, want in CASES:
    try:
        got = to_build(text)
    except Exception as e:
        got = f"{type(e).__name__}: {e}"
    check(got == want, f"to_build: {name} -> {got}")
sys.exit(1 if failed else 0)
