"""scripts/removed-names.py: removed_names(diff) returns the option and systemd unit names a unified diff deletes
and does not declare again, so a later check can look for them in the docs (skills#258, docs drift).
Run: python3 -I scripts/test-removed-names.py"""

import importlib.util
import pathlib
import sys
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


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
