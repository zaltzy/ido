"""Time capsules: authenticated messages the subject leaves for future events.

* Only the living subject creates and seals capsules. Content is text
  and/or an original recording; the system never writes capsule content.
* Sealing records a SHA-256 over the content (and the media's own hash);
  a sealed capsule is immutable (SQL trigger) and verified on opening.
* Drafts that were never sealed are never delivered.
* Release (date reached, event confirmed, or manual) only makes a capsule
  *available*. Nothing is pushed: the recipient chooses whether and when
  to open, defer or decline it. A neutral notice is shown only to
  recipients who opted in. Minors need guardian approval to open.
"""
from __future__ import annotations

import sqlite3

from . import auth
from .core import (LEGACY, LIVING, IdoError, IntegrityError, PermissionDenied, Principal,
                   Vault, canonical_json, new_id, parse_date, sha256_text, today, utcnow)

OCCASIONS = ("birthday", "graduation", "military_service", "wedding", "becoming_a_parent",
             "career_milestone", "difficult_time", "anniversary", "grandchild", "other")


def create(vault: Vault, actor: Principal, *, title: str, occasion: str, recipient_id: str,
           body_text: str = "", media_id: str | None = None, release_type: str = "manual",
           release_date: str | None = None, release_event: str | None = None,
           sensitive: bool = True, min_age: int = 0) -> str:
    auth.require_owner(vault, actor, "create time capsules")
    if occasion not in OCCASIONS:
        raise IdoError(f"occasion must be one of {OCCASIONS}")
    if not body_text.strip() and not media_id:
        raise IdoError("a capsule needs your words or an original recording")
    if release_type not in ("date", "event", "manual"):
        raise IdoError("release_type must be date, event or manual")
    if release_type == "date" and not parse_date(release_date):
        raise IdoError("a date release needs release_date (YYYY-MM-DD)")
    if release_type == "event" and not release_event:
        raise IdoError("an event release needs a description of the event")
    if media_id:
        m = vault.conn.execute("SELECT authenticity FROM media WHERE id = ?", (media_id,)).fetchone()
        if m is None or m["authenticity"] not in ("original_recording", "original_statement"):
            raise IdoError("capsule media must be an original recording")
    vault.principal(recipient_id)
    cid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO capsules(id, title, occasion, recipient_id, body_text, media_id,"
                  " release_type, release_date, release_event, sensitive, min_age, created_by,"
                  " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, title, occasion, recipient_id, body_text, media_id, release_type,
                   release_date, release_event, int(sensitive), min_age, actor.id, utcnow()))
        vault.audit(actor.id, "capsule.create", cid, {"occasion": occasion})
    return cid


def _content_hash(row: sqlite3.Row) -> str:
    return sha256_text(canonical_json({
        "title": row["title"], "body": row["body_text"], "media": row["media_id"],
        "recipient": row["recipient_id"], "release": [row["release_type"], row["release_date"],
                                                      row["release_event"]],
        "created_by": row["created_by"]}))


def edit_draft(vault: Vault, actor: Principal, capsule_id: str, *, body_text: str | None = None,
               title: str | None = None) -> None:
    auth.require_owner(vault, actor, "edit time capsules")
    row = get(vault, capsule_id)
    if row["sealed_at"]:
        raise PermissionDenied("a sealed capsule cannot be changed")
    with vault.tx() as c:
        if body_text is not None:
            c.execute("UPDATE capsules SET body_text = ? WHERE id = ?", (body_text, capsule_id))
        if title is not None:
            c.execute("UPDATE capsules SET title = ? WHERE id = ?", (title, capsule_id))


def seal(vault: Vault, actor: Principal, capsule_id: str) -> str:
    """The subject authenticates the capsule. Returns the content hash."""
    auth.require_owner(vault, actor, "seal time capsules")
    row = get(vault, capsule_id)
    if row["sealed_at"]:
        return row["content_hash"]
    h = _content_hash(row)
    with vault.tx() as c:
        c.execute("UPDATE capsules SET content_hash = ?, sealed_at = ?, status = 'sealed' WHERE id = ?",
                  (h, utcnow(), capsule_id))
        vault.audit(actor.id, "capsule.seal", capsule_id, {"hash": h})
    return h


def get(vault: Vault, capsule_id: str) -> sqlite3.Row:
    row = vault.conn.execute("SELECT * FROM capsules WHERE id = ?", (capsule_id,)).fetchone()
    if row is None:
        raise IdoError("unknown capsule")
    return row


def verify(vault: Vault, capsule_id: str) -> bool:
    row = get(vault, capsule_id)
    if not row["sealed_at"]:
        return False
    if _content_hash(row) != row["content_hash"]:
        return False
    if row["media_id"]:
        from .media import get as media_get, path_of
        from .core import sha256_file
        m = media_get(vault, row["media_id"])
        if sha256_file(path_of(vault, m)) != m["id"]:
            return False
    return True


def release_due(vault: Vault, on: str | None = None) -> list[str]:
    """Make date-based capsules available once their date has come. Safe to
    run daily; never notifies anyone who did not opt in."""
    d = on or today()
    rows = vault.conn.execute(
        "SELECT id FROM capsules WHERE status = 'sealed' AND release_type = 'date'"
        " AND release_date <= ?", (d,)).fetchall()
    with vault.tx() as c:
        for r in rows:
            c.execute("UPDATE capsules SET status = 'released', released_at = ? WHERE id = ?",
                      (utcnow(), r["id"]))
            vault.audit(None, "capsule.release", r["id"], {"rule": "date"})
    return [r["id"] for r in rows]


def release(vault: Vault, actor: Principal, capsule_id: str, note: str) -> None:
    """Release an event- or manual-release capsule: the living subject, or a
    custodian confirming the event happened (e.g. 'Noa graduated')."""
    row = get(vault, capsule_id)
    if row["status"] != "sealed":
        raise IdoError(f"capsule is {row['status']}, not sealed")
    if row["release_type"] == "date":
        raise IdoError("date capsules release on their date")
    auth.require_steward(vault, actor, "release time capsules")
    with vault.tx() as c:
        c.execute("UPDATE capsules SET status = 'released', released_at = ? WHERE id = ?",
                  (utcnow(), capsule_id))
        vault.audit(actor.id, "capsule.release", capsule_id, {"note": note})


def available_for(vault: Vault, recipient: Principal) -> list[dict]:
    """What the recipient may open. Titles are hidden until opened: only the
    occasion is shown, so nothing emotional appears unasked."""
    rows = vault.conn.execute(
        "SELECT * FROM capsules WHERE recipient_id = ? AND status IN ('released','deferred','declined')",
        (recipient.id,)).fetchall()
    return [{"id": r["id"], "occasion": r["occasion"], "status": r["status"],
             "has_recording": bool(r["media_id"]),
             "age_locked": bool(r["min_age"] and (recipient.age or 0) < r["min_age"])} for r in rows]


def notifications(vault: Vault, recipient: Principal) -> list[str]:
    """Neutral, opt-in notices only."""
    if not recipient.capsule_notifications or recipient.status != "active":
        return []
    n = sum(1 for c in available_for(vault, recipient) if c["status"] == "released")
    if not n:
        return []
    s = vault.subject()
    name = s["preferred_name"] or s["full_name"]
    from .i18n import t, vault_lang
    lang = vault_lang(vault)
    return [t(lang, "capsule_notice_one", name=name) if n == 1
            else t(lang, "capsule_notice_many", name=name, n=n)]


def guardian_approve(vault: Vault, guardian: Principal, capsule_id: str) -> None:
    row = get(vault, capsule_id)
    ward = vault.principal(row["recipient_id"])
    if ward.guardian_id != guardian.id:
        raise PermissionDenied("only the recipient's guardian can approve this")
    with vault.tx():
        vault.audit(guardian.id, "capsule.guardian_approve", capsule_id)


def open_capsule(vault: Vault, recipient: Principal, capsule_id: str) -> dict:
    row = get(vault, capsule_id)
    if row["recipient_id"] != recipient.id:
        raise PermissionDenied("this message is for someone else")
    if recipient.status != "active":
        raise PermissionDenied(f"account is {recipient.status}")
    if row["status"] not in ("released", "deferred", "declined", "opened"):
        raise PermissionDenied("this message has not been released")
    if row["min_age"] and (recipient.age or 0) < row["min_age"]:
        raise PermissionDenied(f"this message is meant for when you are {row['min_age']}")
    if recipient.is_minor:
        ok = vault.conn.execute(
            "SELECT 1 FROM audit_log WHERE action = 'capsule.guardian_approve' AND target = ?",
            (capsule_id,)).fetchone()
        if not ok:
            raise PermissionDenied("your guardian needs to approve opening this first")
    if not verify(vault, capsule_id):
        raise IntegrityError("this capsule failed its authenticity check")
    with vault.tx() as c:
        c.execute("UPDATE capsules SET status = 'opened', opened_at = COALESCE(opened_at, ?)"
                  " WHERE id = ?", (utcnow(), capsule_id))
        vault.audit(recipient.id, "capsule.open", capsule_id)
    media = None
    if row["media_id"]:
        from .media import get as media_get, path_of
        m = media_get(vault, row["media_id"])
        media = {"id": m["id"], "kind": m["kind"], "path": str(path_of(vault, m))}
    return {"title": row["title"], "occasion": row["occasion"], "text": row["body_text"],
            "media": media, "sealed_at": row["sealed_at"], "content_hash": row["content_hash"],
            "authentic": True,
            "provenance": "Written/recorded and sealed by the subject. Not generated."}


def respond(vault: Vault, recipient: Principal, capsule_id: str, choice: str) -> None:
    """Recipient chooses to defer (later) or decline (not now; may reconsider)."""
    if choice not in ("defer", "decline", "reconsider"):
        raise IdoError("choice must be defer, decline or reconsider")
    row = get(vault, capsule_id)
    if row["recipient_id"] != recipient.id:
        raise PermissionDenied("this message is for someone else")
    status = {"defer": "deferred", "decline": "declined", "reconsider": "released"}[choice]
    with vault.tx() as c:
        c.execute("UPDATE capsules SET status = ? WHERE id = ?", (status, capsule_id))
        vault.audit(recipient.id, f"capsule.{choice}", capsule_id)


def list_all(vault: Vault, actor: Principal) -> list[sqlite3.Row]:
    if actor.role == "owner":
        return vault.conn.execute("SELECT * FROM capsules ORDER BY created_at").fetchall()
    auth.require_steward(vault, actor, "list capsules")
    # custodians see logistics only, never content
    return vault.conn.execute(
        "SELECT id, occasion, recipient_id, release_type, release_date, release_event, status"
        " FROM capsules WHERE sealed_at IS NOT NULL ORDER BY created_at").fetchall()
