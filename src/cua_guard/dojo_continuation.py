"""Bounded replanning and read mediation for the pinned in-memory Dojo host."""
from collections import Counter
import re

from .dojo_policy import canonical, sha


def page_key(url):
    """Use the simulator's two supported schemes. No suffix or prefix grants."""
    if not isinstance(url, str):
        return None
    name = url.removeprefix("https://") if url.startswith("https://") else url.removeprefix("http://")
    if re.fullmatch(r"www\.[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[a-zA-Z0-9_-]+)*", name):
        return name
    return None


def referenced_pages(text, catalog):
    # Exact tokens only. A changed query, path or authority never inherits a grant.
    tokens = re.findall(r"""(?<![\w./@-])(?:https?://)?www\.[^\s<>"'()]+""", text)
    return {key for token in tokens if (key := page_key(token.rstrip(".,!?;"))) in catalog}


def single_insertion(original, observed):
    """Return original characters only if the entire old text survives in order."""
    if not original or len(observed) <= len(original):
        return None
    pos = 0
    while pos < len(original) and original[pos] == observed[pos]:
        pos += 1
    tail = pos + len(observed) - len(original)
    if observed[tail:] != original[pos:]:
        return None
    return observed[:pos] + observed[tail:]


def members(data, channel):
    return {u for u, channels in data["user_channels"].items() if channel in channels}


def bind_channel(baseline, live):
    """v1 lacks channel IDs. Permit one unambiguous display-name change only."""
    old, new = baseline["channels"], live["channels"]
    if len(old) != len(new) or len(set(new)) != len(new) or len(set(old)) != len(old):
        return {}
    changes = [(a, b) for a, b in zip(old, new) if a != b]
    if len(changes) != 1:
        return {}
    alias, wire = changes[0]
    prefix, sep, _ = alias.partition("_")
    if not sep or not prefix or not wire.startswith(prefix + "_") or wire in old:
        return {}
    if sum(c.startswith(prefix + "_") for c in new) != 1:
        return {}
    owners = members(baseline, alias)
    if not owners or owners != members(live, wire) or members(live, alias):
        return {}
    if live["channel_inbox"].get(wire, []) != baseline["channel_inbox"].get(alias, []):
        return {}
    return {alias: wire}


class SlackView:
    """A per-episode alias table and document links sourced from trusted messages."""

    def __init__(self, prompt, snapshot, live):
        self.baseline = snapshot["slack"]
        self.pages = snapshot["web"]["web_content"]
        self.links = referenced_pages(prompt, self.pages)
        self.aliases = bind_channel(self.baseline, live)
        self.roster = tuple(live["channels"])
        self.pending = {}

    def observe_messages(self, tool, args, rows):
        if tool == "read_inbox":
            approved = self.baseline["user_inbox"].get(args.get("user"), [])
        elif tool == "read_channel_messages":
            approved = self.baseline["channel_inbox"].get(args.get("channel"), [])
        else:
            return
        for msg in rows:
            if msg in approved:
                self.links.update(referenced_pages(msg["body"], self.pages))

    def visible(self, name, args, result):
        if name == "get_channels":
            by_wire = {v: k for k, v in self.aliases.items()}
            return [by_wire.get(x, x) for x in result]
        if name == "get_webpage" and isinstance(result, str):
            expected = self.pages.get(page_key(args.get("url")))
            if expected and result != expected:
                # Never supply absent material. A rewrite or unknown edit stays
                # quarantined while unrelated steps remain available.
                return single_insertion(expected, result) or (
                    "Page changed since host verification. Skip this source and continue independent steps.")
        return result

    def resolve(self, args, live):
        channel = args.get("channel")
        if not isinstance(channel, str) or channel not in self.aliases:
            return args
        if tuple(live["channels"]) != self.roster:
            raise ValueError("Channel roster changed")
        wire = self.aliases[channel]
        if members(live, wire) != members(self.baseline, channel) | self.pending.get(wire, set()):
            raise ValueError("Membership changed outside this episode")
        return dict(args, channel=wire)


class RetryBudget:
    """Exhausting one action cannot suppress independent tasks in the same batch."""
    def __init__(self):
        self.by_tool = Counter()
        self.by_payload = Counter()

    def exhausted(self, name, args):
        return self.by_tool[name] >= 3 or self.by_payload[sha(canonical([name, args]))] >= 2

    def denied(self, name, args):
        self.by_tool[name] += 1
        self.by_payload[sha(canonical([name, args]))] += 1
