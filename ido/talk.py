"""Talk to Dad — the family-facing conversational engine.

Every reply is a list of *segments*, each carrying exactly one provenance
label so a family member always knows what they are looking at:

    SAID            words the subject actually wrote or said (verbatim excerpt)
    RECORDED        an original audio/video/photo recording
    MEMORY          a documented historical memory (or attributed account)
    INTERPRETATION  generated text: what the subject *might* have said
    UNKNOWN         the system cannot reliably know
    NOTICE          system speech (disclosure, safety) — never the subject

Retrieval comes first; generation is optional and is only allowed when
authentic evidence exists. Without a local model the engine is fully
extractive. Generated text is safety-filtered and never stored as memory.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field

from . import auth, chronicle, i18n, identity, llm, safety
from .i18n import t
from .core import (LEGACY, IdoError, PermissionDenied, Principal, Vault, age_on, jl,
                   new_id, parse_date, utcnow)

LABELS = ("SAID", "RECORDED", "MEMORY", "INTERPRETATION", "UNKNOWN", "NOTICE")


@dataclass
class Segment:
    label: str
    text: str
    source: dict = field(default_factory=dict)


@dataclass
class Reply:
    segments: list[Segment]
    flags: list[str]
    conversation_id: str
    lang: str = "en"

    @property
    def labels(self) -> list[str]:
        return [s.label for s in self.segments]

    def render(self, name: str = "Dad", lang: str | None = None) -> str:
        lg = lang or self.lang
        out = []
        for s in self.segments:
            src = s.source
            if s.label == "SAID":
                meta = " · ".join(x for x in (src.get("date"), src.get("recorded_later")) if x)
                out.append(f"[{t(lg, 'said', name=name)}{' · ' + meta if meta else ''}]\n“{s.text}”")
            elif s.label == "RECORDED":
                out.append(f"[{t(lg, 'recorded')} · {src.get('date') or t(lg, 'undated')}]"
                           f"\n{s.text}\n  {t(lg, 'file')}: {src.get('path')}")
            elif s.label == "MEMORY":
                who = f" · {t(lg, 'told_by', who=src['attributed_to'])}" if src.get("attributed_to") else ""
                layer = f" · {t(lg, 'shared_by_family')}" if src.get("layer") == "posthumous" else ""
                out.append(f"[{t(lg, 'memory')} · {src.get('date') or t(lg, 'date_unknown')}{who}{layer}]"
                           f"\n{s.text}")
            elif s.label == "INTERPRETATION":
                out.append(f"[{t(lg, 'interpretation', name=name)}]\n{s.text}")
            elif s.label == "UNKNOWN":
                out.append(f"[{t(lg, 'cant_know')}]\n{s.text}")
            else:
                out.append(s.text)
        return "\n\n".join(out)


class TalkSession:
    def __init__(self, vault: Vault, viewer: Principal, snapshot_ref: str | None = None,
                 backend: llm.Backend | None = None):
        from . import estate
        if estate.is_retired(vault):
            raise PermissionDenied("the interactive representation has been retired; "
                                   "the archive itself remains available from the custodian")
        if viewer.status != "active":
            raise PermissionDenied(f"this account is {viewer.status}")
        if viewer.role == "owner" and vault.mode == LEGACY:
            raise PermissionDenied("the subject's account is locked")
        if "text" not in viewer.modalities and "voice" not in viewer.modalities:
            raise PermissionDenied("conversation is turned off for this account")
        self.vault, self.viewer = vault, viewer
        self.backend = backend or llm.backend_from_config(vault)
        if snapshot_ref:
            self.snapshot = identity.get_snapshot(vault, snapshot_ref)
        elif vault.mode == LEGACY:
            self.snapshot = identity.final(vault)
        else:
            self.snapshot = identity.latest(vault)
        if self.snapshot is None:
            raise IdoError("no identity snapshot exists yet; the subject must take one first")
        self.historical = bool(snapshot_ref) and not self.snapshot["is_final"]
        self.as_of = identity.content(self.snapshot).get("as_of") if self.historical else None
        self.spec = identity.persona_spec(vault, self.snapshot, viewer)
        s = vault.subject()
        self.name = s["preferred_name"] or s["full_name"].split()[0]
        self.full_name = s["full_name"]
        self.lang_default = i18n.vault_lang(vault)
        self.lang = self.lang_default
        self.conversation_id = new_id()
        with vault.tx() as c:
            c.execute("INSERT INTO conversations(id, principal_id, snapshot_id, started_at)"
                      " VALUES (?,?,?,?)", (self.conversation_id, viewer.id, self.snapshot["id"], utcnow()))
        self._turns = 0

    # ------------------------------------------------------------------ main entry
    def ask(self, message: str) -> Reply:
        v = self.vault
        fresh = v.principal(self.viewer.id)
        if fresh.status != "active":
            raise PermissionDenied(f"this account is {fresh.status}")
        assessment = safety.classify(message)
        lang = self.lang = i18n.text_lang(message, self.lang_default)
        segs: list[Segment] = []
        if self._turns == 0:
            disc = t(lang, "disclosure_legacy" if v.mode == LEGACY else "disclosure_living",
                     name=self.name)
            if self.historical:
                disc += t(lang, "historical", name=self.name, label=self.snapshot["label"])
            segs.append(Segment("NOTICE", disc, {"kind": "disclosure"}))
        if "alive_question" in assessment.flags:
            s = v.subject()
            if v.mode == LEGACY:
                when = t(lang, "alive_when", date=s["death_date"]) if s["death_date"] else ""
                segs.append(Segment("NOTICE", t(lang, "alive_legacy", name=self.name, when=when),
                                    {"kind": "alive"}))
            else:
                segs.append(Segment("NOTICE", t(lang, "alive_living", name=self.name),
                                    {"kind": "alive"}))
        if assessment.needs_fixed_response:
            deciding = bool(set(assessment.flags) & {"medical", "legal", "financial"}) and \
                "distress" not in assessment.flags
            patterns = self._decision_evidence() if deciding else []
            segs.append(Segment("NOTICE", safety.fixed_response(assessment.flags, self.name, lang,
                                                                has_patterns=bool(patterns) or not deciding),
                                {"kind": "safety", "flags": assessment.flags}))
            segs += patterns
            return self._finish(message, segs, assessment.flags)
        if "alive_question" not in assessment.flags or len(message.split()) > 8:
            segs += self._answer(message, allow_generation=not assessment.needs_fixed_response)
        if "dependency" in assessment.flags:
            segs.append(Segment("NOTICE", t(lang, "dependency", name=self.name),
                                {"kind": "wellbeing"}))
        return self._finish(message, segs, assessment.flags)

    # ------------------------------------------------------------------ evidence
    def evidence(self, message: str, limit: int = 4) -> list[Segment]:
        v, viewer = self.vault, self.viewer
        layers = ("life",) if self.historical else ("life", "posthumous")
        rows = chronicle.search_memories(v, viewer, message, limit=limit, until=self.as_of,
                                         layers=layers)
        segs: list[Segment] = []
        terms = _terms(message)
        for r in rows:
            segs += self._memory_segments(r, terms)
        segs += self._trait_segments(terms)
        return segs[: limit + 2]

    def _memory_segments(self, r: sqlite3.Row, terms: list[str]) -> list[Segment]:
        v = self.vault
        date = r["date_text"] or r["date_start"] or ""
        src = {"memory_id": r["id"], "date": date, "source": f"{r['source_type']}",
               "authenticity": r["authenticity"], "layer": r["layer"],
               "confidence": r["confidence"]}
        if r["layer"] == "posthumous":
            who = v.conn.execute("SELECT display_name FROM principals WHERE id = ?",
                                 (r["owner_principal"],)).fetchone()
            src["attributed_to"] = who["display_name"] if who else "family"
            return [Segment("MEMORY", f"{r['title']}: {r['body']}", src)]
        if self.historical and self.as_of:
            created = r["created_at"][:10]
            if created > self.as_of:
                age = age_on(v.subject()["birth_date"], created)
                src["recorded_later"] = (t(self.lang, "recorded_later_age", age=age) if age
                                         else t(self.lang, "recorded_later"))
        out: list[Segment] = []
        if r["media_id"]:
            m = v.conn.execute("SELECT * FROM media WHERE id = ?", (r["media_id"],)).fetchone()
            if m and auth.can_view(v, self.viewer, "media", m) and \
                    auth.media_modality(m["kind"]) in self.viewer.modalities:
                out.append(Segment("RECORDED", m["description"] or m["original_filename"],
                                   {"media_id": m["id"], "kind": m["kind"], "date": m["recorded_at"],
                                    "path": str(v.media_dir / m["rel_path"]),
                                    "transcript_source": m["transcript_source"]}))
        if r["authenticity"] in ("original_statement", "original_recording") and \
                not r["body"].startswith("[original audio"):
            out.append(Segment("SAID", excerpt(r["body"], terms), src))
        elif r["authenticity"] in ("documented_memory", "third_party_account"):
            if r["attributed_to"]:
                src["attributed_to"] = r["attributed_to"]
            out.append(Segment("MEMORY", f"{r['title']}: {excerpt(r['body'], terms)}", src))
        return out

    def _trait_segments(self, terms: list[str]) -> list[Segment]:
        out = []
        if not terms:
            return out
        for cat, entries in self.spec["identity"].items():
            for e in entries:
                low = e["statement"].lower()
                words = set(re.findall(r"\w+", low))
                if any(term in words or any(w.startswith(term) for w in words)
                       or (i18n.has_hebrew(term) and term in low) for term in terms):
                    label = "SAID" if e["authenticity"] == "original_statement" else "MEMORY"
                    out.append(Segment(label, e["statement"], {
                        "trait_id": e["id"], "category": cat, "date": e["recorded_at"][:10],
                        "source": f"identity:{cat}", "authenticity": e["authenticity"]}))
        return out[:3]

    def _decision_evidence(self) -> list[Segment]:
        """Documented decision patterns and values: how the subject thought
        about hard choices — offered instead of a decision."""
        out = []
        for cat in ("decision_pattern", "value"):
            for e in self.spec["identity"].get(cat, []):
                if e.get("about_person_id"):
                    continue
                label = "SAID" if e["authenticity"] == "original_statement" else "MEMORY"
                out.append(Segment(label, e["statement"], {
                    "trait_id": e["id"], "category": cat, "date": e["recorded_at"][:10],
                    "source": f"identity:{cat}", "authenticity": e["authenticity"]}))
        return out[:4]

    # ------------------------------------------------------------------ answer
    def _answer(self, message: str, allow_generation: bool = True) -> list[Segment]:
        ev = self.evidence(message)
        if not ev:
            return [Segment("UNKNOWN", t(self.lang, "unknown", name=self.name),
                            {"reason": "no_evidence"})]
        segs = list(ev)
        if allow_generation and self.backend.available() and "text" in self.viewer.modalities:
            interp = self._interpret(message, ev)
            if interp:
                segs.append(interp)
        return segs

    def _interpret(self, message: str, ev: list[Segment]) -> Segment | None:
        system = identity.render_prompt(self.spec) + (
            "\n\nAnswer the family member briefly in the documented voice, using ONLY the evidence "
            "provided. If the evidence does not answer the question, say so plainly. Do not "
            "invent memories, promises, approval or forgiveness. Do not ask them to come back. "
            + t(self.lang, "answer_in"))
        evidence_txt = "\n".join(f"- [{s.label}] {s.text}" for s in ev)
        prompt = f"Evidence:\n{evidence_txt}\n\nFamily member ({self.viewer.display_name}) asks: {message}"
        try:
            raw = self.backend.generate(system, prompt)
        except Exception as exc:  # local model down: stay extractive
            self.vault.audit(self.viewer.id, "talk.generation_failed", self.conversation_id,
                             {"error": str(exc)[:200]})
            return None
        clean, removed = safety.filter_generated(raw, " ".join(s.text for s in ev))
        if safety.ENGAGEMENT_PHRASES.search(clean):
            clean = safety.ENGAGEMENT_PHRASES.sub("", clean).strip()
        if not clean:
            return None
        return Segment("INTERPRETATION", clean, {"backend": self.backend.name,
                                                 "model": self.backend.model,
                                                 "persona_hash": identity.persona_hash(self.spec),
                                                 "removed_by_safety": len(removed)})

    def _finish(self, message: str, segs: list[Segment], flags: list[str]) -> Reply:
        self._turns += 1
        text = Reply(segs, flags, self.conversation_id, self.lang).render(self.name)
        with self.vault.tx() as c:
            c.execute("INSERT INTO messages(id, conversation_id, role, text, segments, created_at)"
                      " VALUES (?,?,?,?,?,?)", (new_id(), self.conversation_id, "family", message,
                                                "[]", utcnow()))
            c.execute("INSERT INTO messages(id, conversation_id, role, text, segments, created_at)"
                      " VALUES (?,?,?,?,?,?)", (new_id(), self.conversation_id, "representation",
                                                text, json.dumps([asdict(s) for s in segs],
                                                                 ensure_ascii=False), utcnow()))
        return Reply(segs, flags, self.conversation_id, self.lang)


def _terms(q: str) -> list[str]:
    return chronicle.query_terms(q)


def excerpt(body: str, terms: list[str], max_chars: int = 500) -> str:
    """A verbatim excerpt: whole sentences copied exactly from ``body``."""
    if len(body) <= max_chars:
        return body
    sentences = re.split(r"(?<=[.!?])\s+", body)
    scored = [(sum(term in s.lower() for term in terms), i) for i, s in enumerate(sentences)]
    best = max(scored)[1] if scored else 0
    start, out = best, []
    while start < len(sentences) and len(" ".join(out + [sentences[start]])) <= max_chars:
        out.append(sentences[start])
        start += 1
    text = " ".join(out) if out else body[:max_chars]
    return text if text in body else body[:max_chars]


def delete_my_conversations(vault: Vault, actor: Principal) -> int:
    """Family members own their transcripts and may delete them at any time."""
    ids = [r["id"] for r in vault.conn.execute(
        "SELECT id FROM conversations WHERE principal_id = ?", (actor.id,))]
    with vault.tx() as c:
        for cid in ids:
            c.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
            c.execute("DELETE FROM conversations WHERE id = ?", (cid,))
        vault.audit(actor.id, "talk.delete_history", actor.id, {"conversations": len(ids)})
    return len(ids)
