"""Principals, authentication and access control.

Access is deny-by-default. The rules (also in ARCHITECTURE.md §Access):

* ``never_disclose`` content is shown to nobody but the living owner.
* ``private`` content is owner-only.
* ``specific`` content requires an explicit grant.
* ``family`` content is visible to active family members, guardians and
  custodians who meet the item's ``min_age``.
* Posthumous memories contributed by a family member belong to that
  member: only they see them unless they chose ``family`` visibility.
* Paused, disabled, discontinued and locked principals see nothing.
* In legacy mode the owner account is locked; no one can act as the subject.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any, Mapping

from .core import (LEGACY, LIVING, IdoError, ModeError, PermissionDenied, Principal,
                   Vault, new_id, utcnow)

_N, _R, _P = 2 ** 15, 8, 1
ROLES = ("owner", "custodian", "backup_custodian", "family", "guardian")
MODALITIES = ("text", "voice", "original_recordings", "photos", "avatar")
STEWARDS = ("custodian", "backup_custodian")


def hash_passphrase(passphrase: str) -> str:
    if len(passphrase) < 8:
        raise IdoError("passphrase must be at least 8 characters")
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(passphrase.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=2 ** 26)
    return "scrypt${}${}${}${}${}".format(_N, _R, _P, base64.b64encode(salt).decode(),
                                          base64.b64encode(h).decode())


def verify_passphrase(stored: str | None, passphrase: str) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(passphrase.encode(), salt=base64.b64decode(salt), n=int(n),
                              r=int(r), p=int(p), maxmem=2 ** 26)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calc, base64.b64decode(h))


def authenticate(vault: Vault, ref: str, passphrase: str) -> Principal:
    row = vault.conn.execute(
        "SELECT * FROM principals WHERE id = ? OR lower(display_name) = lower(?)", (ref, ref)
    ).fetchone()
    if row is None or not verify_passphrase(row["passphrase_hash"], passphrase):
        vault.audit(None, "auth.failed", ref)
        raise PermissionDenied("authentication failed")
    p = Principal.from_row(row)
    if p.status in ("locked", "discontinued"):
        raise PermissionDenied(f"account is {p.status}")
    if p.role == "owner" and vault.mode == LEGACY:
        raise PermissionDenied("the subject's account is locked in legacy mode")
    return p


# ---------------------------------------------------------------------- authority checks
def require_owner(vault: Vault, actor: Principal, what: str) -> None:
    if actor.role != "owner":
        raise PermissionDenied(f"only the subject may {what}")
    if vault.mode != LIVING:
        raise ModeError(f"{what} is not possible in legacy mode")


def require_steward(vault: Vault, actor: Principal, what: str) -> None:
    """Owner while living; custodians after legacy activation."""
    if vault.mode == LIVING and actor.role == "owner":
        return
    if actor.role in STEWARDS and actor.status == "active":
        return
    raise PermissionDenied(f"only the subject or a designated custodian may {what}")


# ---------------------------------------------------------------------- principal management
def add_principal(vault: Vault, actor: Principal, display_name: str, role: str,
                  passphrase: str | None = None, person_id: str | None = None,
                  birth_date: str | None = None, guardian_id: str | None = None,
                  modalities: list[str] | None = None) -> Principal:
    if role not in ROLES or role == "owner":
        raise IdoError(f"invalid role: {role}")
    if role in STEWARDS:
        # Only the living subject designates custodians.
        require_owner(vault, actor, "designate custodians")
    else:
        require_steward(vault, actor, "add family members")
    pid = new_id()
    tmp = Principal(pid, display_name, role, person_id, birth_date, guardian_id, "active", [], False)
    if tmp.is_minor and not guardian_id:
        raise IdoError("a minor requires a guardian")
    if guardian_id:
        g = vault.principal(guardian_id)
        if g.role not in ("guardian", "custodian", "backup_custodian", "family", "owner"):
            raise IdoError("invalid guardian")
    mods = modalities or ["text", "original_recordings", "photos"]
    bad = set(mods) - set(MODALITIES)
    if bad:
        raise IdoError(f"unknown modalities: {sorted(bad)}")
    with vault.tx() as c:
        c.execute(
            "INSERT INTO principals(id, display_name, role, person_id, birth_date, guardian_id,"
            " modalities, passphrase_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, display_name, role, person_id, birth_date, guardian_id, json.dumps(mods),
             hash_passphrase(passphrase) if passphrase else None, utcnow()))
        vault.audit(actor.id, "principal.add", pid, {"role": role, "name": display_name})
    return vault.principal(pid)


def set_status(vault: Vault, actor: Principal, target_id: str, status: str,
               erase_my_data: bool = False) -> Principal:
    """Family members control their own participation: pause, disable or
    permanently discontinue. Guardians may pause/disable a minor ward.
    Stewards may disable accounts. Nothing ever nudges anyone to return."""
    if status not in ("active", "paused", "disabled", "discontinued"):
        raise IdoError(f"invalid status: {status}")
    target = vault.principal(target_id)
    if target.role == "owner":
        raise PermissionDenied("the subject's account status is governed by the estate process")
    is_self = actor.id == target.id
    is_guardian = target.guardian_id == actor.id
    if target.status == "discontinued":
        raise PermissionDenied("this account was permanently discontinued")
    if not (is_self or is_guardian):
        require_steward(vault, actor, "change another person's account")
    if status == "active" and is_self and target.is_minor and target.status != "active":
        # A guardian's restriction cannot be lifted by the minor alone.
        last = vault.conn.execute(
            "SELECT principal_id FROM audit_log WHERE action = 'principal.status' AND target = ?"
            " ORDER BY seq DESC LIMIT 1", (target.id,)).fetchone()
        if last and last["principal_id"] != target.id:
            raise PermissionDenied("your guardian set this; ask them to change it")
    with vault.tx() as c:
        c.execute("UPDATE principals SET status = ? WHERE id = ?", (status, target.id))
        if status == "discontinued" and erase_my_data:
            erase_principal_data(vault, target.id)
        vault.audit(actor.id, "principal.status", target.id,
                    {"status": status, "erased": bool(erase_my_data)})
    if status == "discontinued" and erase_my_data:
        vault.scrub()
    return vault.principal(target.id)


def erase_principal_data(vault: Vault, principal_id: str) -> None:
    """Remove a family member's own conversations and contributions."""
    c = vault.conn
    conv_ids = [r["id"] for r in c.execute(
        "SELECT id FROM conversations WHERE principal_id = ?", (principal_id,))]
    for cid in conv_ids:
        c.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
    c.execute("DELETE FROM conversations WHERE principal_id = ?", (principal_id,))
    for r in c.execute("SELECT id FROM memories WHERE layer = 'posthumous' AND owner_principal = ?",
                       (principal_id,)).fetchall():
        c.execute("DELETE FROM memory_fts WHERE memory_id = ?", (r["id"],))
        c.execute("DELETE FROM memory_people WHERE memory_id = ?", (r["id"],))
        c.execute("DELETE FROM grants WHERE item_type = 'memory' AND item_id = ?", (r["id"],))
        c.execute("DELETE FROM memories WHERE id = ?", (r["id"],))
    c.execute("DELETE FROM feedback WHERE principal_id = ?", (principal_id,))


def set_modalities(vault: Vault, actor: Principal, target_id: str, modalities: list[str]) -> None:
    """Each family member chooses text, voice, original recordings, photos
    and/or avatar. For minors only the guardian (or a steward) decides."""
    target = vault.principal(target_id)
    bad = set(modalities) - set(MODALITIES)
    if bad:
        raise IdoError(f"unknown modalities: {sorted(bad)}")
    if target.is_minor:
        if actor.id != target.guardian_id:
            require_steward(vault, actor, "change a minor's settings")
    elif actor.id != target.id:
        require_steward(vault, actor, "change another person's settings")
    with vault.tx() as c:
        c.execute("UPDATE principals SET modalities = ? WHERE id = ?",
                  (json.dumps(sorted(set(modalities))), target.id))
        vault.audit(actor.id, "principal.modalities", target.id, {"modalities": modalities})


def set_capsule_notifications(vault: Vault, actor: Principal, enabled: bool) -> None:
    with vault.tx() as c:
        c.execute("UPDATE principals SET capsule_notifications = ? WHERE id = ?",
                  (int(enabled), actor.id))
        vault.audit(actor.id, "principal.capsule_notifications", actor.id, {"enabled": enabled})


def grant(vault: Vault, actor: Principal, item_type: str, item_id: str, principal_id: str) -> None:
    require_owner(vault, actor, "grant access to specific items")
    with vault.tx() as c:
        c.execute("INSERT OR IGNORE INTO grants(item_type, item_id, principal_id) VALUES (?,?,?)",
                  (item_type, item_id, principal_id))
        vault.audit(actor.id, "grant", f"{item_type}:{item_id}", {"principal": principal_id})


# ---------------------------------------------------------------------- visibility
def can_view(vault: Vault, viewer: Principal, item_type: str, item: Mapping[str, Any]) -> bool:
    keys = item.keys()
    if "deleted_at" in keys and item["deleted_at"]:
        return False
    if viewer.status != "active":
        return False
    if viewer.role == "owner":
        return vault.mode == LIVING
    vis = item["visibility"]
    if vis in ("never_disclose", "private"):
        return False
    if "layer" in keys and item["layer"] == "posthumous":
        if item["owner_principal"] == viewer.id:
            return True
        if vis != "family":
            return False
    min_age = item["min_age"] if "min_age" in keys else 0
    if min_age:
        age = viewer.age
        if age is None or age < min_age:
            return False
    if vis == "specific":
        row = vault.conn.execute(
            "SELECT 1 FROM grants WHERE item_type = ? AND item_id = ? AND principal_id = ?",
            (item_type, item["id"], viewer.id)).fetchone()
        return row is not None
    return vis == "family"


def media_modality(kind: str) -> str:
    return {"audio": "original_recordings", "video": "original_recordings",
            "photo": "photos"}.get(kind, "text")


def recover_access(vault: Vault, ref: str, new_passphrase: str) -> Principal:
    """Set a passphrase for an account that has none — e.g. after restoring a
    plaintext export, whose passphrase hashes are stripped. Accounts that
    already have a passphrase cannot be taken over this way."""
    p = vault.principal(ref)
    row = vault.conn.execute("SELECT passphrase_hash FROM principals WHERE id = ?", (p.id,)).fetchone()
    if row["passphrase_hash"]:
        raise PermissionDenied("this account already has a passphrase")
    if p.role == "owner" and vault.mode == LEGACY:
        raise PermissionDenied("the subject's account stays locked in legacy mode")
    with vault.tx() as c:
        c.execute("UPDATE principals SET passphrase_hash = ? WHERE id = ?",
                  (hash_passphrase(new_passphrase), p.id))
        vault.audit(p.id, "principal.recover_access", p.id)
    return p
