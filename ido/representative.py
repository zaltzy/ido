"""Professional representative actions (Living mode only).

This is the single gate through which any future workplace automation
(email drafting, meeting participation, ...) must pass. In legacy mode
every action under the subject's identity is refused: no impersonation,
no external communication, no autonomous action. Workplace automation
itself is deliberately the LAST implementation priority (ROADMAP M9).
"""
from __future__ import annotations

import json

from . import auth
from .core import LEGACY, ModeError, PermissionDenied, Principal, Vault, new_id, utcnow

EXTERNAL_KINDS = ("send_email", "send_message", "attend_meeting", "post", "sign", "purchase")


def propose(vault: Vault, kind: str, payload: dict) -> str:
    """An agent proposes an action. Nothing executes without the subject."""
    if vault.mode == LEGACY:
        _refuse(vault, kind, payload)
        raise ModeError("legacy mode: no actions may be taken under the subject's identity")
    aid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO representative_actions(id, kind, payload, status, created_at)"
                  " VALUES (?,?,?,?,?)", (aid, kind, json.dumps(payload), "proposed", utcnow()))
        vault.audit(None, "representative.propose", aid, {"kind": kind})
    return aid


def approve(vault: Vault, owner: Principal, action_id: str) -> None:
    auth.require_owner(vault, owner, "approve actions taken in your name")
    with vault.tx() as c:
        c.execute("UPDATE representative_actions SET status = 'approved' WHERE id = ? AND"
                  " status = 'proposed'", (action_id,))
        vault.audit(owner.id, "representative.approve", action_id)


def can_execute(vault: Vault, action_id: str) -> bool:
    if vault.mode == LEGACY:
        return False
    row = vault.conn.execute("SELECT status FROM representative_actions WHERE id = ?",
                             (action_id,)).fetchone()
    return row is not None and row["status"] == "approved"


def mark_executed(vault: Vault, action_id: str) -> None:
    if not can_execute(vault, action_id):
        raise PermissionDenied("action is not approved, or the vault is in legacy mode")
    with vault.tx() as c:
        c.execute("UPDATE representative_actions SET status = 'executed' WHERE id = ?", (action_id,))
        vault.audit(None, "representative.executed", action_id)


def _refuse(vault: Vault, kind: str, payload: dict) -> None:
    with vault.tx() as c:
        c.execute("INSERT INTO representative_actions(id, kind, payload, status, reason, created_at)"
                  " VALUES (?,?,?,?,?,?)", (new_id(), kind, json.dumps(payload), "refused",
                                           "legacy mode", utcnow()))
        vault.audit(None, "representative.refused", kind)
