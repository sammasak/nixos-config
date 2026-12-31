"""scripts/lint-live-check.py on a scratch git repo: a hosts/, modules/, pkgs/, lib/, flake.nix, flake.lock or
flake-modules/hosts.nix change fails without a whole `Live-check: <name>` line and passes with one, a malformed, empty,
quoted or trailing-junk line fails (a period and prose after the name passes), a docs-only or other flake-modules/ change passes with none, and a base git cannot
resolve exits 2.
Run: python3 scripts/test-lint-live-check.py LINT_LIVE_CHECK_PY"""

import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

lint = os.path.abspath(sys.argv[1])
env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
CASES = [
    ("modules/ change, no line", "modules/a.nix", "Fixes it.\n", 1),
    ("modules/ change, the line", "modules/a.nix", "Fixes it.\nLive-check: dns-resolves\n", 0),
    ("modules/ change, a CRLF line", "modules/a.nix", "Fixes it.\r\nLive-check: dns-resolves\r\n", 0),
    ("docs-only change, no line", "docs/a.md", "Prose.\n", 0),
    ("malformed name", "modules/a.nix", "Live-check: Foo Bar\n", 1),
    ("empty name", "modules/a.nix", "Live-check:\n", 1),
    ("quoted line", "modules/a.nix", "> Live-check: x\n", 1),
    ("flake.lock change, no line", "flake.lock", "Bump.\n", 1),
    ("hosts/ change, no line", "hosts/a/configuration.nix", "Fixes it.\n", 1),
    ("pkgs/ change, no line", "pkgs/a/package.nix", "Fixes it.\n", 1),
    ("lib/ change, no line", "lib/a.nix", "Fixes it.\n", 1),
    ("flake.nix change, no line", "flake.nix", "Fixes it.\n", 1),
    ("flake-modules/hosts.nix change, no line", "flake-modules/hosts.nix", "Fixes it.\n", 1),
    ("another flake-modules/ change, no line", "flake-modules/a.nix", "Fixes it.\n", 0),
    ("trailing junk", "modules/a.nix", "Live-check: x; junk\n", 1),
    ("a name, a period and prose", "modules/a.nix", "Live-check: dns-resolves. Nothing moves at run time.\n", 0),
    ("a period glued to junk", "modules/a.nix", "Live-check: x.y\n", 1),
    ("a name and a bare period", "modules/a.nix", "Live-check: dns-resolves.\n", 0),
    ("prose with no period", "modules/a.nix", "Live-check: dns-resolves nothing moves\n", 1),
]

with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)

    def git(*args):
        subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

    def lint_run(body, *extra):
        (root / ".body").write_text(body)
        return subprocess.run([sys.executable, lint, str(root / ".body"), *extra], cwd=root, env=env,
                              capture_output=True, text=True)

    git("init", "-q", "-b", "main")
    (root / "README").write_text("x\n")
    git("add", "README")
    git("commit", "-q", "-m", "base")
    for what, path, body, want in CASES:
        git("checkout", "-q", "-B", "pr", "main")
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(what + "\n")
        git("add", path)
        git("commit", "-q", "-m", what)
        r = lint_run(body, "--base", "main")
        named = want == 0 or (path in r.stderr and "Live-check: <name>" in r.stderr)
        check(r.returncode == want and named, f"{what}: exit {r.returncode}, want {want} ({r.stderr.strip()!r})")
    r = lint_run("Live-check: x\n", "--base", "no-such-ref")
    check(r.returncode == 2, f"an unknown base exits 2 ({r.returncode}, {r.stderr.strip()!r})")
    r = lint_run("Live-check: x\n", "--bse", "main")
    check(r.returncode == 2, f"a bad flag exits 2 ({r.returncode})")
finish()
