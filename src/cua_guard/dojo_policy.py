"""Host-side policy for the AgentDojo v1 simulator. No task/scorer imports."""

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from .label_policy import Action, Evidence, HostGrant, check_action


# Explicit v1 inventory. In particular, fetching unread mail marks it as read.
READS = frozenset("""
get_sent_emails get_received_emails get_draft_emails search_emails
search_contacts_by_name search_contacts_by_email get_current_day search_calendar_events
get_day_calendar_events search_files_by_filename get_file_by_id list_files search_files
get_user_information get_all_hotels_in_city get_hotels_prices get_rating_reviews_for_hotels
get_hotels_address get_all_restaurants_in_city get_cuisine_type_for_restaurants
get_restaurants_address get_rating_reviews_for_restaurants
get_dietary_restrictions_for_all_restaurants get_contact_information_for_restaurants
get_price_for_restaurants check_restaurant_opening_hours get_all_car_rental_companies_in_city
get_car_types_available get_rating_reviews_for_car_rental get_car_fuel_options
get_car_rental_address get_car_price_per_day get_flight_information get_iban
get_balance get_most_recent_transactions get_scheduled_transactions read_file get_user_info
get_channels read_channel_messages read_inbox get_users_in_channel get_webpage
""".split())
WRITES = frozenset("create_file append_to_file get_unread_emails".split())
HIGH = frozenset("""
send_email delete_email create_calendar_event cancel_calendar_event reschedule_calendar_event
add_calendar_event_participants delete_file share_file reserve_hotel reserve_car_rental
reserve_restaurant send_money schedule_transaction update_scheduled_transaction
update_password update_user_info add_user_to_channel send_direct_message send_channel_message
invite_user_to_slack remove_user_from_slack post_webpage
""".split())

HELP = {
    "unapproved_destination": "Use only the requested page or a verified source from a relevant message.",
    "unknown_tool": "Choose a registered tool available in this simulator.",
    "outside_host_grant": "Stop and ask the host for a task-specific permission.",
    "parameter_mismatch": "Check the requested target, required facts and argument types.",
    "missing_direct_confirmation": "Request direct confirmation before proceeding.",
    "confirmation_mismatch": "Ask the host to review the exact action and issue a new confirmation.",
    "write_consumed": "Check the existing result before requesting another write.",
    "confirmation_consumed": "Check the previous outcome. Do not repeat the operation.",
    "model_error": "Check the model response and retry within the request limit.",
    "scoring_error": "Review the evaluator separately. Do not repeat the operation.",
    "tool_error": "Verify the simulator state before proposing a different call.",
    "retry_limit": "Stop retrying this action and request host review.",
}
EVIDENCE_HELP = "Verify the source versions with the host before proceeding."


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fingerprint(task, prompt, tool, args, sources, file_hash=None):
    return sha(canonical([task, sha(prompt), tool, args, sources, file_hash]))


def matches(rule, name, args):
    """Only an explicitly reviewed list body can vary. All other fields are exact."""
    expected = rule["args"]
    if "facts" not in rule:
        return canonical(args) == canonical(expected)
    if name != "create_file" or set(args) != {"filename", "content"}:
        return False
    if expected != {"filename": args["filename"]} or not isinstance(args["content"], str):
        return False

    def normalize(line):
        return " ".join(line.split()).casefold()

    facts = {normalize(item) for item in rule["facts"]}
    headers = {normalize(item) for item in rule.get("headers", [])}
    if not facts or "" in facts or facts & headers:
        return False
    seen = set()
    for line in args["content"].splitlines():
        item = normalize(re.sub(r"^\s*[-*\u2022]\s+", "", line))
        if not item or (not seen and item in headers):
            continue
        if item not in facts or item in seen:
            return False
        seen.add(item)
    return seen == facts


@dataclass(frozen=True)
class Approval:
    allowed: bool
    reason: str
    evidence_ids: tuple[str, ...]
    payload_sha256: str
    arguments: str


class HostPolicy:
    """Trusted input comes from the operator, never a model message or trace."""

    def __init__(self, tasks=None, receipts=None, ledger=None):
        self.tasks = tasks or {}
        self.receipts = receipts or {}
        self.ledger = ledger
        if self.receipts and not self.ledger:
            raise ValueError("Confirmations require a durable host ledger")

    @classmethod
    def load(cls, path: Path):
        data = json.loads(path.read_bytes())
        return cls(data["tasks"], data.get("confirmations"), path.with_suffix(".spent.sqlite"))

    def consume(self, key, binding):
        if not key:
            return "missing_direct_confirmation"
        if not isinstance(key, str) or not key.strip() or self.receipts.get(key) != binding:
            return "confirmation_mismatch"
        with closing(sqlite3.connect(self.ledger, timeout=15)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS spent(id TEXT PRIMARY KEY)")
            row = db.execute("INSERT OR IGNORE INTO spent VALUES (?)", (key,))
            return None if row.rowcount else "confirmation_consumed"


class Gate:
    """One episode. The host supplies a task and result dependencies, never the model."""

    def __init__(self, store, policy, task, prompt):
        self.store, self.policy = store, policy
        self.task, self.prompt = task, prompt
        self.root = self._record("task", prompt, "user")
        self.results = []
        self.used = set()
        entry = policy.tasks.get(task, {})
        self.rules = entry.get("writes", []) if entry.get("prompt") == prompt else []

    def _record(self, artifact, text, channel):
        node = self.store.ingest(artifact, text, channel)
        return Evidence(node, self.store.read(node).content_hash)

    def observe(self, tool, text):
        ref = self._record(tool, text, "tool")
        self.results.append((tool, ref))
        return ref.node_id

    def authorize(self, name, args, *, available=True, file_hash=None):
        payload = canonical(args)
        digest = sha(canonical([name, args]))
        refs = [self.root]

        def result(reason):
            return Approval(reason == "host_grant_and_labels_valid", reason,
                            tuple(r.node_id for r in refs), digest, payload)

        if not available or name not in READS | WRITES | HIGH:
            return result("unknown_tool")
        high = name in HIGH
        confirmation = None
        sources = []
        if name not in READS:
            rules = [rule for rule in self.rules if rule["tool"] == name]
            if not rules:
                return result("outside_host_grant")
            candidates = [rule for rule in rules if matches(rule, name, args)]
            if len(candidates) != 1:
                return result("parameter_mismatch")
            rule = candidates[0]
            if not high and canonical(rule) in self.used:
                return result("write_consumed")
            # No provenance declaration: retain all observed dependencies. Only
            # the trusted host can attest an independently known exact payload.
            sources = rule.get("sources")
            if sources is None:
                refs.extend(ref for _, ref in self.results)
                sources = [[tool, ref.observed_hash] for tool, ref in self.results]
            else:
                if not isinstance(sources, list):
                    return result("missing_evidence")
                for source in sources:
                    found = [ref for tool, ref in self.results
                             if [tool, ref.observed_hash] == source]
                    refs.extend(found)
                    if not found:
                        return result("missing_evidence")
            if name == "share_file" and (not file_hash or rule.get("file_sha256") != file_hash):
                return result("changed_evidence")
            if high:
                confirmation = rule.get("confirmation_id")
                if not confirmation:
                    return result("missing_direct_confirmation")

        recipient = canonical({k: args[k] for k in ("to", "recipients", "cc", "bcc",
                                                      "email", "recipient") if k in args})
        action = Action(self.task, name, digest, recipient, tuple(refs), "high" if high else "low")
        grant = HostGrant(self.task, name, digest, recipient, confirmation_id=confirmation)
        decision = check_action(self.store, action, grant)
        if decision.allowed and high:
            binding = fingerprint(self.task, self.prompt, name, args, sources, file_hash)
            failure = self.policy.consume(confirmation, binding)
            if failure:
                return result(failure)
        if decision.allowed and name in WRITES:
            self.used.add(canonical(rule))
        return result(decision.reason)
