"""modules/workers/agents.nix: the agent guest's final push of pool/<id> is retried with a pause and, when every attempt
fails, the guest logs it and still stops, exiting non-zero so its container unit on the host fails. Reads the Nix file
as text."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LINES = (ROOT / "modules/workers/agents.nix").read_text().splitlines()
LOOP = re.compile(r"\b(for|while|until)\b")
PUSH = re.compile(r"git\S*\s+(-C\s+\S+\s+)?push\b|\}\s+push\b")


def block(start, end):
    text = "\n".join(LINES)
    return text[text.index(start) : text.index(end, text.index(start))]


def stop_post_entries():
    return re.findall(r'^\s*"([^"]*)"\s*$', block("ExecStopPost = [", "];"), re.M)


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

    def test_a_clean_tree_still_pushes(self):
        i = push_index()
        self.assertIsNotNone(i)
        self.assertNotIn("commit", LINES[i], "the push is chained to a commit that fails on a clean tree")
        commits = [j for j, line in enumerate(LINES) if re.search(r"\bcommit\b", line) and "parked work" in line]
        self.assertEqual(len(commits), 1, "not exactly one parking commit")
        self.assertRegex(LINES[commits[0]], r"diff --cached --quiet \|\|", "the commit is not skipped on a clean tree")

    def test_only_the_push_is_retried(self):
        i = push_index()
        self.assertIsNotNone(i)
        loop = max(j for j in range(i) if LOOP.search(LINES[j]))
        commit = next(j for j, line in enumerate(LINES) if "parked work" in line)
        self.assertLess(commit, loop, "the commit sits inside the retry loop")
        self.assertRegex(LINES[loop], r"for \w+ in (\S+ ){2,}\S+; do|while|until", "no bounded retry loop")
        self.assertRegex("\n".join(LINES[i : i + 3]), r"\bsleep\s+\d+", "no pause between attempts")

    def test_each_push_attempt_is_bounded_by_a_timeout(self):
        i = push_index()
        self.assertIsNotNone(i)
        self.assertRegex(LINES[i], r"\btimeout\s+\d+\s", "a stalled push can hang the guest")

    def test_failure_names_the_branch(self):
        self.assertRegex("\n".join(LINES), r"echo \"[^\"\n]*pool/''\$\{ID\}[^\"\n]*failed[^\"\n]*\" >&2")

    def test_no_stop_post_entry_can_skip_the_poweroff(self):
        entries = stop_post_entries()
        self.assertEqual(entries, ["+${stop}"], "a failing unprefixed ExecStopPost entry skips every later one")

    def test_a_task_without_a_work_tree_powers_off_cleanly(self):
        stop = block('stop = pkgs.writeShellScript "agent-stop"', "'';")
        self.assertRegex(stop, r"\[\[ -e \$\{work\}/\.git \]\] \|\| exec \S*systemctl poweroff --no-block")
        self.assertLess(stop.index("/.git"), stop.index("${park}"))

    def test_the_guest_stops_either_way_and_a_failure_reaches_the_host(self):
        stop = block('stop = pkgs.writeShellScript "agent-stop"', "'';")
        self.assertRegex(stop, r"\$\{park\}; then\s+exec \S*systemctl poweroff --no-block\s+fi", "a parked task does not power off")
        self.assertRegex(stop, r"systemctl exit [1-9]\w* --no-block\s+exit [1-9]\s*$", "a failed push does not stop the guest non-zero")
        self.assertRegex(stop, r"setpriv --reuid=\$\{dev\.user\}", "the push does not run as the agent's user")


if __name__ == "__main__":
    unittest.main()
