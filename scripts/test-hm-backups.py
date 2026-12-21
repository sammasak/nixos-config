"""Each host's cleanup-hm-backups script (modules/core/automation.nix), its rendered text run under bash -e against a
fake home: a week-old *.backup goes, a fresh one and an old non-backup stay, and the podman store (unreadable
subuid-owned dirs under ~/.local/share/containers) is skipped, an old *.backup in it included. ~/.cache is read only
in the dirs Home Manager links into, one level deep: another session's unreadable dir there (Codex's
~/.cache/codex-native-*) is left alone. Seeded: an unreadable dir anywhere else still fails the unit, and so does an
empty list of those dirs, before a find with no start path walks the cwd. One host per run (FACTS_JSON: host, its script
as text, and as a runnable path on an x86 host); a Pi's (aarch64) script is held to the same rendered shape as text.
Run: test-hm-backups.py FACTS_JSON"""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

from gate_probe import check, finish

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
HOST = P["host"]
SCRIPTS = {HOST: P["run"]} if P["run"] else {}
OLD = time.time() - 8 * 86400


def touch(path, old):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n")
    if old:
        os.utime(path, (OLD, OLD))


def run(script, unreadable_elsewhere=False):
    with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as cwd:
        home = pathlib.Path(t)
        touch(pathlib.Path(cwd) / "stray.backup", old=True)
        touch(home / ".config/app/settings.backup", old=True)
        touch(home / ".bashrc.backup", old=True)
        touch(home / ".config/app/fresh.backup", old=False)
        touch(home / ".config/app/notes.txt", old=True)
        store = home / ".local/share/containers/storage/overlay/abc"
        touch(store / "diff/etc/image.backup", old=True)
        (store / "work/work").mkdir(parents=True)
        (store / "work/work").chmod(0)
        touch(home / ".cache/nix-index/files.backup", old=True)
        touch(home / ".cache/other/old.backup", old=True)
        native = home / ".cache/codex-native-828a3e5b/held-native"
        native.mkdir(parents=True)
        native.chmod(0)
        locked = home / "locked"
        if unreadable_elsewhere:
            locked.mkdir()
            locked.chmod(0)
        try:
            r = subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True, cwd=cwd,
                               env={"PATH": os.environ["PATH"], "HOME": str(home)})
            left = {str(p.relative_to(home)) for p in home.rglob("*") if p.is_file() and os.access(p.parent, os.R_OK)}
        finally:
            (store / "work/work").chmod(0o700)
            native.chmod(0o700)
            if unreadable_elsewhere:
                locked.chmod(0o700)
        left |= {"cwd/" + p.name for p in pathlib.Path(cwd).iterdir()}
        return r.returncode, left, r.stdout + r.stderr


check(os.geteuid() != 0, "runs as a user, so a mode-0 dir is unreadable as on the host")
check(bool(P["text"]), f"{HOST} carries the unit")
check(bool(SCRIPTS) == P["x86"], f"{HOST} runs its script exactly when it is x86 ({P['x86']})")
shape = re.sub(r"/nix/store/[a-z0-9]{32}-", "/nix/store/", P["text"] or "")
check(len(re.findall(r"^cacheDirs=\(.*\)$", shape, flags=re.M)) == 1 and "no Home Manager dir under ~/.cache" in shape
      and "/.local/share/containers" in shape,
      f"{HOST}'s script has the rendered shape: one cacheDirs= line, the empty-list refusal and the podman skip")
for host, script in sorted(SCRIPTS.items()):
    rc, left, out = run(script)
    check(rc == 0,
          f"{host}: exits 0 past the unreadable podman store and ~/.cache/codex-native-* ({rc}: {out.strip()})")
    check(".config/app/settings.backup" not in left and ".bashrc.backup" not in left,
          f"{host}: a week-old *.backup goes ({sorted(left)})")
    check({".config/app/fresh.backup", ".config/app/notes.txt"} <= left,
          f"{host}: a fresh backup and an old non-backup stay ({sorted(left)})")
    check(".local/share/containers/storage/overlay/abc/diff/etc/image.backup" in left,
          f"{host}: the podman store is not entered ({sorted(left)})")
    check(".cache/nix-index/files.backup" not in left,
          f"{host}: a week-old backup of Home Manager's ~/.cache target goes ({sorted(left)})")
    check(".cache/other/old.backup" in left,
          f"{host}: ~/.cache is not walked past Home Manager's dirs ({sorted(left)})")
    rc, _, out = run(script, unreadable_elsewhere=True)
    check(rc != 0 and "Permission denied" in out,
          f"seeded {host}: an unreadable dir outside the podman store still fails ({rc}: {out.strip()})")
    empty, n = re.subn(r"^cacheDirs=\(.*\)$", "cacheDirs=()", script, flags=re.M)
    check(n == 1, f"{host}: the script renders its ~/.cache dirs on one cacheDirs= line ({n})")
    rc, left, out = run(empty)
    check(rc != 0 and "no Home Manager dir under ~/.cache" in out and "cwd/stray.backup" in left,
          f"seeded {host}: no ~/.cache dirs fails the unit, the cwd's old *.backup untouched "
          f"({rc}: {out.strip()}; {sorted(left)})")
finish()
