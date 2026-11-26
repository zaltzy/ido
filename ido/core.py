"""Core vault primitives: storage, IDs, time, canonical JSON, audit chain.

The vault is a directory:

    <vault>/
        ido.sqlite       SQLite database (schema: ido/schema.sql)
        media/           content-addressed original media (never modified)
        config.json      local configuration (inference backend, etc.)

Everything here uses only the Python standard library so the vault can be
read on any machine with Python 3.11+ for decades to come.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import secrets
import sqlite3
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 2
FORMAT = "ido-vault"

LIVING = "living"
LEGACY = "legacy"

AUTHENTICITY = (
    "original_statement",       # words the subject actually wrote or said, verbatim
    "original_recording",       # original audio / video / photo
    "documented_memory",        # a historical memory with a documented source
    "third_party_account",      # someone else's recollection, attributed
    "generated_interpretation", # AI output; never stored in the life layer
)
VISIBILITY = ("private", "family", "specific", "never_disclose")


class IdoError(Exception):
    """Base error."""


class PermissionDenied(IdoError):
    """The acting principal may not perform this operation."""


class ModeError(IdoError):
    """Operation not allowed in the vault's current lifecycle mode."""


class IntegrityError(IdoError):
    """Stored data failed an integrity check."""


def new_id() -> str:
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    return "".join(secrets.choice(alphabet) for _ in range(26))


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return _dt.date.today().isoformat()


def parse_date(value: str | None) -> _dt.date | None:
    if not value:
        return None
    value = value.strip()
    for fmt, size in (("%Y-%m-%d", 10), ("%Y-%m", 7), ("%Y", 4)):
        try:
            return _dt.datetime.strptime(value[:size], fmt).date()
        except ValueError:
            continue
    return None


def age_on(birth: str | None, on: str | None = None) -> int | None:
    b = parse_date(birth)
    if b is None:
        return None
    d = parse_date(on) if on else _dt.date.today()
    if d is None:
        return None
    return d.year - b.year - ((d.month, d.day) < (b.month, b.day))


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jl(value: str | None) -> Any:
    """Load a JSON column."""
    return json.loads(value) if value else []


def schema_sql() -> str:
    return resources.files("ido").joinpath("schema.sql").read_text(encoding="utf-8")


@dataclass
class Principal:
    id: str
    display_name: str
    role: str
    person_id: str | None
    birth_date: str | None
    guardian_id: str | None
    status: str
    modalities: list[str]
    capsule_notifications: bool

    @property
    def age(self) -> int | None:
        return age_on(self.birth_date)

    @property
    def is_minor(self) -> bool:
        a = self.age
        return a is not None and a < 18

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Principal":
        return cls(
            id=row["id"], display_name=row["display_name"], role=row["role"],
            person_id=row["person_id"], birth_date=row["birth_date"],
            guardian_id=row["guardian_id"], status=row["status"],
            modalities=jl(row["modalities"]),
            capsule_notifications=bool(row["capsule_notifications"]),
        )


class Vault:
    """An opened identity vault."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.db_path = self.path / "ido.sqlite"
        self.media_dir = self.path / "media"
        if not self.db_path.exists():
            raise IdoError(f"no vault at {self.path} (run `ido init`)")
        self.conn = self._connect(self.db_path)
        self._migrate()

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _connect(db_path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, isolation_level=None,  # explicit transactions
                               check_same_thread=False)  # web server: one request at a time
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA secure_delete = ON")  # privacy deletions overwrite old bytes
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    @classmethod
    def create(cls, path: Path | str, full_name: str, birth_date: str | None,
               owner_passphrase: str, preferred_name: str | None = None,
               language: str = "en") -> "Vault":
        from . import auth  # local import to avoid a cycle

        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        db_path = p / "ido.sqlite"
        if db_path.exists():
            raise IdoError(f"a vault already exists at {p}")
        (p / "media").mkdir(exist_ok=True)
        conn = cls._connect(db_path)
        conn.executescript(schema_sql())
        now = utcnow()
        with _tx(conn):
            for k, v in (("schema_version", str(SCHEMA_VERSION)), ("format", FORMAT),
                         ("created_at", now), ("mode", LIVING)):
                conn.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (k, v))
            conn.execute(
                "INSERT INTO subject(id, full_name, preferred_name, birth_date, created_at)"
                " VALUES (?,?,?,?,?)",
                (new_id(), full_name, preferred_name, birth_date, now))
            conn.execute(
                "INSERT INTO principals(id, display_name, role, birth_date, passphrase_hash,"
                " modalities, created_at) VALUES (?,?,?,?,?,?,?)",
                (new_id(), full_name, "owner", birth_date, auth.hash_passphrase(owner_passphrase),
                 json.dumps(["text", "voice", "original_recordings", "photos", "avatar"]), now))
        conn.close()
        default_config = {
            "inference": {"backend": "none", "model": "", "host": "http://127.0.0.1:11434"},
            "legacy": {"waiting_period_days": 30},
            "language": language if language in ("en", "he") else "en",
        }
        (p / "config.json").write_text(json.dumps(default_config, indent=2) + "\n", encoding="utf-8")
        v = cls(p)
        v.audit(v.owner().id, "vault.create", "", {"subject": full_name})
        return v

    def _migrate(self) -> None:
        # Idempotent: schema uses IF NOT EXISTS. Versioned steps follow.
        self.conn.executescript(schema_sql())
        ver = int(self.meta("schema_version") or 0)
        if ver > SCHEMA_VERSION:
            raise IdoError(f"vault schema {ver} is newer than this software ({SCHEMA_VERSION})")
        if ver < 2:
            # v1 -> v2: word index replaced by a trigram (substring) index for Hebrew.
            with _tx(self.conn):
                self.conn.execute("DROP TABLE IF EXISTS memory_fts")
                self.conn.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(memory_id UNINDEXED,"
                                  " title, body, themes, tokenize = 'trigram')")
                for r in self.conn.execute("SELECT id, title, body, themes FROM memories"
                                           " WHERE deleted_at IS NULL").fetchall():
                    self.conn.execute("INSERT INTO memory_fts(memory_id, title, body, themes)"
                                      " VALUES (?,?,?,?)",
                                      (r["id"], r["title"], r["body"], " ".join(jl(r["themes"]))))
                self.set_meta("schema_version", "2")

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ meta
    def meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))

    @property
    def mode(self) -> str:
        return self.meta("mode") or LIVING

    def require_mode(self, mode: str, what: str) -> None:
        if self.mode != mode:
            raise ModeError(f"{what} is only allowed in {mode} mode (vault is in {self.mode} mode)")

    def config(self) -> dict:
        f = self.path / "config.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}

    def save_config(self, cfg: dict) -> None:
        (self.path / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ subject / principals
    def subject(self) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM subject LIMIT 1").fetchone()

    def owner(self) -> Principal:
        row = self.conn.execute("SELECT * FROM principals WHERE role = 'owner'").fetchone()
        return Principal.from_row(row)

    def principal(self, ref: str) -> Principal:
        row = self.conn.execute(
            "SELECT * FROM principals WHERE id = ? OR lower(display_name) = lower(?)", (ref, ref)
        ).fetchone()
        if row is None:
            raise IdoError(f"unknown principal: {ref}")
        return Principal.from_row(row)

    # ------------------------------------------------------------------ transactions
    @contextlib.contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with _tx(self.conn):
            yield self.conn

    @contextlib.contextmanager
    def authorized_mutation(self, target: str, target_id: str, reason: str) -> Iterator[None]:
        """Temporarily lift an immutability trigger for one row, inside the
        current transaction. Callers must already have checked authority and
        must audit the change."""
        self.conn.execute(
            "INSERT INTO mutation_authorization(target, target_id, reason) VALUES (?,?,?)",
            (target, target_id, reason))
        try:
            yield
        finally:
            self.conn.execute(
                "DELETE FROM mutation_authorization WHERE target = ? AND target_id = ?",
                (target, target_id))

    def scrub(self) -> None:
        """After a privacy deletion: merge the full-text index, checkpoint and
        truncate the write-ahead log, and rewrite the database so deleted
        text no longer exists anywhere on disk."""
        self.conn.execute("INSERT INTO memory_fts(memory_fts) VALUES ('optimize')")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # ------------------------------------------------------------------ audit
    def audit(self, principal_id: str | None, action: str, target: str = "",
              details: dict | None = None) -> None:
        last = self.conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else "0" * 64
        at = utcnow()
        d = canonical_json(details or {})
        h = sha256_text(canonical_json([prev, at, principal_id, action, target, d]))
        self.conn.execute(
            "INSERT INTO audit_log(at, principal_id, action, target, details, prev_hash, hash)"
            " VALUES (?,?,?,?,?,?,?)", (at, principal_id, action, target, d, prev, h))

    def verify_audit_chain(self) -> bool:
        prev = "0" * 64
        for r in self.conn.execute("SELECT * FROM audit_log ORDER BY seq"):
            h = sha256_text(canonical_json(
                [prev, r["at"], r["principal_id"], r["action"], r["target"], r["details"]]))
            if r["prev_hash"] != prev or r["hash"] != h:
                return False
            prev = h
        return True


@contextlib.contextmanager
def _tx(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        # nested: use a savepoint
        name = "sp_" + secrets.token_hex(4)
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
