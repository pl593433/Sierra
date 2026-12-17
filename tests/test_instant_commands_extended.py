import unittest
from unittest.mock import Mock, patch

from core import instant_commands


class InstantCommandsExtendedTests(unittest.TestCase):
    def setUp(self):
        instant_commands.clear_context()

    def test_safe_arithmetic_hinglish_and_disk_battery_queries(self):
        calc = instant_commands.classify("calculate 15% of 2400")
        self.assertEqual(calc.tool, "calculate")
        self.assertEqual(calc.args["value"], "360")

        calc2 = instant_commands.classify("kitna hoga (12 + 8) * 3")
        self.assertEqual(calc2.tool, "calculate")
        self.assertEqual(calc2.args["value"], "60")

        self.assertEqual(instant_commands.classify("disk space batao").tool, "disk_status")
        self.assertEqual(instant_commands.classify("battery kitni hai").tool, "battery_status")

        reply = instant_commands.run(calc, "calculate 15% of 2400", actions=Mock(), background=Mock(), system_status=Mock())
        self.assertIn("360", reply)

    def test_contextual_follow_up_and_ambiguity_detection(self):
        amb = instant_commands.classify("us task ka status")
        self.assertEqual(amb.tool, "clarify")

        t = instant_commands.classify("task status #7")
        self.assertEqual(t.args["task_id"], 7)
        follow = instant_commands.classify("us task ka status")
        self.assertEqual(follow.tool, "background_task")
        self.assertEqual(follow.args["task_id"], 7)

        amb2 = instant_commands.classify("search local knowledge for")
        self.assertEqual(amb2.tool, "clarify")

    def test_local_knowledge_and_memory_dispatch_rejects_unsafe(self):
        k = instant_commands.classify("search local knowledge for risk management")
        self.assertEqual(k.tool, "knowledge_search")
        self.assertEqual(k.args["query"], "risk management")

        with patch("core.knowledge.search", return_value={"matches": [{"source": "Given Data/notes.md", "section": "S1", "excerpt": "Kelly criterion"}]}):
            res = instant_commands.run(k, "search local knowledge for risk management", actions=Mock(), background=Mock(), system_status=Mock())
        self.assertIn("Kelly criterion", res)

        m = instant_commands.classify("recall memory for favorite editor")
        self.assertEqual(m.tool, "recall_memory")

        # Never execute compound or financial commands.
        self.assertIsNone(instant_commands.classify("calculate 10 + 20 and buy NIFTY"))
        self.assertIsNone(instant_commands.classify("2 + 2; import os"))
        self.assertIsNone(instant_commands.classify("__import__('os').system('ls')"))
