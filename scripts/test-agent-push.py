"""modules/workers/agents.nix: the agent guest's final push of pool/<id> is retried with a pause and, when every attempt
fails, the unit fails with a message instead of powering off with the commit lost. Reads the Nix file as text."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LINES = (ROOT / "modules/workers/agents.nix").read_text().splitlines()
LOOP = re.compile(r"\b(for|while|until)\b")
PUSH = re.compile(r"git\S*\s+(-C\s+\S+\s+)?push\b|\}\s+push\b")


def push_index():
    found = [i for i, line in enumerate(LINES) if PUSH.search(line) and "pool/" in line]
    return found[0] if found else None


class AgentPush(unittest.TestCase):
    def test_push_is_present(self):
        self.assertIsNotNone(push_index(), "no push of pool/<id> in agents.nix")

    def test_push_failure_is_not_ignored(self):
        i = push_index()
        self.assertIsNotNone(i)
        self.assertFalse(LINES[i].lstrip().startswith('"-'), "push is a dash-prefixed, ignored ExecStopPost")

    def test_push_is_retried_in_a_loop_with_a_pause(self):
        i = push_index()
        self.assertIsNotNone(i)
        before = "\n".join(LINES[max(0, i - 8) : i])
        after = "\n".join(LINES[i : i + 8])
        self.assertRegex(before, LOOP, "no loop around the push")
        self.assertRegex(before + after, r"\bsleep\s+\d+", "no pause between attempts")

    def test_exhausted_retries_fail_the_unit_with_a_message(self):
        i = push_index()
        self.assertIsNotNone(i)
        after = "\n".join(LINES[i : i + 12])
        self.assertRegex(after, r"\bexit\s+(1|\"?\$)", "no non-zero exit after the push loop")
        self.assertRegex(after, r"echo\s+.*>&2|printf\s+.*>&2", "no message on stderr after the push loop")


if __name__ == "__main__":
    unittest.main()
