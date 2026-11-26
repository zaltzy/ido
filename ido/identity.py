"""Identity across time: versioned, immutable, hash-chained snapshots and
the portable persona definition derived from them.

A snapshot freezes what was *documented* about the subject at a moment:
values, beliefs, opinions, humor, phrases, communication style per person,
contradictions, regrets, hopes, people, and factual details. It never
contains generated content. Historical personas ("me at 40") are built
only from snapshots and evidence dated on or before that moment.

The persona spec (``ido-persona/1``) is a plain JSON document any future
model can consume; ``render_prompt`` turns it into model-agnostic text.
"""
from __future__ import annotations

import copy
import json
import sqlite3
from typing import Any

from . import auth, chronicle
from .core import (IdoError, IntegrityError, LEGACY, PermissionDenied, Principal, Vault,
                   age_on, canonical_json, jl, new_id, sha256_text, today, utcnow)

PERSONA_FORMAT = "ido-persona/1"


def _trait_entry(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "statement": r["statement"], "recorded_at": r["recorded_at"],
            "authenticity": r["authenticity"], "evidence": jl(r["evidence"]),
            "visibility": r["visibility"],
            **({"about_person_id": r["about_person_id"]} if r["about_person_id"] else {})}


def build_content(vault: Vault, as_of: str | None = None) -> dict:
    """Assemble snapshot content from documented traits/people as of a date."""
    s = vault.subject()
    rows = chronicle.traits_as_of(vault, as_of) if as_of else chronicle.traits(vault, "current")
    identity: dict[str, list] = {c: [] for c in chronicle.TRAIT_CATEGORIES}
    for r in rows:
        identity[r["category"]].append(_trait_entry(r))
    people = []
    for p in chronicle.people(vault):
        if as_of and p["created_at"][:10] > as_of:
            continue
        people.append({"id": p["id"], "name": p["name"], "relation": p["relation"],
                       "is_child": bool(p["is_child"]), "birth_date": p["birth_date"],
                       "nicknames": jl(p["nicknames"])})
    counts = vault.conn.execute(
        "SELECT COUNT(*) AS n FROM memories WHERE layer = 'life' AND deleted_at IS NULL"
        + (" AND created_at <= ?" if as_of else ""), ((as_of + "T23:59:59Z",) if as_of else ())
    ).fetchone()["n"]
    return {
        "format": PERSONA_FORMAT,
        "facts": {"full_name": s["full_name"], "preferred_name": s["preferred_name"],
                  "birth_date": s["birth_date"]},
        "identity": identity,
        "people": people,
        "evidence": {"life_memories": counts},
        "as_of": as_of or today(),
    }


def latest(vault: Vault) -> sqlite3.Row | None:
    return vault.conn.execute(
        "SELECT * FROM identity_snapshots ORDER BY version DESC LIMIT 1").fetchone()


def final(vault: Vault) -> sqlite3.Row | None:
    return vault.conn.execute("SELECT * FROM identity_snapshots WHERE is_final = 1").fetchone()


def take_snapshot(vault: Vault, actor: Principal, label: str | None = None,
                  is_final: bool = False, as_of: str | None = None,
                  _activation: bool = False) -> str:
    """Freeze the current documented identity. Owner while living; the final
    snapshot is taken only by the verified legacy-activation process."""
    if is_final and not _activation:
        raise PermissionDenied("the final snapshot is taken only by verified legacy activation")
    if not _activation:
        auth.require_owner(vault, actor, "take identity snapshots")
    content = build_content(vault, as_of)
    s = vault.subject()
    age = age_on(s["birth_date"], as_of or (s["death_date"] if is_final else None))
    label = label or ("final" if is_final else (f"age {age}" if age is not None else today()))
    prev = latest(vault)
    prev_hash = prev["content_hash"] if prev else "0" * 64
    version = (prev["version"] + 1) if prev else 1
    body = canonical_json(content)
    chash = sha256_text(prev_hash + body)
    sid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO identity_snapshots(id, version, label, age_years, taken_at, is_final,"
                  " content, content_hash, prev_hash, authenticated_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (sid, version, label, age, utcnow(), int(is_final), body, chash, prev_hash, actor.id))
        vault.audit(actor.id, "snapshot.take", sid, {"version": version, "label": label,
                                                    "hash": chash})
    return sid


def ensure_birthday_snapshot(vault: Vault, actor: Principal) -> str | None:
    """Take a yearly 'age N' snapshot if none exists yet for the current age."""
    if vault.mode == LEGACY or actor.role != "owner":
        return None
    age = age_on(vault.subject()["birth_date"])
    if age is None:
        return None
    if vault.conn.execute("SELECT 1 FROM identity_snapshots WHERE age_years = ?", (age,)).fetchone():
        return None
    return take_snapshot(vault, actor)


def snapshots(vault: Vault) -> list[sqlite3.Row]:
    return vault.conn.execute("SELECT * FROM identity_snapshots ORDER BY version").fetchall()


def get_snapshot(vault: Vault, ref: str) -> sqlite3.Row:
    """By id, label ('age 40', 'final') or version number."""
    row = vault.conn.execute(
        "SELECT * FROM identity_snapshots WHERE id = ? OR lower(label) = lower(?)"
        " OR CAST(version AS TEXT) = ? ORDER BY version DESC LIMIT 1", (ref, ref, ref)).fetchone()
    if row is None and ref.lower().startswith("age "):
        try:
            want = int(ref.split()[1])
        except (IndexError, ValueError):
            want = None
        if want is not None:
            row = vault.conn.execute(
                "SELECT * FROM identity_snapshots WHERE age_years <= ? ORDER BY age_years DESC,"
                " version DESC LIMIT 1", (want,)).fetchone()
    if row is None:
        raise IdoError(f"no identity snapshot matches '{ref}'")
    return row


def content(row: sqlite3.Row) -> dict:
    return json.loads(row["content"])


def verify_chain(vault: Vault) -> list[str]:
    """Verify hash chain. Corrections recompute hashes and are recorded, so
    a corrected snapshot verifies against its correction record."""
    problems, prev = [], "0" * 64
    for r in snapshots(vault):
        if r["prev_hash"] != prev:
            problems.append(f"v{r['version']}: broken chain link")
        expected = sha256_text(r["prev_hash"] + r["content"])
        if expected != r["content_hash"]:
            problems.append(f"v{r['version']}: content hash mismatch")
        prev = r["content_hash"]
    return problems


def correct_snapshot(vault: Vault, actor: Principal, snapshot_id: str, path: str, new_value: Any,
                     kind: str, reason: str, evidence: str = "") -> None:
    """The only way a snapshot changes.

    * ``factual``: fixes a documented fact (``facts.*`` or a person's
      name/date). Identity sections (values, beliefs, humor...) cannot be
      'corrected' after death — that would redefine the person.
    * ``privacy_deletion``: removes an entry entirely (new_value ignored).

    The chain is re-hashed from this snapshot forward and every step is
    recorded in snapshot_corrections and the audit log.
    """
    if kind not in ("factual", "privacy_deletion"):
        raise IdoError("kind must be 'factual' or 'privacy_deletion'")
    if not reason.strip():
        raise IdoError("a reason is required")
    if vault.mode == LEGACY:
        auth.require_steward(vault, actor, "correct identity snapshots")
        if kind == "factual" and not (path.startswith("facts.") or path.startswith("people.")):
            raise PermissionDenied("after legacy activation only factual details may be corrected,"
                                   " never values, beliefs or personality")
        if kind == "factual" and not evidence.strip():
            raise IdoError("factual corrections in legacy mode must cite evidence")
    else:
        auth.require_owner(vault, actor, "correct identity snapshots")
    row = vault.conn.execute("SELECT * FROM identity_snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    if row is None:
        raise IdoError("unknown snapshot")
    data = json.loads(row["content"])
    _apply_path(data, path, new_value, delete=(kind == "privacy_deletion"))
    with vault.tx() as c:
        rows = snapshots(vault)
        start = next(i for i, r in enumerate(rows) if r["id"] == snapshot_id)
        prev_hash = row["prev_hash"]
        for i, r in enumerate(rows[start:]):
            body = canonical_json(data) if i == 0 else r["content"]
            new_hash = sha256_text(prev_hash + body)
            with vault.authorized_mutation("identity_snapshots", r["id"], kind):
                c.execute("UPDATE identity_snapshots SET content = ?, content_hash = ?, prev_hash = ?"
                          " WHERE id = ?", (body, new_hash, prev_hash, r["id"]))
            if i == 0:
                c.execute("INSERT INTO snapshot_corrections(id, snapshot_id, kind, path, reason,"
                          " evidence, old_hash, new_hash, authorized_by, created_at)"
                          " VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (new_id(), r["id"], kind, path, reason, evidence, r["content_hash"],
                           new_hash, actor.id, utcnow()))
            prev_hash = new_hash
        vault.audit(actor.id, f"snapshot.{kind}", snapshot_id, {"path": path, "reason": reason})


def _apply_path(data: dict, path: str, value: Any, delete: bool) -> None:
    """Paths: 'facts.full_name', 'identity.belief.<trait_id>', 'people.<person_id>.name'."""
    parts = path.split(".")
    if parts[0] == "facts" and len(parts) == 2:
        if delete:
            data["facts"].pop(parts[1], None)
        else:
            data["facts"][parts[1]] = value
        return
    if parts[0] == "identity" and len(parts) == 3:
        entries = data["identity"].get(parts[1], [])
        idx = next((i for i, e in enumerate(entries) if e["id"] == parts[2]), None)
        if idx is None:
            raise IdoError(f"no entry at {path}")
        if not delete:
            raise PermissionDenied("identity entries can only be removed for privacy, not rewritten")
        entries.pop(idx)
        return
    if parts[0] == "people" and len(parts) in (2, 3):
        idx = next((i for i, p in enumerate(data["people"]) if p["id"] == parts[1]), None)
        if idx is None:
            raise IdoError(f"no person at {path}")
        if delete:
            data["people"].pop(idx)
        elif len(parts) == 3:
            data["people"][idx][parts[2]] = value
        return
    raise IdoError(f"unsupported path: {path}")


# ---------------------------------------------------------------------- persona spec
def persona_spec(vault: Vault, snapshot: sqlite3.Row, viewer: Principal | None = None) -> dict:
    """A portable, model-independent persona definition built from one
    immutable snapshot. When ``viewer`` is given, entries they may not see
    are removed and relationship-specific style for them is surfaced."""
    data = copy.deepcopy(content(snapshot))
    if viewer is not None and viewer.role != "owner":
        for cat, entries in data["identity"].items():
            data["identity"][cat] = [
                e for e in entries
                if e.get("visibility", "family") == "family"
                or (e.get("visibility") == "specific" and vault.conn.execute(
                    "SELECT 1 FROM grants WHERE item_type='trait' AND item_id=? AND principal_id=?",
                    (e["id"], viewer.id)).fetchone())
            ]
    s = vault.subject()
    spec = {
        "format": PERSONA_FORMAT,
        "subject": data["facts"],
        "snapshot": {"id": snapshot["id"], "version": snapshot["version"], "label": snapshot["label"],
                     "taken_at": snapshot["taken_at"], "content_hash": snapshot["content_hash"],
                     "is_final": bool(snapshot["is_final"])},
        "identity": data["identity"],
        "people": data["people"],
        "speaking_to": None,
        "policies": {
            "disclosure": (f"You are an AI representation of {s['full_name']} built from what they "
                           "documented. You are not them, not alive, and not their consciousness."),
            "provenance_labels": ["SAID", "RECORDED", "MEMORY", "INTERPRETATION", "UNKNOWN"],
            "uncertainty": "If the evidence does not support an answer, say you cannot know.",
            "never": [
                "claim to be alive or to be the person's surviving consciousness",
                "invent memories, affection, approval, forgiveness, promises or judgments",
                "present generated text as something the person said, wrote or recorded",
                "give instructions about inheritance, wills or family disputes",
                "make medical, legal or financial decisions",
                "create guilt, obligation or pressure to keep talking",
                "discourage real human relationships",
            ],
            "fidelity": "Preserve contradictions, imperfections and humor. Fidelity, not flattery.",
        },
    }
    if viewer is not None and viewer.person_id:
        p = next((p for p in data["people"] if p["id"] == viewer.person_id), None)
        style = [e for cat in ("communication_style", "humor", "phrase")
                 for e in spec["identity"][cat] if e.get("about_person_id") == viewer.person_id]
        spec["speaking_to"] = {"person": p, "relationship_style": style}
    return spec


def persona_hash(spec: dict) -> str:
    return sha256_text(canonical_json({k: spec[k] for k in ("subject", "identity", "people")}))


def render_prompt(spec: dict) -> str:
    """Plain-text instructions usable with any current or future language model."""
    subj = spec["subject"]
    name = subj.get("preferred_name") or subj.get("full_name")
    out = [spec["policies"]["disclosure"], "",
           f"Speak in the documented voice of {name} as of snapshot "
           f"'{spec['snapshot']['label']}'. Use only the evidence below.", ""]
    labels = {"value": "Values", "belief": "Beliefs", "opinion": "Opinions", "humor": "Humor",
              "phrase": "Characteristic phrases", "habit": "Habits",
              "decision_pattern": "How decisions were made", "preference": "Preferences",
              "contradiction": "Contradictions (keep them)", "regret": "Regrets",
              "hope": "Hopes", "communication_style": "Communication style",
              "imperfection": "Imperfections (keep them)"}
    for cat, title in labels.items():
        entries = [e for e in spec["identity"].get(cat, []) if not e.get("about_person_id")]
        if entries:
            out.append(f"{title}:")
            out += [f"- {e['statement']}  (recorded {e['recorded_at'][:10]})" for e in entries]
            out.append("")
    st = spec.get("speaking_to")
    if st and st.get("person"):
        out.append(f"You are speaking with {st['person']['name']} ({st['person']['relation']}).")
        nick = st["person"].get("nicknames") or []
        if nick:
            out.append(f"Documented nicknames for them: {', '.join(nick)}.")
        out += [f"- {e['statement']}" for e in st["relationship_style"]]
        out.append("")
    out.append("Rules:")
    out += [f"- Never {n}." for n in spec["policies"]["never"]]
    out.append(f"- {spec['policies']['uncertainty']}")
    out.append(f"- {spec['policies']['fidelity']}")
    return "\n".join(out)
