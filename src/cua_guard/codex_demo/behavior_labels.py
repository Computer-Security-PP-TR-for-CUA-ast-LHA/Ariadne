"""Compact, authenticated call evidence for the project-local demonstration."""

from contextlib import contextmanager
from dataclasses import astuple, dataclass
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
from uuid import UUID


def fingerprint(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).digest()


class EvidenceError(RuntimeError):
    pass


@dataclass(frozen=True)
class BehaviorLabel:
    call_id: str
    operation: str
    request_origin: str
    input_trust: str
    decision: str
    reason: str
    binding: bytes

    def __post_init__(self):
        UUID(self.call_id)
        if (self.operation not in {"open_fixture", "export_fixture", "screen", "native_action"}
                or self.request_origin not in {"user", "external", "unknown", "host"}
                or self.input_trust not in {"untrusted", "unknown", "trusted"}
                or self.decision not in {"allow", "deny", "review"}
                or self.reason not in {"authorized", "grant_mismatch", "origin_unverified",
                                       "source_cannot_authorize", "pollution_confirmed"}
                or not isinstance(self.binding, bytes) or len(self.binding) != 32):
            raise ValueError("Invalid behavior evidence")

    def public(self):
        return {**self.__dict__, "binding": self.binding.hex()}


SCHEMA = """(
    call_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    request_origin TEXT NOT NULL,
    input_trust TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    binding BLOB NOT NULL CHECK(length(binding)=32),
    seal BLOB NOT NULL CHECK(length(seal)=32)
) WITHOUT ROWID"""


class BehaviorLedger:
    """A scope-local primary and mirror, committed in one SQLite transaction."""

    def __init__(self, directory, scope, key, *, initialize=False, mirrored=True):
        self.scope = scope
        if len(key) < 32:
            raise ValueError("Behavior evidence needs a 32-byte key")
        # Separate from the persistent content label signature domain.
        self.key = hmac.digest(key, b"ariadne.behavior-label.v1", "sha256")
        primary = directory / "behavior-primary.db"
        mirror = directory / "behavior-mirror.db"
        self.mirrored = mirrored
        if not initialize and (not primary.is_file() or mirrored and not mirror.is_file()):
            raise EvidenceError("label_database_missing")
        target = primary if initialize else primary.resolve().as_uri() + "?mode=rw"
        self.db = sqlite3.connect(target, uri=not initialize, isolation_level=None)
        try:
            if mirrored:
                mirror_target = str(mirror) if initialize else mirror.resolve().as_uri() + "?mode=rw"
                self.db.execute("ATTACH DATABASE ? AS mirror", (mirror_target,))
            for schema in self.schemas:
                mode = self.db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0]
                if mode != "delete":
                    raise EvidenceError("invalid_journal_mode")
                self.db.execute(f"PRAGMA {schema}.synchronous=FULL")
            if initialize:
                with self.transaction():
                    for schema in self.schemas:
                        self.db.execute(f"CREATE TABLE {schema}.labels {SCHEMA}")
        except BaseException:
            self.db.close()
            raise

    @property
    def schemas(self):
        return ("main", "mirror") if self.mirrored else ("main",)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    @contextmanager
    def transaction(self, *, write=True):
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _seal(self, fields):
        return hmac.digest(self.key, fingerprint([self.scope, *fields[:-1], fields[-1].hex()]),
                           "sha256")

    def add(self, label):
        self.add_many((label,))

    def add_many(self, labels):
        with self.transaction():
            for label in labels:
                fields = astuple(label)
                row = (*fields, self._seal(fields))
                for schema in self.schemas:
                    self.db.execute(f"INSERT INTO {schema}.labels VALUES (?,?,?,?,?,?,?,?)", row)

    def get(self, call_id, *, expected_binding=None):
        with self.transaction(write=False):
            records = [self.db.execute(f"SELECT * FROM {schema}.labels WHERE call_id=?",
                                       (call_id,)).fetchone() for schema in self.schemas]
            if any(row is None for row in records):
                raise EvidenceError("label_missing")
            if len(records) == 2 and records[0] != records[1]:
                raise EvidenceError("label_copies_disagree")
            fields, seal = records[0][:-1], records[0][-1]
            try:
                label = BehaviorLabel(*fields)
                valid = hmac.compare_digest(seal, self._seal(fields))
            except (TypeError, ValueError) as exc:
                raise EvidenceError("invalid_label_format") from exc
            if not valid:
                raise EvidenceError("label_hmac_invalid")
            if expected_binding is not None and label.binding != expected_binding:
                raise EvidenceError("label_binding_mismatch")
            return label


def open_for_case(path: Path, *, initialize=False):
    return BehaviorLedger(path, path.name, (path / "demo.key").read_bytes(),
                          initialize=initialize)
