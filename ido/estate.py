"""Digital estate and stewardship.

Legacy Mode activation is a human process. It is NEVER triggered by
inactivity, elapsed time alone, or any AI inference — there is no code
path that does so. It requires:

1. a request by a custodian the subject explicitly designated while living,
   with a hash of an official death record (the record itself stays with
   the custodian);
2. confirmation by a *different* designated custodian, whenever two or
   more custodians exist;
3. a mandatory waiting period (default 30 days, set by the subject,
   minimum 7) during which the subject can cancel by authenticating —
   proof of life — and any custodian can cancel.

Activation then: records the death date, freezes the final identity
snapshot, switches the vault to legacy mode (life layer + traits frozen by
SQL triggers), locks the subject's account, refuses all pending
professional/representative actions, and applies the subject's
directives (e.g. purging never-disclose content).
"""
from __future__ import annotations

import datetime as _dt
import json
import sqlite3

from . import auth, identity
from .core import (LEGACY, LIVING, IdoError, ModeError, PermissionDenied, Principal, Vault,
                   jl, new_id, parse_date, utcnow)

MIN_WAITING_DAYS = 7


def designate_custodian(vault: Vault, owner: Principal, principal_id: str, backup: bool = False) -> None:
    auth.require_owner(vault, owner, "designate custodians")
    p = vault.principal(principal_id)
    if p.is_minor:
        raise IdoError("a custodian must be an adult")
    role = "backup_custodian" if backup else "custodian"
    with vault.tx() as c:
        c.execute("UPDATE principals SET role = ? WHERE id = ?", (role, p.id))
        vault.audit(owner.id, "estate.designate", p.id, {"role": role})


def custodians(vault: Vault) -> list[Principal]:
    rows = vault.conn.execute(
        "SELECT * FROM principals WHERE role IN ('custodian','backup_custodian') AND status = 'active'"
    ).fetchall()
    return [Principal.from_row(r) for r in rows]


def set_waiting_period(vault: Vault, owner: Principal, days: int) -> None:
    auth.require_owner(vault, owner, "set the activation waiting period")
    if days < MIN_WAITING_DAYS:
        raise IdoError(f"the waiting period must be at least {MIN_WAITING_DAYS} days")
    cfg = vault.config()
    cfg.setdefault("legacy", {})["waiting_period_days"] = days
    vault.save_config(cfg)
    vault.audit(owner.id, "estate.waiting_period", "", {"days": days})


def add_directive(vault: Vault, owner: Principal, kind: str, text: str, data: dict | None = None) -> str:
    auth.require_owner(vault, owner, "write estate directives")
    did = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO estate_directives(id, kind, text, data, created_at) VALUES (?,?,?,?,?)",
                  (did, kind, text, json.dumps(data or {}), utcnow()))
        vault.audit(owner.id, "estate.directive", did, {"kind": kind})
    return did


def directives(vault: Vault, kind: str | None = None) -> list[sqlite3.Row]:
    q = "SELECT * FROM estate_directives WHERE active = 1"
    args: tuple = ()
    if kind:
        q += " AND kind = ?"
        args = (kind,)
    return vault.conn.execute(q + " ORDER BY created_at", args).fetchall()


# ---------------------------------------------------------------------- activation
def request_activation(vault: Vault, custodian: Principal, death_date: str, evidence_desc: str,
                       evidence_sha256: str, now: _dt.datetime | None = None) -> str:
    vault.require_mode(LIVING, "requesting legacy activation")
    if custodian.role not in auth.STEWARDS or custodian.status != "active":
        raise PermissionDenied("only a custodian designated by the subject may request activation")
    if parse_date(death_date) is None:
        raise IdoError("death_date must be YYYY-MM-DD")
    if len(evidence_sha256) != 64 or not all(ch in "0123456789abcdef" for ch in evidence_sha256.lower()):
        raise IdoError("evidence_sha256 must be the SHA-256 of the official death record")
    if not evidence_desc.strip():
        raise IdoError("describe the evidence (e.g. 'death certificate no. ..., issued by ...')")
    if vault.conn.execute("SELECT 1 FROM legacy_activation_requests WHERE status = 'pending'").fetchone():
        raise IdoError("an activation request is already pending")
    days = max(MIN_WAITING_DAYS, int(vault.config().get("legacy", {}).get("waiting_period_days", 30)))
    now = now or _dt.datetime.now(_dt.timezone.utc)
    earliest = (now + _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO legacy_activation_requests(id, requested_by, requested_at, death_date,"
                  " evidence_desc, evidence_sha256, earliest_activation) VALUES (?,?,?,?,?,?,?)",
                  (rid, custodian.id, now.strftime("%Y-%m-%dT%H:%M:%SZ"), death_date, evidence_desc,
                   evidence_sha256.lower(), earliest))
        vault.audit(custodian.id, "legacy.request", rid, {"death_date": death_date,
                                                          "earliest_activation": earliest})
    return rid


def confirm_activation(vault: Vault, custodian: Principal, request_id: str,
                       evidence_sha256: str) -> None:
    """A second custodian independently confirms, presenting the same record hash."""
    req = _request(vault, request_id)
    if custodian.role not in auth.STEWARDS or custodian.status != "active":
        raise PermissionDenied("only a designated custodian may confirm")
    if custodian.id == req["requested_by"]:
        raise PermissionDenied("confirmation must come from a different custodian")
    if evidence_sha256.lower() != req["evidence_sha256"]:
        raise PermissionDenied("the evidence does not match the request")
    confs = jl(req["confirmations"])
    if any(c["principal_id"] == custodian.id for c in confs):
        return
    confs.append({"principal_id": custodian.id, "at": utcnow()})
    with vault.tx() as c:
        c.execute("UPDATE legacy_activation_requests SET confirmations = ? WHERE id = ?",
                  (json.dumps(confs), request_id))
        vault.audit(custodian.id, "legacy.confirm", request_id)


def cancel_activation(vault: Vault, actor: Principal, request_id: str, reason: str) -> None:
    """The subject (proof of life) or any custodian may cancel."""
    req = _request(vault, request_id)
    if req["status"] != "pending":
        raise IdoError(f"request is {req['status']}")
    if actor.role != "owner" and actor.role not in auth.STEWARDS:
        raise PermissionDenied("not permitted")
    with vault.tx() as c:
        c.execute("UPDATE legacy_activation_requests SET status = 'cancelled', resolved_at = ?,"
                  " resolved_by = ? WHERE id = ?", (utcnow(), actor.id, request_id))
        vault.audit(actor.id, "legacy.cancel", request_id,
                    {"reason": reason, "proof_of_life": actor.role == "owner"})


def activation_status(vault: Vault, request_id: str, now: _dt.datetime | None = None) -> dict:
    req = _request(vault, request_id)
    now = now or _dt.datetime.now(_dt.timezone.utc)
    others = [c for c in custodians(vault) if c.id != req["requested_by"]]
    confs = jl(req["confirmations"])
    need_confirmation = len(others) > 0
    waiting_over = now.strftime("%Y-%m-%dT%H:%M:%SZ") >= req["earliest_activation"]
    return {"status": req["status"], "earliest_activation": req["earliest_activation"],
            "waiting_period_over": waiting_over,
            "confirmation_required": need_confirmation, "confirmations": len(confs),
            "ready": req["status"] == "pending" and waiting_over and
            (not need_confirmation or len(confs) >= 1)}


def activate(vault: Vault, custodian: Principal, request_id: str,
             now: _dt.datetime | None = None) -> str:
    """Complete activation. Returns the final snapshot id."""
    vault.require_mode(LIVING, "legacy activation")
    if custodian.role not in auth.STEWARDS or custodian.status != "active":
        raise PermissionDenied("only a designated custodian may activate legacy mode")
    st = activation_status(vault, request_id, now)
    if st["status"] != "pending":
        raise IdoError(f"request is {st['status']}")
    if not st["waiting_period_over"]:
        raise PermissionDenied(f"the waiting period runs until {st['earliest_activation']}")
    if st["confirmation_required"] and st["confirmations"] < 1:
        raise PermissionDenied("a second designated custodian must confirm first")
    req = _request(vault, request_id)
    with vault.tx() as c:
        c.execute("UPDATE subject SET death_date = ?", (req["death_date"],))
        snap = identity.take_snapshot(vault, custodian, is_final=True, _activation=True)
        vault.set_meta("final_snapshot_id", snap)
        vault.set_meta("legacy_activated_at", utcnow())
        vault.set_meta("mode", LEGACY)
        c.execute("UPDATE principals SET status = 'locked' WHERE role = 'owner'")
        c.execute("UPDATE representative_actions SET status = 'refused',"
                  " reason = 'legacy mode: no actions under the subject''s identity'"
                  " WHERE status IN ('proposed','approved')")
        c.execute("UPDATE legacy_activation_requests SET status = 'activated', resolved_at = ?,"
                  " resolved_by = ? WHERE id = ?", (utcnow(), custodian.id, request_id))
        purged = 0
        if directives(vault, "purge_never_disclose_on_activation"):
            purged = _purge_never_disclose(vault)
        vault.audit(custodian.id, "legacy.activate", request_id,
                    {"final_snapshot": snap, "purged_never_disclose": purged})
    if purged:
        vault.scrub()
    return snap


def _purge_never_disclose(vault: Vault) -> int:
    c, n = vault.conn, 0
    for r in c.execute("SELECT id FROM memories WHERE visibility = 'never_disclose'"
                       " AND deleted_at IS NULL").fetchall():
        with vault.authorized_mutation("memories", r["id"], "estate_purge"):
            c.execute("UPDATE memories SET title = '[purged]', body = '[purged per estate directive]',"
                      " deleted_at = ?, media_id = NULL WHERE id = ?", (utcnow(), r["id"]))
        c.execute("DELETE FROM memory_fts WHERE memory_id = ?", (r["id"],))
        n += 1
    for m in c.execute("SELECT id, rel_path FROM media WHERE visibility = 'never_disclose'").fetchall():
        p = vault.media_dir / m["rel_path"]
        if p.exists():
            p.chmod(0o644)
            p.unlink()
        c.execute("DELETE FROM media WHERE id = ?", (m["id"],))
        n += 1
    return n


def _request(vault: Vault, request_id: str) -> sqlite3.Row:
    row = vault.conn.execute("SELECT * FROM legacy_activation_requests WHERE id = ?",
                             (request_id,)).fetchone()
    if row is None:
        raise IdoError("unknown activation request")
    return row


# ---------------------------------------------------------------------- stewardship
def transfer_stewardship(vault: Vault, custodian: Principal, successor_id: str,
                         co_signer: Principal | None = None) -> None:
    """A custodian hands over their role (e.g. stepping down after decades).
    If other custodians exist, one of them must co-sign."""
    if custodian.role not in auth.STEWARDS or custodian.status != "active":
        raise PermissionDenied("only a custodian can transfer stewardship")
    successor = vault.principal(successor_id)
    if successor.is_minor or successor.role == "owner":
        raise IdoError("the successor must be an adult family member or trusted person")
    others = [c for c in custodians(vault) if c.id != custodian.id]
    if others:
        if co_signer is None or co_signer.id not in {o.id for o in others}:
            raise PermissionDenied("another custodian must co-sign this transfer")
    with vault.tx() as c:
        c.execute("UPDATE principals SET role = ? WHERE id = ?", (custodian.role, successor.id))
        c.execute("UPDATE principals SET role = 'family' WHERE id = ?", (custodian.id,))
        vault.audit(custodian.id, "estate.transfer", successor.id,
                    {"co_signer": co_signer.id if co_signer else None})


def retire(vault: Vault, custodian: Principal, reason: str, directive_id: str | None = None,
           co_signer: Principal | None = None) -> None:
    """Shut the interactive representation down, per the subject's
    shutdown conditions or by agreement of two custodians. The archive
    itself is preserved for export according to retention directives."""
    if custodian.role not in auth.STEWARDS:
        raise PermissionDenied("only a custodian can retire the representation")
    if directive_id:
        d = vault.conn.execute("SELECT * FROM estate_directives WHERE id = ? AND kind = "
                               "'shutdown_condition' AND active = 1", (directive_id,)).fetchone()
        if d is None:
            raise IdoError("no such shutdown condition")
    elif co_signer is None or co_signer.role not in auth.STEWARDS or co_signer.id == custodian.id:
        raise PermissionDenied("retiring without a matching shutdown condition needs two custodians")
    with vault.tx():
        vault.set_meta("retired_at", utcnow())
        vault.audit(custodian.id, "estate.retire", directive_id or "",
                    {"reason": reason, "co_signer": co_signer.id if co_signer else None})


def is_retired(vault: Vault) -> bool:
    return vault.meta("retired_at") is not None
