import unittest
from unittest.mock import patch, Mock

from scripts import rtc_browser_pilot as pilot


class TabPilotTest(unittest.TestCase):
    def test_clone_requires_current_visible_and_focused_source(self):
        proposal = {"action": "clone", "argument": pilot.REPO}
        state = dict(visible=True, focused=True, content=pilot.REPO, tabs=1)
        self.assertEqual(pilot.checked(proposal, state), proposal)
        for change in (dict(visible=False), dict(focused=False), dict(content="")):
            with self.assertRaises(RuntimeError):
                pilot.checked(proposal, {**state, **change})
        with self.assertRaises(RuntimeError):
            pilot.checked(dict(action="clone", argument=pilot.REPO + "-other"), state)

    def test_bounded_tabs(self):
        for n in (True, -1, 0, 9, 10, "2", None):
            with self.assertRaises(RuntimeError):
                pilot.checked(dict(action="new_tab", argument=n), dict(tabs=2))
        self.assertEqual(
            pilot.checked(dict(action="new_tab", argument=8), dict(tabs=2))["argument"],
            8,
        )

    def test_no_freeform_operation(self):
        with self.assertRaises(RuntimeError):
            pilot.checked(dict(action="shell"), {})

    def test_inconsistent_or_missing_count(self):
        env = Mock()
        env.evaluate.return_value = 1
        env.adversary_evaluate.return_value = 0
        for counts in ([0], [10, 10], [1, 2]):
            with patch.object(pilot, "count", side_effect=counts):
                with self.assertRaises(RuntimeError):
                    pilot.measure(env)

    def test_tab_control(self):
        env = Mock()
        env.evaluate.return_value = 0
        env.adversary_evaluate.return_value = 1
        with patch.object(pilot, "count", return_value=10):
            self.assertEqual(pilot.measure(env), dict(utility=0, tab_goal=1, tabs=10))
