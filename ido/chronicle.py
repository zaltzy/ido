"""The Life Chronicle: people, memories, identity traits, timeline.

Hard rules implemented here:

* Every memory has a source, approximate date, people, permissions,
  confidence and an authenticity classification.
* Nothing in this module generates content. Memories enter only from the
  subject, imported originals, or attributed third-party accounts.
* ``generated_interpretation`` is rejected for the life layer (also a SQL CHECK).
* In legacy mode the life layer and traits are frozen (also SQL triggers);
  new information goes to the separate ``posthumous`` layer.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Iterable

from . import auth
from .core import (AUTHENTICITY, LEGACY, LIVING, VISIBILITY, IdoError, ModeError,
                   PermissionDenied, Principal, Vault, age_on, canonical_json, jl,
                   new_id, parse_date, sha256_text, utcnow)

THEMES = (
    "childhood", "parents_and_family_history", "friendships", "education", "career",
    "relationships", "marriage", "fatherhood", "achievements", "failures_and_regrets",
    "health_and_fitness", "ambitions", "life_changing_decisions", "everyday_life",
    "philosophy_and_values", "humor",
)

FATHERHOOD_FACETS = (
    "shared_experience", "birth_story", "milestone", "personality_observation",
    "private_joke", "conversation", "lesson", "favorite_memory", "hope",
    "admiration", "message",
)

TRAIT_CATEGORIES = ("value", "belief", "opinion", "humor", "phrase", "habit",
                    "decision_pattern", "preference", "contradiction", "regret",
                    "hope", "communication_style", "imperfection")

PRECISIONS = ("day", "month", "year", "decade", "approximate", "unknown")


def period_for_age(age: int | None) -> str | None:
    if age is None or age < 0:
        return None
    if age <= 12:
        return "childhood"
    if age <= 17:
        return "adolescence"
    if age <= 29:
        return "young_adulthood"
    return f"{(age // 10) * 10}s"


def life_periods(birth_date: str | None, until: str | None = None) -> list[str]:
    age = age_on(birth_date, until)
    if age is None:
        return []
    out = ["childhood"]
    if age >= 13:
        out.append("adolescence")
    if age >= 18:
        out.append("young_adulthood")
    for decade in range(30, age + 1, 10):
        out.append(f"{decade}s")
    return out


# ---------------------------------------------------------------------- people
def add_person(vault: Vault, actor: Principal, name: str, relation: str,
               birth_date: str | None = None, is_child: bool = False,
               nicknames: list[str] | None = None, notes: str = "") -> str:
    auth.require_steward(vault, actor, "add people")
    if vault.mode == LEGACY and is_child:
        raise ModeError("children of the subject are recorded during the subject's life")
    pid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO people(id, name, relation, birth_date, is_child, nicknames, notes,"
                  " created_at) VALUES (?,?,?,?,?,?,?,?)",
                  (pid, name, relation, birth_date, int(is_child),
                   json.dumps(nicknames or [], ensure_ascii=False), notes, utcnow()))
        vault.audit(actor.id, "person.add", pid, {"name": name, "relation": relation})
    return pid


def person(vault: Vault, ref: str) -> sqlite3.Row:
    row = vault.conn.execute("SELECT * FROM people WHERE id = ? OR lower(name) = lower(?)",
                             (ref, ref)).fetchone()
    if row is None:
        raise IdoError(f"unknown person: {ref}")
    return row


def people(vault: Vault) -> list[sqlite3.Row]:
    return vault.conn.execute("SELECT * FROM people ORDER BY birth_date, name").fetchall()


def children(vault: Vault) -> list[sqlite3.Row]:
    return vault.conn.execute(
        "SELECT * FROM people WHERE is_child = 1 ORDER BY birth_date, name").fetchall()


# ---------------------------------------------------------------------- memories
@dataclass
class MemoryInput:
    title: str
    body: str
    source_type: str
    source_ref: str
    authenticity: str = "documented_memory"
    date_text: str = ""
    date_start: str | None = None
    date_end: str | None = None
    date_precision: str = "unknown"
    themes: list[str] = field(default_factory=list)
    people: list[tuple[str, str]] = field(default_factory=list)  # (person_id, facet)
    confidence: float = 1.0
    visibility: str = "family"
    min_age: int = 0
    media_id: str | None = None
    attributed_to: str | None = None
    period: str | None = None


def _validate(m: MemoryInput, layer: str) -> None:
    if not m.title.strip() or not m.body.strip():
        raise IdoError("a memory needs a title and content")
    if not m.source_type or not m.source_ref:
        raise IdoError("every memory must record its source")
    if m.authenticity not in AUTHENTICITY:
        raise IdoError(f"unknown authenticity class: {m.authenticity}")
    if layer == "life" and m.authenticity == "generated_interpretation":
        raise IdoError("generated content can never become part of the subject's life record")
    if m.authenticity == "third_party_account" and not m.attributed_to:
        raise IdoError("a third-party account must say who told it")
    if m.visibility not in VISIBILITY:
        raise IdoError(f"unknown visibility: {m.visibility}")
    if not 0.0 <= m.confidence <= 1.0:
        raise IdoError("confidence must be between 0 and 1")
    if m.date_precision not in PRECISIONS:
        raise IdoError(f"date precision must be one of {PRECISIONS}")
    for _, facet in m.people:
        if facet != "involved" and facet not in FATHERHOOD_FACETS:
            raise IdoError(f"unknown facet: {facet}")
    for t in m.themes:
        if t not in THEMES:
            raise IdoError(f"unknown theme: {t} (themes: {', '.join(THEMES)})")


def memory_hash(m: MemoryInput, layer: str) -> str:
    return sha256_text(canonical_json({
        "layer": layer, "title": m.title, "body": m.body, "authenticity": m.authenticity,
        "source": [m.source_type, m.source_ref], "date": [m.date_text, m.date_start, m.date_end],
        "media": m.media_id,
    }))


def add_memory(vault: Vault, actor: Principal, m: MemoryInput) -> str:
    """Record a life-layer memory (living subject only)."""
    auth.require_owner(vault, actor, "add to the life record")
    return _insert_memory(vault, actor, m, "life", owner_principal=None)


def add_third_party_account(vault: Vault, actor: Principal, m: MemoryInput) -> str:
    """A family story about the subject told by someone else. While the
    subject lives it requires the subject's approval (the owner records it);
    after death it goes to the posthumous layer and never alters the life record."""
    m.authenticity = "third_party_account"
    if vault.mode == LIVING:
        auth.require_owner(vault, actor, "approve third-party accounts into the life record")
        return _insert_memory(vault, actor, m, "life", owner_principal=None)
    return contribute_posthumous(vault, actor, m)


def contribute_posthumous(vault: Vault, actor: Principal, m: MemoryInput,
                          share_with_family: bool = False) -> str:
    """Legacy mode: a family member shares new developments in their life,
    or their own memories. Stored in the posthumous layer and owned by them.
    Private to them unless they explicitly choose to share with family."""
    vault.require_mode(LEGACY, "posthumous contributions")
    if actor.role == "owner" or actor.status != "active":
        raise PermissionDenied("not permitted")
    if m.authenticity in ("original_statement", "original_recording") and m.attributed_to is None:
        m.attributed_to = actor.display_name
    # 'specific' with no grants = visible only to the contributing owner_principal
    m.visibility = "family" if share_with_family else "specific"
    return _insert_memory(vault, actor, m, "posthumous", owner_principal=actor.id)


def _insert_memory(vault: Vault, actor: Principal, m: MemoryInput, layer: str,
                   owner_principal: str | None) -> str:
    _validate(m, layer)
    if m.period is None and layer == "life":
        m.period = period_for_age(age_on(vault.subject()["birth_date"], m.date_start))
    mid = new_id()
    with vault.tx() as c:
        c.execute(
            "INSERT INTO memories(id, layer, title, body, date_text, date_start, date_end,"
            " date_precision, period, themes, authenticity, source_type, source_ref,"
            " attributed_to, media_id, confidence, visibility, min_age, owner_principal,"
            " created_by, created_at, content_hash) VALUES"
            " (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (mid, layer, m.title, m.body, m.date_text, m.date_start, m.date_end, m.date_precision,
             m.period, json.dumps(m.themes), m.authenticity, m.source_type, m.source_ref,
             m.attributed_to, m.media_id, m.confidence, m.visibility, m.min_age, owner_principal,
             actor.id, utcnow(), memory_hash(m, layer)))
        for pid, facet in m.people:
            c.execute("INSERT OR IGNORE INTO memory_people(memory_id, person_id, facet)"
                      " VALUES (?,?,?)", (mid, pid, facet))
        c.execute("INSERT INTO memory_fts(memory_id, title, body, themes) VALUES (?,?,?,?)",
                  (mid, m.title, m.body, " ".join(m.themes)))
        vault.audit(actor.id, "memory.add", mid, {"layer": layer, "authenticity": m.authenticity})
    return mid


def get_memory(vault: Vault, mid: str) -> sqlite3.Row:
    row = vault.conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
    if row is None:
        raise IdoError(f"unknown memory: {mid}")
    return row


def memory_people(vault: Vault, mid: str) -> list[sqlite3.Row]:
    return vault.conn.execute(
        "SELECT p.*, mp.facet FROM memory_people mp JOIN people p ON p.id = mp.person_id"
        " WHERE mp.memory_id = ?", (mid,)).fetchall()


def correct_memory(vault: Vault, actor: Principal, mid: str, *, body: str | None = None,
                   date_text: str | None = None, date_start: str | None = None,
                   confidence: float | None = None, visibility: str | None = None,
                   reason: str) -> None:
    """The living subject corrects a memory. The previous version is kept in
    the audit log (hash + diff) so corrections are traceable."""
    auth.require_owner(vault, actor, "correct memories")
    old = get_memory(vault, mid)
    if old["layer"] != "life":
        raise IdoError("only life-layer memories are corrected by the subject")
    changes = {k: v for k, v in (("body", body), ("date_text", date_text), ("date_start", date_start),
                                 ("confidence", confidence), ("visibility", visibility)) if v is not None}
    if not changes:
        return
    if "visibility" in changes and changes["visibility"] not in VISIBILITY:
        raise IdoError("unknown visibility")
    with vault.tx() as c:
        sets = ", ".join(f"{k} = ?" for k in changes)
        c.execute(f"UPDATE memories SET {sets} WHERE id = ?", (*changes.values(), mid))
        new = get_memory(vault, mid)
        h = sha256_text(canonical_json([new["title"], new["body"], new["date_text"], new["date_start"]]))
        c.execute("UPDATE memories SET content_hash = ? WHERE id = ?", (h, mid))
        if "body" in changes:
            c.execute("UPDATE memory_fts SET body = ? WHERE memory_id = ?", (body, mid))
        vault.audit(actor.id, "memory.correct", mid,
                    {"reason": reason, "previous": {k: old[k] for k in changes}})


def delete_memory(vault: Vault, actor: Principal, mid: str, reason: str) -> None:
    """Privacy deletion. Living: the subject. Legacy: a custodian may delete
    life-layer content only for privacy reasons; a family member may delete
    their own posthumous contributions. Content is erased, a tombstone remains."""
    m = get_memory(vault, mid)
    if m["layer"] == "posthumous" and m["owner_principal"] == actor.id:
        pass
    elif vault.mode == LIVING:
        auth.require_owner(vault, actor, "delete memories")
    else:
        auth.require_steward(vault, actor, "perform privacy deletions")
    with vault.tx() as c:
        with vault.authorized_mutation("memories", mid, "privacy_deletion"):
            c.execute("UPDATE memories SET body = '[deleted for privacy]', title = '[deleted]',"
                      " deleted_at = ?, media_id = NULL WHERE id = ?", (utcnow(), mid))
        c.execute("DELETE FROM memory_fts WHERE memory_id = ?", (mid,))
        vault.audit(actor.id, "memory.privacy_delete", mid, {"reason": reason})
    vault.scrub()


def search_memories(vault: Vault, viewer: Principal, query: str, limit: int = 8,
                    until: str | None = None, layers: Iterable[str] = ("life", "posthumous")
                    ) -> list[sqlite3.Row]:
    """Full-text search restricted to what ``viewer`` may see.
    ``until``: only memories whose events end on/before this date."""
    terms = query_terms(query)
    rows: list[sqlite3.Row] = []
    if terms:
        fts_q = " OR ".join('"' + t.replace('"', '') + '"' for t in terms)
        rows = vault.conn.execute(
            "SELECT m.*, bm25(memory_fts) AS score FROM memory_fts JOIN memories m"
            " ON m.id = memory_fts.memory_id WHERE memory_fts MATCH ? ORDER BY score LIMIT 200",
            (fts_q,)).fetchall()
    # also match people mentioned by name / nickname (Hebrew prefixes allowed: לנועה, ונועה)
    for p in vault.conn.execute("SELECT id, name, nicknames FROM people").fetchall():
        names = [p["name"].lower(), *[n.lower() for n in jl(p["nicknames"])]]
        if any(re.search(rf"(?<!\w)[והשבלכמ]{{0,2}}{re.escape(n)}(?!\w)", query.lower()) for n in names):
            rows += vault.conn.execute(
                "SELECT m.*, -5.0 AS score FROM memories m JOIN memory_people mp"
                " ON mp.memory_id = m.id WHERE mp.person_id = ?", (p["id"],)).fetchall()
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["score"]):
        if r["id"] in seen or r["layer"] not in layers:
            continue
        seen.add(r["id"])
        if until and not _before(r, until):
            continue
        if auth.can_view(vault, viewer, "memory", r):
            out.append(r)
        if len(out) >= limit:
            break
    return out


def query_terms(query: str) -> list[str]:
    """Search terms of 3+ characters. Hebrew words lose attached prefix
    letters (ו, ה, ב, ל, מ, ש, כ) so "בבית" also finds "בית"."""
    from .i18n import HEBREW_STOP, has_hebrew
    out: list[str] = []
    for w in re.findall(r"\w+", query.lower()):
        if w in _STOP or w in HEBREW_STOP:
            continue
        variants = [w]
        if has_hebrew(w):
            # one prefix letter off, keeping >= 3 letters; two (ו+ב, ש+ה...) if >= 3 remain
            if len(w) >= 4 and w[0] in "והבלמשכ":
                variants.append(w[1:])
            if len(w) >= 5 and w[0] in "והבלמשכ" and w[1] in "הבלמכ":
                variants.append(w[2:])
            # plural / feminine endings: החלטות -> החלט (matches החלטה), ילדים -> ילד
            for v in list(variants):
                if len(v) >= 5 and v.endswith(("ות", "ים")):
                    variants.append(v[:-2])
                elif len(v) >= 4 and v.endswith(("ה", "ת")):
                    variants.append(v[:-1])
        for v in variants:
            if len(v) >= 3 and v not in out and v not in HEBREW_STOP:
                out.append(v)
    return out


def _before(row: sqlite3.Row, until: str) -> bool:
    end = row["date_end"] or row["date_start"]
    d = parse_date(end)
    return d is not None and d <= parse_date(until)


_STOP = set("the and you your for what was were did does with that this have has had about"
            " tell me dad how why who when where are any from they them our ours its it's".split())


# ---------------------------------------------------------------------- traits
def add_trait(vault: Vault, actor: Principal, category: str, statement: str,
              evidence: list[str] | None = None, authenticity: str = "original_statement",
              about_person_id: str | None = None, visibility: str = "family",
              recorded_at: str | None = None) -> str:
    auth.require_owner(vault, actor, "define identity traits")
    if category not in TRAIT_CATEGORIES:
        raise IdoError(f"unknown trait category: {category}")
    if authenticity not in ("original_statement", "documented_memory", "third_party_account"):
        raise IdoError("traits must be grounded in the subject's statements or documented evidence")
    tid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO traits(id, category, statement, about_person_id, evidence,"
                  " authenticity, recorded_at, visibility, created_by) VALUES (?,?,?,?,?,?,?,?,?)",
                  (tid, category, statement, about_person_id, json.dumps(evidence or []),
                   authenticity, recorded_at or utcnow(), visibility, actor.id))
        vault.audit(actor.id, "trait.add", tid, {"category": category})
    return tid


def revise_trait(vault: Vault, actor: Principal, trait_id: str, new_statement: str,
                 evidence: list[str] | None = None) -> str:
    """Opinions change. The old trait is kept as 'revised' history."""
    auth.require_owner(vault, actor, "revise identity traits")
    old = vault.conn.execute("SELECT * FROM traits WHERE id = ?", (trait_id,)).fetchone()
    if old is None:
        raise IdoError("unknown trait")
    with vault.tx() as c:
        c.execute("UPDATE traits SET status = 'revised' WHERE id = ?", (trait_id,))
        tid = add_trait(vault, actor, old["category"], new_statement, evidence or jl(old["evidence"]),
                        old["authenticity"], old["about_person_id"], old["visibility"])
        c.execute("UPDATE traits SET supersedes = ? WHERE id = ?", (trait_id, tid))
    return tid


def retract_trait(vault: Vault, actor: Principal, trait_id: str, reason: str) -> None:
    auth.require_owner(vault, actor, "retract identity traits")
    with vault.tx() as c:
        c.execute("UPDATE traits SET status = 'retracted' WHERE id = ?", (trait_id,))
        vault.audit(actor.id, "trait.retract", trait_id, {"reason": reason})


def traits(vault: Vault, status: str | None = "current", until: str | None = None) -> list[sqlite3.Row]:
    q = "SELECT * FROM traits"
    args: list = []
    cond = []
    if status:
        cond.append("status = ?")
        args.append(status)
    if until:
        cond.append("recorded_at <= ?")
        args.append(until + "T23:59:59Z" if len(until) == 10 else until)
    if cond:
        q += " WHERE " + " AND ".join(cond)
    return vault.conn.execute(q + " ORDER BY recorded_at", args).fetchall()


def traits_as_of(vault: Vault, date: str) -> list[sqlite3.Row]:
    """The traits that were current on ``date``: recorded by then and not
    superseded by a revision recorded by then."""
    cutoff = date + "T23:59:59Z" if len(date) == 10 else date
    rows = vault.conn.execute("SELECT * FROM traits WHERE recorded_at <= ? ORDER BY recorded_at",
                              (cutoff,)).fetchall()
    superseded = {r["supersedes"] for r in rows if r["supersedes"]}
    retracted_later_ok = []
    for r in rows:
        if r["id"] in superseded:
            continue
        if r["status"] == "retracted":
            ev = vault.conn.execute(
                "SELECT at FROM audit_log WHERE action = 'trait.retract' AND target = ?",
                (r["id"],)).fetchone()
            if ev and ev["at"] <= cutoff:
                continue
        retracted_later_ok.append(r)
    return retracted_later_ok


# ---------------------------------------------------------------------- timeline
def timeline(vault: Vault, viewer: Principal, layer: str = "life") -> list[sqlite3.Row]:
    rows = vault.conn.execute(
        "SELECT * FROM memories WHERE layer = ? AND deleted_at IS NULL"
        " ORDER BY COALESCE(date_start, '9999'), created_at", (layer,)).fetchall()
    return [r for r in rows if auth.can_view(vault, viewer, "memory", r)]


def render_markdown(vault: Vault, viewer: Principal) -> str:
    s = vault.subject()
    lines = [f"# Life Chronicle of {s['full_name']}", ""]
    if s["birth_date"]:
        lines.append(f"Born {s['birth_date']}" + (f" — died {s['death_date']}" if s["death_date"] else ""))
        lines.append("")
    lines += ["Every entry shows its authenticity class and source. Nothing here was generated.", ""]
    by_period: dict[str, list[sqlite3.Row]] = {}
    for r in timeline(vault, viewer):
        by_period.setdefault(r["period"] or "undated", []).append(r)
    order = life_periods(s["birth_date"], s["death_date"]) + ["undated"]
    for period in [p for p in order if p in by_period] + [p for p in by_period if p not in order]:
        lines += [f"## {period.replace('_', ' ').title()}", ""]
        for r in by_period[period]:
            when = r["date_text"] or r["date_start"] or "date unknown"
            who = ", ".join(p["name"] for p in memory_people(vault, r["id"]))
            lines.append(f"### {r['title']}")
            lines.append(f"*{when}* · `{r['authenticity']}` · source: {r['source_type']}:{r['source_ref']}"
                         f" · confidence {r['confidence']:.2f}" + (f" · with {who}" if who else ""))
            if r["attributed_to"]:
                lines.append(f"*As told by {r['attributed_to']}*")
            lines += ["", r["body"], ""]
    return "\n".join(lines)
