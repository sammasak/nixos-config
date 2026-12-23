"""scripts/removed-names.py: removed_names(diff) returns the option and systemd unit names a unified diff deletes
and does not declare again, so a later check can look for them in the docs (skills#258, docs drift).
Run: python3 -I scripts/test-removed-names.py"""

import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("removed-names.py")


def load():
    spec = importlib.util.spec_from_file_location("removed_names", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def diff(*lines):
    head = ["diff --git a/m.nix b/m.nix", "--- a/m.nix", "+++ b/m.nix", "@@ -1,9 +1,9 @@"]
    return "\n".join(head + list(lines)) + "\n"


class RemovedNames(unittest.TestCase):
    def setUp(self):
        self.removed_names = load().removed_names

    def test_option_declarations(self):
        d = diff(
            "-    jumpHosts = lib.mkOption {",
            "-  options.sam.workers.readyText = mkOption {",
            "-    resumeWhen = lib.mkEnableOption \"resume\";",
            "-    paused = mkEnableOption \"pause\";",
        )
        self.assertEqual(self.removed_names(d), {"jumpHosts", "readyText", "resumeWhen", "paused"})

    def test_unit_declarations(self):
        d = diff(
            "-  systemd.services.repo-sweep = {",
            '-  systemd.timers."flake-update" = {',
            "-    systemd.sockets.dev-env-egress.wantedBy = [ ];",
        )
        self.assertEqual(self.removed_names(d), {"repo-sweep", "flake-update", "dev-env-egress"})

    def test_redeclared_name_is_not_removed(self):
        d = diff(
            "-    jumpHosts = lib.mkOption {",
            "+    jumpHosts = mkOption {",
            "-  systemd.services.repo-sweep = {",
            "+  systemd.services.repo-sweep.serviceConfig = {",
        )
        self.assertEqual(self.removed_names(d), set())

    def test_context_added_and_header_lines_ignored(self):
        d = (
            "diff --git a/x.nix b/x.nix\n"
            "--- a/x.nix\n"
            "+++ b/x.nix\n"
            "@@ -1,3 +1,3 @@\n"
            "     kept = lib.mkOption {\n"
            "+    added = lib.mkOption {\n"
            "-    enable = true;\n"
            "-  # systemd.services.note = {\n"
        )
        self.assertEqual(self.removed_names(d), set())

    def test_empty_diff(self):
        self.assertEqual(self.removed_names(""), set())


def git(repo, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True, env=env)


def write(repo, files):
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class DocsCheck(unittest.TestCase):
    def repo(self, base, head):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = pathlib.Path(tmp.name)
        git(repo, "init", "-q", "-b", "main")
        write(repo, base)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        write(repo, head)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "head")
        return repo

    def run_check(self, repo, *args, cwd=None, path=None):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        if path:
            env["PATH"] = f"{path}:{env['PATH']}"
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], cwd=cwd or repo, capture_output=True,
                              text=True, env=env)

    BASE = {
        "m.nix": "{\n  options.x = {\n    jumpHosts = lib.mkOption { };\n    kept = lib.mkOption { };\n  };\n"
                 "  systemd.services.repo-sweep = { };\n}\n",
        "docs/hosts.md": "# Hosts\n\nSet jumpHosts per host.\njumpHostsExtra is another word.\n",
        "docs/records/old.md": "jumpHosts was here.\n",
        "README.md": "repo-sweep runs nightly.\n",
    }
    HEAD = {"m.nix": "{\n  options.x = {\n    kept = lib.mkOption { };\n  };\n}\n"}

    def test_left_in_docs_fails(self):
        r = self.run_check(self.repo(self.BASE, self.HEAD), "HEAD~1")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["README.md:1: removed name repo-sweep", "docs/hosts.md:3: removed name jumpHosts"])

    def test_name_kept_in_code_is_skipped(self):
        head = {**self.HEAD, "other.nix": "{ jumpHosts = 1; repo-sweep = 2; }\n"}
        r = self.run_check(self.repo(self.BASE, head), "HEAD~1")
        self.assertEqual((r.returncode, r.stdout), (0, "removed names: 2 removed, none left in docs\n"), r.stderr)

    def test_clean_docs_pass(self):
        head = {**self.HEAD, "docs/hosts.md": "# Hosts\n", "README.md": "nightly.\n"}
        r = self.run_check(self.repo(self.BASE, head), "HEAD~1")
        self.assertEqual((r.returncode, r.stdout), (0, "removed names: 2 removed, none left in docs\n"), r.stderr)

    def test_no_removed_names(self):
        r = self.run_check(self.repo(self.BASE, {"docs/new.md": "new\n"}), "HEAD~1")
        self.assertEqual((r.returncode, r.stdout), (0, "removed names: 0 removed, none left in docs\n"), r.stderr)

    def test_run_from_a_subdirectory(self):
        repo = self.repo(self.BASE, self.HEAD)
        r = self.run_check(repo, "HEAD~1", cwd=repo / "docs")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["README.md:1: removed name repo-sweep", "docs/hosts.md:3: removed name jumpHosts"])

    def test_longer_word_in_code_does_not_skip(self):
        head = {**self.HEAD, "other.nix": "{ jumpHostsExtra = 1; }\n"}
        r = self.run_check(self.repo(self.BASE, head), "HEAD~1")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("docs/hosts.md:3: removed name jumpHosts", r.stdout.splitlines())

    def test_prose_recording_the_removal_is_not_flagged(self):
        head = {**self.HEAD, "docs/hosts.md": "# Hosts\n\nSet jumpHosts per host.\njumpHosts is gone since #1514.\n"
                "repo-sweep was removed.\n", "README.md": "Deleted: repo-sweep.\n"}
        r = self.run_check(self.repo(self.BASE, head), "HEAD~1")
        self.assertEqual((r.returncode, r.stdout), (1, "docs/hosts.md:3: removed name jumpHosts\n"), r.stderr)

    def test_a_wrapped_sentence_that_records_the_removal(self):
        adr = ("`storeCacheKey`, every host with `storeCacheCaller`. A host sets at\n"
               "most one of the two; fleet.nix asserts it. A sleeping cache admits `sam.fleet.storeUploadReceiver`\n"
               "alone. The receiver is a typed fleet fact, read by store-upload.nix (deleted). fleet.nix asserts it.\n"
               "\n"
               "store-upload and `just prebuild` are deleted: black-pi deploys with `remoteBuild = false`, and lenovo\n"
               "sends its aarch64 build to `sam.fleet.builder` (msi) inside msi's window. `sam.fleet.storeUploadReceiver`,\n"
               "`aarch64Builder` and `prebuilt` are gone; a sleeping cache now admits no host.\n")
        base = {"m.nix": "{\n  options.sam.fleet = {\n    storeUploadReceiver = lib.mkOption { };\n  };\n}\n",
                "docs/adr/0085.md": adr}
        r = self.run_check(self.repo(base, {"m.nix": "{ }\n"}), "HEAD~1")
        self.assertEqual((r.returncode, r.stdout), (1, "docs/adr/0085.md:2: removed name storeUploadReceiver\n"),
                         r.stderr)

    def test_list_items_and_table_rows_are_their_own_sentences(self):
        head = {**self.HEAD, "docs/hosts.md": "# Hosts\n\n- the old relay was removed\n- set jumpHosts per host\n"
                "  on every relay\n", "README.md": "| unit | state |\n| repo-sweep | nightly |\n| old-relay | gone |\n"}
        r = self.run_check(self.repo(self.BASE, head), "HEAD~1")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["README.md:2: removed name repo-sweep", "docs/hosts.md:4: removed name jumpHosts"])

    def test_git_grep_error_exits_2(self):
        repo = self.repo(self.BASE, self.HEAD)
        real = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True).stdout.strip()
        shim = repo / ".shim"
        shim.mkdir()
        (shim / "git").write_text(f'#!/bin/sh\ncase "$1" in grep) echo boom >&2; exit 128;; esac\nexec {real} "$@"\n')
        (shim / "git").chmod(0o755)
        r = self.run_check(repo, "HEAD~1", path=shim)
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("boom", r.stderr)

    def test_reads_head_not_the_working_tree(self):
        repo = self.repo(self.BASE, self.HEAD)
        (repo / "docs/hosts.md").write_text("# Hosts\n")
        (repo / "README.md").write_text("nightly.\n")
        r = self.run_check(repo, "HEAD~1")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["README.md:1: removed name repo-sweep", "docs/hosts.md:3: removed name jumpHosts"])

    def test_three_dot_ignores_what_base_added_later(self):
        repo = self.repo(self.BASE, self.HEAD)
        git(repo, "checkout", "-q", "-b", "later", "HEAD~1")
        write(repo, {"late.nix": "{\n  lateOpt = lib.mkOption { };\n}\n", "docs/late.md": "Use lateOpt.\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base moves on")
        git(repo, "checkout", "-q", "main")
        write(repo, {"docs/plan.md": "lateOpt comes later.\n"})
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "plan")
        r = self.run_check(repo, "later")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("lateOpt", r.stdout)

    def test_outside_a_repository_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.run_check(pathlib.Path(d), "HEAD")
        self.assertEqual((r.returncode, r.stdout, len(r.stderr.splitlines())), (2, "", 1), r.stderr)

    def test_bad_base_exits_2(self):
        repo = self.repo(self.BASE, self.HEAD)
        for args in ((), ("no-such-ref",)):
            r = self.run_check(repo, *args)
            self.assertEqual((r.returncode, r.stdout), (2, ""), args)
            self.assertTrue(r.stderr.strip(), args)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
