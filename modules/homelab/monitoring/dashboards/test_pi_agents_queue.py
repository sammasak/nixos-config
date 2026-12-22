import json
import unittest
from pathlib import Path


DASHBOARD = Path(__file__).resolve().parent / "pi-agents.json"


class PiAgentsQueueDashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panels = json.loads(DASHBOARD.read_text())["panels"]
        cls.by_id = {panel["id"]: panel for panel in cls.panels}

    def test_queue_depth_and_age_use_latest_lane_values(self):
        for panel_id, field in ((50, "depth"), (51, "oldest_s")):
            with self.subTest(field=field):
                panel = self.by_id[panel_id]
                query = panel["targets"][0]["expr"]
                self.assertIn('event="ticket_queue"', query)
                self.assertIn('lane=~"local|free-hosted"', query)
                self.assertIn(f"unwrap {field}", query)
                self.assertIn("last_over_time(", query)
                self.assertIn("by (lane)", query)

    def test_blocked_reasons_show_lane_issue_and_reason(self):
        query = self.by_id[52]["targets"][0]["expr"]
        self.assertIn('event="ticket_queue_blocked"', query)
        self.assertIn("sum by (lane, issue, reason)", query)
        self.assertIn("count_over_time(", query)

    def test_queue_panels_are_a_compact_section_before_tools(self):
        positions = [self.by_id[panel_id]["gridPos"] for panel_id in (50, 51, 52)]
        self.assertEqual([position["y"] for position in positions], [105, 105, 105])
        self.assertEqual([position["x"] for position in positions], [0, 6, 12])
        self.assertEqual([position["w"] for position in positions], [6, 6, 12])
        tools_row = next(panel for panel in self.panels if panel["id"] == 32)
        self.assertGreater(tools_row["gridPos"]["y"], 105)

    def test_panel_ids_are_unique(self):
        ids = [panel["id"] for panel in self.panels]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
