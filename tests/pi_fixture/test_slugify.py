import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from slugify import slugify


class SlugifyTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("Hello World"), "hello-world")

    def test_punctuation_runs_collapse(self):
        self.assertEqual(slugify("Hello,   World!!"), "hello-world")

    def test_edges_trimmed(self):
        self.assertEqual(slugify("  --Nix & Rust--  "), "nix-rust")

    def test_digits_kept(self):
        self.assertEqual(slugify("Pi 4 Model B"), "pi-4-model-b")

    def test_underscore_is_separator(self):
        self.assertEqual(slugify("snake_case_name"), "snake-case-name")

    def test_non_ascii_is_separator(self):
        self.assertEqual(slugify("café au lait"), "caf-au-lait")

    def test_empty_and_symbols_only(self):
        self.assertEqual(slugify(""), "")
        self.assertEqual(slugify("!!! ???"), "")


if __name__ == "__main__":
    unittest.main()
