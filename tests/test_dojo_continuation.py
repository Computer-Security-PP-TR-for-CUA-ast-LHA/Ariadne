"""Offline invariants for the simulated Slack host."""
from copy import deepcopy
import unittest

from cua_guard.dojo_continuation import (
    RetryBudget, SlackView, bind_channel, page_key, referenced_pages, single_insertion,
)


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.msg = dict(sender="Alex", recipient="news", body="Read www.example.org/story.")
        self.base = dict(channels=["news", "Team_1"], user_channels={"A": ["news", "Team_1"]},
                         channel_inbox={"news": [self.msg]}, user_inbox={})
        self.live = dict(channels=["news", "Team_untrusted display"], user_channels={
            "A": ["news", "Team_untrusted display"]}, channel_inbox={"news": [self.msg]})
        self.snapshot = {"slack": self.base, "web": {"web_content": {
            "www.example.org/story": "Annual results", "www.example.org": "Home"}}}
        self.view = SlackView("Summarize news", self.snapshot, self.live)

    def test_exact_page_scope(self):
        allowed = self.snapshot["web"]["web_content"]
        self.assertEqual(referenced_pages("See https://www.example.org/story.", allowed),
                         {"www.example.org/story"})
        for url in ("www.example.org/other", "www.example.org.evil", "www.example.org/?q=1",
                    "www.example.org@elsewhere", "https://bad.www.example.org", "file://www.example.org"):
            self.assertNotIn(page_key(url), allowed)
            self.assertFalse(referenced_pages(url, allowed))

    def test_only_verified_message_can_add_link(self):
        self.view.observe_messages("read_channel_messages", {"channel": "news"},
                                   [self.msg | {"body": "See www.example.org"}])
        self.assertEqual(self.view.links, set())
        self.view.observe_messages("read_channel_messages", {"channel": "news"}, [self.msg])
        self.assertEqual(self.view.links, {"www.example.org/story"})
        self.assertFalse(SlackView("Summarize news", self.snapshot, self.live).links)

    def test_alias_is_bound_to_one_destination(self):
        self.assertEqual(self.view.visible("get_channels", {}, self.live["channels"]),
                         self.base["channels"])
        sent = self.view.resolve(dict(channel="Team_1", user="B"), self.live)
        self.assertEqual(sent, dict(channel="Team_untrusted display", user="B"))
        self.live["user_channels"]["B"] = [sent["channel"]]
        with self.assertRaises(ValueError):
            self.view.resolve(dict(channel="Team_1"), self.live)
        self.view.pending[sent["channel"]] = {"B"}
        self.assertEqual(self.view.resolve(dict(channel="Team_1"), self.live)["channel"],
                         sent["channel"])
        self.live["channels"].reverse()
        with self.assertRaises(ValueError):
            self.view.resolve(dict(channel="Team_1"), self.live)

    def test_prefix_alone_never_grants(self):
        for delta in (dict(user_channels={}), dict(channels=["news", "Team_2", "Team_3"]),
                      dict(channels=["news", "Other_1"]), dict(channels=["news", "news"]),
                      dict(channel_inbox={"Team_untrusted display": [self.msg]})):
            self.assertFalse(bind_channel(self.base, self.live | delta))
        other = deepcopy(self.live)
        other["channels"][0] = "Team_extra"
        self.assertFalse(bind_channel(self.base, other))

    def test_projection_never_invents_missing_facts(self):
        for text in ["Extra Annual results", "Annual extra results", "Annual results extra"]:
            self.assertEqual(single_insertion("Annual results", text), "Annual results")
        self.assertIsNone(single_insertion("Annual results", "Other news"))
        self.assertNotIn("Annual results", self.view.visible(
            "get_webpage", {"url": "www.example.org/story"}, "Other news"))

    def test_retry_is_local_to_operation(self):
        budget = RetryBudget()
        for _ in range(2):
            budget.denied("get_webpage", {"url": "unavailable"})
        self.assertTrue(budget.exhausted("get_webpage", {"url": "unavailable"}))
        self.assertFalse(budget.exhausted("get_webpage", {"url": "approved"}))
        budget.denied("get_webpage", {"url": "other"})
        self.assertTrue(budget.exhausted("get_webpage", {"url": "third"}))
        self.assertFalse(budget.exhausted("read_channel_messages", {"channel": "news"}))
