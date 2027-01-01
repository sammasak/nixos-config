"""scripts/lint-marker-grammar.py on a scratch git repo: a script with its own Grade:, Slot:, Done: or Live: pattern
is refused (direct, in an alternation, through a module name, an f-string, `import re as`, `from re import` or the
pattern keyword, after a regex escape), one at its baseline entry passes, factory_machine.py, tests, Live-check: and a marker word in a
non-pattern argument pass, a stale entry fails, an entry raised over --base or one --base lacks fails, FILE arguments hold only their entries, a base with no baseline is not
compared, and an unknown or empty base, a syntax error or a malformed baseline exits 2.
Run: python3 scripts/test-lint-marker-grammar.py LINT_MARKER_GRAMMAR_PY"""

import json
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
BASELINE = "scripts/marker-grammar-baseline.json"
REFUSED = [
    ("its own GRADE pattern", 'import re\nGRADE = re.compile(r"^Grade: (10|[0-9])/10 \\(head ([0-9a-f]{7,40})\\)")\n'),
    ("a Slot: claim", 'import re\nCLAIM = re.compile(r"Slot: (\\S+)\\nJob: review")\n'),
    ("a Done: line in re.search", 'import re\n\ndef f(b):\n    return re.search(r"Done: PR #(\\d+)", b)\n'),
    ("a Live: marker in an alternation", 'import re\nM = re.compile(r"\\s*(?:Slot|Freed|Live|Timeout):[ \\t]")\n'),
    ("a later alternative", 'import re\nM = re.compile(r"(?:Freed|Live):")\n'),
    ("through a module-level name", 'import re\nPAT = r"Grade:\\s*(\\d+)"\nG = re.compile(PAT)\n'),
    ("through an f-string", 'import re\nH = "[0-9a-f]"\nG = re.compile(rf"Grade: (\\d+)/10 \\(head ({H}+)\\)")\n'),
    ("import re as", 'import re as regex\nG = regex.compile("Grade: 9/10")\n'),
    ("from re import", 'from re import compile as c\nG = c("Live: PASS")\n'),
    ("the pattern keyword", 'import re\nG = re.compile(flags=0, pattern="Grade: 9")\n'),
    ("after a word-boundary escape", 'import re\nG = re.compile(r"\\bGrade: (\\d+)")\n'),
    ("after a newline escape", 'import re\nG = re.compile(r"\\S+\\nDone: PR")\n'),
    ("through an annotated name", 'import re\nPAT: str = "Slot: (\\S+)"\nG = re.compile(PAT)\n'),
]
PASSED = [
    ("Live-check:", 'import re\nL = re.compile(r"^Live-check:[ \\t]*(\\S+)$")\n'),
    ("Grade survives:", 'import re\nS = re.compile(r"Grade survives: ([0-9a-f]{40})")\n'),
    ("a marker word in a replacement only", 'import re\nX = re.sub(r"x", "Grade: ", "y")\n'),
    ("a marker string outside re", 'BODY = "Slot: a\\nJob: implement"\n'),
    ("a plain word", 'import re\nG = re.compile(r"Grade (\\d+)")\n'),
    ("a longer word", 'import re\nG = re.compile(r"Alive: (\\d+)|Re-Grade: x")\n'),
    ("a non-pattern re call", 'import re\nE = re.escape("Grade: 9")\n'),
]

with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)

    def git(*args):
        subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

    def put(path, text):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
        git("add", path)

    def run(*args):
        return subprocess.run([sys.executable, lint, *args], cwd=root, env=env, capture_output=True, text=True)

    git("init", "-q", "-b", "main")
    put("README", "x\n")
    git("commit", "-q", "-m", "empty")
    put(BASELINE, "{}\n")
    put("pkgs/factory-machine/factory_machine.py", 'import re\nGRADE = re.compile(r"^Grade: (\\d+)/10")\n')
    put("scripts/test-x.py", 'import re\nG = re.compile(r"Grade: (\\d+)")\n')
    put("pkgs/p/tests/a.py", 'import re\nG = re.compile(r"Slot: (\\S+)")\n')
    put("scripts/test_y.py", 'import re\nG = re.compile(r"Done: (\\S+)")\n')
    git("commit", "-q", "-m", "base")
    r = run()
    check(r.returncode == 0, f"factory_machine.py and tests pass ({r.returncode}, {r.stderr.strip()!r})")
    for what, text in REFUSED:
        put("scripts/a.py", text)
        r = run()
        check(r.returncode == 1 and "scripts/a.py: 1 marker pattern(s), 0 allowed (scripts/a.py:" in r.stderr,
              f"{what} is refused ({r.returncode}, {r.stderr.strip()!r})")
    for what, text in PASSED:
        put("scripts/a.py", text)
        r = run()
        check(r.returncode == 0, f"{what} passes ({r.returncode}, {r.stderr.strip()!r})")
    put("scripts/a.py", REFUSED[0][1])
    put(BASELINE, json.dumps({"scripts/a.py": 1}))
    r = run()
    check(r.returncode == 0, f"a pattern at its entry passes ({r.returncode}, {r.stderr.strip()!r})")
    r = run("--base", "HEAD~1")
    check(r.returncode == 0 and "has no" in r.stdout, f"a base with no baseline is not compared ({r.stdout!r})")
    git("commit", "-q", "-m", "entry")
    put("scripts/a.py", REFUSED[0][1] + 'H = re.compile(r"Done: x")\n')
    r = run("--base", "main")
    check(r.returncode == 1 and "2 marker pattern(s), 1 allowed" in r.stderr, f"a second pattern fails ({r.stderr!r})")
    put(BASELINE, json.dumps({"scripts/a.py": 2}))
    r = run("--base", "main")
    check(r.returncode == 1 and "entry 2 above 1 at main" in r.stderr, f"a raised entry fails ({r.stderr!r})")
    r = run()
    check(r.returncode == 0, f"without --base the raised entry alone is not compared ({r.returncode})")
    put("scripts/a.py", "X = 1\n")
    r = run("--base", "main")
    check(r.returncode == 1 and "under its entry 2" in r.stderr, f"a stale entry fails ({r.stderr!r})")
    put(BASELINE, json.dumps({"scripts/gone.py": 1}))
    r = run()
    check(r.returncode == 1 and "scripts/gone.py: 0 marker pattern(s) under its entry 1" in r.stderr,
          f"an entry for a file with none fails ({r.stderr!r})")
    put(BASELINE, "{}\n")
    r = run("--base", "no-such-ref")
    check(r.returncode == 2, f"an unknown base exits 2 ({r.returncode}, {r.stderr.strip()!r})")
    put("scripts/b.py", REFUSED[0][1])
    put(BASELINE, json.dumps({"scripts/b.py": 1}))
    r = run("--base", "main")
    check(r.returncode == 1 and "scripts/b.py: entry 1 above 0 at main" in r.stderr, f"an entry main lacks fails ({r.stderr!r})")
    r = run("scripts/a.py")
    check(r.returncode == 0, f"FILE arguments hold only their own entries ({r.returncode}, {r.stderr.strip()!r})")
    put("scripts/b.py", "X = 1\n")
    put(BASELINE, "{}\n")
    r = run("--base", "")
    check(r.returncode == 2, f"an empty base exits 2 ({r.returncode})")
    r = run("--base")
    check(r.returncode == 2, f"--base with no ref exits 2 ({r.returncode})")
    put("scripts/a.py", "def (\n")
    r = run()
    check(r.returncode == 2 and "scripts/a.py" in r.stderr, f"a syntax error exits 2 ({r.stderr!r})")
    put("scripts/a.py", "X = 1\n")
    for bad in ("[", '{"scripts/a.py": 0}', '["scripts/a.py"]', '{"scripts/a.py": "1"}', '{"scripts/a.py": true}'):
        put(BASELINE, bad)
        r = run()
        check(r.returncode == 2, f"baseline {bad!r} exits 2 ({r.returncode}, {r.stderr.strip()!r})")
    (root / BASELINE).unlink()
    r = run()
    check(r.returncode == 2, f"a missing baseline exits 2 ({r.returncode})")
    put(BASELINE, "{}\n")
    r = run("scripts/a.py")
    check(r.returncode == 0 and "1 file(s)" in r.stdout, f"FILE arguments replace git ls-files ({r.stdout!r})")
finish()
