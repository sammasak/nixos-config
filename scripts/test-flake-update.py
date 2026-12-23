"""modules/programs/cli/flake-update's built script, run for real with git and nix, offline: a bare origin whose main
pins two git+file inputs by rev, and the lane's call `UPDATE app BASE FILE BRANCH` with FILE moving only app's rev.
The script re-locks app at the new rev, keeps the other input's lock node, and pushes BRANCH as one commit on BASE
changing flake.nix and flake.lock; a second call finds BRANCH and pushes nothing. nix runs on a private store under
the test's own directory, so it works in a build sandbox.
Run: python3 scripts/test-flake-update.py UPDATE"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish


def main():
    update = sys.argv[1]
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        env = {**os.environ, "HOME": str(t / "home"), "XDG_CACHE_HOME": str(t / "cache"),
               "NIX_CONFIG": f"store = local?root={t}/store\nexperimental-features = nix-command flakes\n",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": str(t / "gitconfig")}

        def git(*argv):
            return subprocess.run(["git", *argv], env=env, check=True, capture_output=True, text=True).stdout.strip()

        revs = {}
        for name in ("app", "other"):
            repo = t / name
            git("init", "-q", "-b", "main", str(repo))
            for n in (1, 2):
                (repo / "f").write_text(f"{name} {n}\n")
                git("-C", str(repo), "add", "f")
                git("-C", str(repo), "commit", "-q", "-m", f"{name} {n}")
                revs[name, n] = git("-C", str(repo), "rev-parse", "HEAD")
        origin, checkout = t / "origin.git", t / "home" / "nixos-config"
        git("init", "-q", "--bare", "-b", "main", str(origin))
        git("clone", "-q", str(origin), str(checkout))
        flake = ("{\n  inputs.app.url = \"git+file://%s?rev=%s\";\n  inputs.app.flake = false;\n"
                 "  inputs.other.url = \"git+file://%s?rev=%s\";\n  inputs.other.flake = false;\n"
                 "  outputs = _: { };\n}\n" % (t / "app", revs["app", 1], t / "other", revs["other", 1]))
        (checkout / "flake.nix").write_text(flake)
        git("-C", str(checkout), "add", "flake.nix")
        subprocess.run(["nix", "flake", "lock", str(checkout)], env=env, check=True, capture_output=True)
        git("-C", str(checkout), "add", "flake.lock")
        git("-C", str(checkout), "commit", "-q", "-m", "base")
        git("-C", str(checkout), "push", "-q", "origin", "HEAD:refs/heads/main")
        base = git("-C", str(checkout), "rev-parse", "HEAD")
        moved = t / "moved.nix"
        moved.write_text(flake.replace(f"rev={revs['app', 1]}", f"rev={revs['app', 2]}"))
        branch = f"lane/app-{revs['app', 2][:12]}"

        r = subprocess.run([update, "app", base, str(moved), branch], env=env, capture_output=True, text=True)
        tip = git("-C", str(origin), "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")
        check(r.returncode == 0 and tip != "", f"the update re-locks and pushes {branch} ({r.returncode}, "
              f"{r.stdout[-300:]!r}, {r.stderr[-600:]!r})")
        if not tip:
            finish()
        old_lock, new_lock = (json.loads(git("-C", str(origin), "show", f"{c}:flake.lock")) for c in (base, tip))
        check(new_lock["nodes"]["app"]["locked"]["rev"] == revs["app", 2]
              and new_lock["nodes"]["other"] == old_lock["nodes"]["other"],
              f"its flake.lock locks app at the new rev and keeps the other input's node ({new_lock['nodes']})")
        check(git("-C", str(origin), "rev-list", "--parents", "-n1", tip).split()[1:] == [base]
              and git("-C", str(origin), "diff", "--name-only", base, tip).split() == ["flake.lock", "flake.nix"]
              and git("-C", str(origin), "show", f"{tip}:flake.nix") + "\n" == moved.read_text(),
              f"one commit on the lane's base, changing only flake.nix (the lane's file, as given) and flake.lock "
              f"({tip})")
        r = subprocess.run([update, "app", base, str(moved), branch], env=env, capture_output=True, text=True)
        check(r.returncode == 0 and "already exists" in r.stdout
              and git("-C", str(origin), "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}") == tip,
              f"a second call finds {branch} and pushes nothing ({r.returncode}, {r.stdout!r})")
    finish()


if __name__ == "__main__":
    main()
