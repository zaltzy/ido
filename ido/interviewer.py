"""The Lifelong Interviewer.

Discovers undocumented parts of the subject's life by measuring coverage
(themes x life periods x people x per-child facets), choosing the least
documented area, and asking a story-inviting question. Answers are stored
verbatim as the subject's own words (``original_statement``) and produce
follow-up questions that dig for detail, people, feelings and places.

Coverage is reported as plain counts. There is deliberately no
"percentage of you captured": a person cannot be measured that way.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from importlib import resources

from . import auth, chronicle, i18n, llm
from .i18n import t
from .core import IdoError, Principal, Vault, age_on, jl, new_id, utcnow

EMOTION_WORDS = set("""afraid angry anxious ashamed proud happy sad scared lonely loved hurt
grateful guilty jealous excited nervous embarrassed relieved heartbroken furious calm miserable
joy joyful grief cried crying laughed terrified frightened worried desperate humiliated hopeful
hopeless devastated thrilled overjoyed bitter resentful regret regretted peaceful confused
helpless betrayed panicked elated depressed shocked""".split())

SESSION_LENGTH = {"daily": 1, "extended": 8, "journal": 0, "voice": 1}


def bank(lang: str = "en") -> dict:
    name = "data/question_bank.he.json" if lang == "he" else "data/question_bank.json"
    return json.loads(resources.files("ido").joinpath(name).read_text(encoding="utf-8"))


@dataclass
class Question:
    id: str
    text: str
    theme: str
    period: str | None
    person_id: str | None
    origin: str
    follow_up_of: str | None = None


def start_session(vault: Vault, actor: Principal, kind: str = "daily") -> str:
    auth.require_owner(vault, actor, "be interviewed")
    if kind not in SESSION_LENGTH:
        raise IdoError(f"session kind must be one of {list(SESSION_LENGTH)}")
    sid = new_id()
    with vault.tx() as c:
        c.execute("INSERT INTO interview_sessions(id, kind, started_at) VALUES (?,?,?)",
                  (sid, kind, utcnow()))
    return sid


def end_session(vault: Vault, session_id: str) -> None:
    with vault.tx() as c:
        c.execute("UPDATE interview_sessions SET ended_at = ? WHERE id = ?", (utcnow(), session_id))


# ---------------------------------------------------------------------- coverage
def coverage(vault: Vault) -> dict:
    """Counts of documented material, by theme, period, person and child facet,
    plus the open (unresolved) questions. No completeness score."""
    s = vault.subject()
    rows = vault.conn.execute(
        "SELECT id, themes, period FROM memories WHERE layer = 'life' AND deleted_at IS NULL"
    ).fetchall()
    themes = {t: 0 for t in chronicle.THEMES}
    periods = {p: 0 for p in chronicle.life_periods(s["birth_date"], s["death_date"])}
    for r in rows:
        for t in jl(r["themes"]):
            themes[t] = themes.get(t, 0) + 1
        if r["period"]:
            periods[r["period"]] = periods.get(r["period"], 0) + 1
    people = {}
    for p in chronicle.people(vault):
        n = vault.conn.execute(
            "SELECT COUNT(DISTINCT mp.memory_id) AS n FROM memory_people mp JOIN memories m"
            " ON m.id = mp.memory_id WHERE mp.person_id = ? AND m.layer = 'life'"
            " AND m.deleted_at IS NULL", (p["id"],)).fetchone()["n"]
        people[p["name"]] = n
    child_facets = {}
    for ch in chronicle.children(vault):
        facets = {f: 0 for f in chronicle.FATHERHOOD_FACETS}
        for r in vault.conn.execute(
                "SELECT mp.facet, COUNT(*) AS n FROM memory_people mp JOIN memories m"
                " ON m.id = mp.memory_id WHERE mp.person_id = ? AND m.deleted_at IS NULL"
                " GROUP BY mp.facet", (ch["id"],)):
            if r["facet"] in facets:
                facets[r["facet"]] = r["n"]
        caps = vault.conn.execute(
            "SELECT COUNT(*) AS n FROM capsules c JOIN principals p ON p.id = c.recipient_id"
            " WHERE p.person_id = ? AND c.status != 'draft'", (ch["id"],)).fetchone()["n"]
        facets["time_capsules"] = caps
        child_facets[ch["name"]] = facets
    trait_counts = {c: 0 for c in chronicle.TRAIT_CATEGORIES}
    for r in vault.conn.execute(
            "SELECT category, COUNT(*) AS n FROM traits WHERE status = 'current' GROUP BY category"):
        trait_counts[r["category"]] = r["n"]
    media_counts = {r["kind"]: r["n"] for r in vault.conn.execute(
        "SELECT kind, COUNT(*) AS n FROM media WHERE derived_from IS NULL GROUP BY kind")}
    open_q = vault.conn.execute(
        "SELECT id, text, theme FROM interview_questions WHERE status IN ('open','deferred')"
        " ORDER BY priority DESC, created_at").fetchall()
    return {
        "memories": len(rows),
        "themes": themes,
        "periods": periods,
        "people": people,
        "children": child_facets,
        "traits": trait_counts,
        "media": media_counts,
        "open_questions": [dict(r) for r in open_q],
        "undocumented_themes": [t for t, n in themes.items() if n == 0],
        "undocumented_periods": [p for p, n in periods.items() if n == 0],
    }


# ---------------------------------------------------------------------- question selection
def _asked_texts(vault: Vault) -> set[str]:
    return {r["text"] for r in vault.conn.execute("SELECT text FROM interview_questions")}


def _insert(vault: Vault, q: Question, priority: int, session_id: str | None) -> Question:
    with vault.tx() as c:
        c.execute("INSERT INTO interview_questions(id, text, theme, period, person_id, follow_up_of,"
                  " origin, priority, session_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (q.id, q.text, q.theme, q.period, q.person_id, q.follow_up_of, q.origin,
                   priority, session_id, utcnow()))
    return q


def candidate_questions(vault: Vault) -> list[tuple[int, Question]]:
    """Score possible next questions; lower coverage = higher priority."""
    cov = coverage(vault)
    b = bank(i18n.vault_lang(vault))
    asked = _asked_texts(vault)
    out: list[tuple[int, Question]] = []
    for theme, qs in b["themes"].items():
        n = cov["themes"].get(theme, 0)
        for text in qs:
            if text not in asked:
                out.append((100 - min(n, 10) * 8, Question(new_id(), text, theme, None, None, "bank")))
                break
    for ch in chronicle.children(vault):
        facets = cov["children"].get(ch["name"], {})
        for facet, tmpl in b["per_child"].items():
            text = tmpl.format(child=ch["name"])
            if text not in asked:
                n = facets.get(facet, 0)
                out.append((105 - min(n, 10) * 10,
                            Question(new_id(), text, "fatherhood", None, ch["id"], "gap")))
    for p in chronicle.people(vault):
        if p["is_child"]:
            continue
        n = cov["people"].get(p["name"], 0)
        for tmpl in b["per_person"]:
            text = tmpl.format(person=p["name"])
            if text not in asked:
                out.append((90 - min(n, 10) * 9,
                            Question(new_id(), text, "relationships", None, p["id"], "gap")))
                break
    for period, n in cov["periods"].items():
        phrases = b.get("period_phrases", {})
        label = phrases.get(period) or period.replace("_", " ")
        for tmpl in b["per_period"]:
            text = tmpl.format(decade=label, when=label)
            if text not in asked:
                out.append((95 - min(n, 10) * 9, Question(new_id(), text, "everyday_life", period,
                                                          None, "gap")))
                break
    out.sort(key=lambda x: -x[0])
    return out


def next_question(vault: Vault, actor: Principal, session_id: str | None = None) -> Question | None:
    """Return the next question: open follow-ups first, then the biggest gap."""
    auth.require_owner(vault, actor, "be interviewed")
    row = vault.conn.execute(
        "SELECT * FROM interview_questions WHERE status = 'open' ORDER BY priority DESC,"
        " created_at LIMIT 1").fetchone()
    if row is not None and row["origin"] == "follow_up":
        q = _row_q(row)
    else:
        cands = candidate_questions(vault)
        if row is not None and (not cands or row["priority"] >= cands[0][0]):
            q = _row_q(row)
        elif cands:
            prio, q = cands[0]
            _insert(vault, q, prio, session_id)
        else:
            return None
    with vault.tx() as c:
        c.execute("UPDATE interview_questions SET asked_at = ?, session_id = COALESCE(session_id, ?)"
                  " WHERE id = ?", (utcnow(), session_id, q.id))
    return q


def _row_q(row: sqlite3.Row) -> Question:
    return Question(row["id"], row["text"], row["theme"], row["period"], row["person_id"],
                    row["origin"], row["follow_up_of"])


def ask_custom(vault: Vault, actor: Principal, text: str, theme: str = "everyday_life") -> Question:
    auth.require_owner(vault, actor, "add interview questions")
    return _insert(vault, Question(new_id(), text, theme, None, None, "owner"), 80, None)


# ---------------------------------------------------------------------- answering
def answer(vault: Vault, actor: Principal, question_id: str, text: str, *,
           date_text: str = "", date_start: str | None = None, date_precision: str = "unknown",
           people: list[tuple[str, str]] | None = None, visibility: str = "family",
           min_age: int = 0, extra_themes: list[str] | None = None,
           media_id: str | None = None) -> tuple[str, list[Question]]:
    """Store the answer verbatim and return (memory_id, follow-up questions)."""
    auth.require_owner(vault, actor, "answer interview questions")
    row = vault.conn.execute("SELECT * FROM interview_questions WHERE id = ?",
                             (question_id,)).fetchone()
    if row is None:
        raise IdoError("unknown question")
    ppl = list(people or [])
    if row["person_id"] and not any(p == row["person_id"] for p, _ in ppl):
        facet = _facet_for(row["text"]) if _is_child(vault, row["person_id"]) else "involved"
        ppl.append((row["person_id"], facet))
    themes = sorted({row["theme"], *(extra_themes or [])})
    m = chronicle.MemoryInput(
        title=row["text"][:120], body=text, source_type="interview",
        source_ref=f"question:{question_id}", authenticity="original_recording" if media_id
        else "original_statement", date_text=date_text, date_start=date_start,
        date_precision=date_precision, themes=themes, people=ppl, visibility=visibility,
        min_age=min_age, media_id=media_id, period=row["period"])
    mid = chronicle.add_memory(vault, actor, m)
    with vault.tx() as c:
        c.execute("UPDATE interview_questions SET status = 'answered', answer_memory = ? WHERE id = ?",
                  (mid, question_id))
    follow = follow_ups(vault, actor, row, text)
    return mid, follow


def _is_child(vault: Vault, person_id: str) -> bool:
    r = vault.conn.execute("SELECT is_child FROM people WHERE id = ?", (person_id,)).fetchone()
    return bool(r and r["is_child"])


def _facet_for(question_text: str) -> str:
    for lang in i18n.LANGS:
        for facet, tmpl in bank(lang)["per_child"].items():
            prefix = tmpl.split("{child}")[0]
            if question_text.startswith(prefix):
                return facet
    return "shared_experience"


def follow_ups(vault: Vault, actor: Principal, qrow: sqlite3.Row, answer_text: str) -> list[Question]:
    """Rule-based follow-ups that encourage storytelling; optionally adds one
    from a local model. Depth is capped at 3 to avoid interrogation."""
    depth, parent = 0, qrow
    while parent is not None and parent["follow_up_of"]:
        depth += 1
        parent = vault.conn.execute("SELECT * FROM interview_questions WHERE id = ?",
                                    (parent["follow_up_of"],)).fetchone()
    if depth >= 3:
        return []
    lang = i18n.text_lang(answer_text, i18n.vault_lang(vault))
    words = re.findall(r"[\w']+", answer_text)
    lower = {w.lower() for w in words}
    texts: list[str] = []
    known = {p["name"].lower() for p in chronicle.people(vault)}
    for p in chronicle.people(vault):
        known |= {n.lower() for n in jl(p["nicknames"])}
    sentence_starts = {m.group(1) for m in re.finditer(r"(?:^|[.!?]\s+)([A-Z][a-z]+)", answer_text)}
    names = [w for w in words if w[:1].isupper() and len(w) > 2 and w.lower() not in known
             and w not in sentence_starts and w.lower() not in _COMMON_CAPS]
    for name in list(dict.fromkeys(names))[:1]:
        texts.append(t(lang, "fu_person", who=name))
    if lang == "he":
        # Hebrew has no capital letters: ask about people when the story mentions others
        if not names and len(words) >= 12 and re.search(
                r"(חבר|חברה|סבא|סבתא|דוד|דודה|מורה|שכן|שכנה|אח|אחות|בן דוד|בת דודה|מפקד|בוס)", answer_text):
            texts.append(t(lang, "fu_people_generic"))
        stripped = {w[1:] for w in lower if len(w) > 3} | lower
        feelings = [e for e in i18n.HEBREW_EMOTIONS if e in stripped]
    else:
        feelings = sorted(lower & EMOTION_WORDS)
    if feelings:
        texts.append(t(lang, "fu_feeling", feeling=feelings[0]))
    if len(words) < 40:
        texts.append(t(lang, "fu_scene"))
    if re.search(r"\b(19|20)\d{2}\b", answer_text):
        texts.append(t(lang, "fu_year"))
    if not feelings:
        texts.append(t(lang, "fu_change"))
    backend = llm.backend_from_config(vault)
    if backend.available() and len(texts) < 3:
        gen = backend.generate(t(lang, "llm_followup"),
                               f"Question: {qrow['text']}\nAnswer: {answer_text}")
        gen = (gen or "").strip().split("\n")[0]
        if gen.endswith("?") and len(gen) < 240:
            texts.append(gen)
    out = []
    for i, text in enumerate(texts[:3]):
        q = Question(new_id(), text, qrow["theme"], qrow["period"], qrow["person_id"], "follow_up",
                     qrow["id"])
        out.append(_insert(vault, q, 120 - depth * 10 - i, qrow["session_id"]))
    return out


_COMMON_CAPS = set("""i i'm i've i'd the a and but we she he they it my our when then there
that this what so because after before one monday tuesday wednesday thursday friday saturday
sunday january february march april may june july august september october november december
dad mom mum mother father grandma grandpa""".split())


def skip(vault: Vault, actor: Principal, question_id: str, defer: bool = False) -> None:
    auth.require_owner(vault, actor, "skip questions")
    with vault.tx() as c:
        c.execute("UPDATE interview_questions SET status = ? WHERE id = ?",
                  ("deferred" if defer else "skipped", question_id))
        if defer:
            c.execute("UPDATE interview_questions SET priority = priority - 30 WHERE id = ?",
                      (question_id,))


def journal(vault: Vault, actor: Principal, text: str, title: str | None = None,
            themes: list[str] | None = None, visibility: str = "family",
            date_start: str | None = None) -> str:
    """Spontaneous journaling: stored verbatim, dated today unless given."""
    from .core import today
    d = date_start or today()
    m = chronicle.MemoryInput(
        title=title or t(i18n.vault_lang(vault), "journal_title", date=d), body=text, source_type="journal", source_ref=d,
        authenticity="original_statement", date_text=d, date_start=d, date_end=d,
        date_precision="day", themes=themes or ["everyday_life"], visibility=visibility)
    return chronicle.add_memory(vault, actor, m)


def voice_entry(vault: Vault, actor: Principal, audio_path: str, title: str,
                transcript: str | None = None, question_id: str | None = None,
                themes: list[str] | None = None) -> str:
    """A voice recording: the original audio is preserved; a transcript (typed
    by the subject or machine-made) is attached and labelled as such."""
    from . import media as media_mod
    from .core import today
    mid = media_mod.ingest(vault, actor, audio_path, description=title, recorded_at=today(),
                           authenticity="original_recording", likeness=True,
                           transcript=transcript, transcript_source="owner" if transcript else None)
    if transcript is None:
        transcript = media_mod.transcribe(vault, actor, mid)
    body = transcript or f"[original audio recording: {title}; not yet transcribed]"
    if question_id:
        memory_id, _ = answer(vault, actor, question_id, body, media_id=mid,
                              extra_themes=themes)
        return memory_id
    m = chronicle.MemoryInput(title=title, body=body, source_type="recording", source_ref=mid,
                              authenticity="original_recording", date_start=today(),
                              date_precision="day", themes=themes or ["everyday_life"],
                              media_id=mid)
    return chronicle.add_memory(vault, actor, m)


def render_dashboard(cov: dict, lang: str = "en") -> str:
    L = lambda k: t(lang, k)  # noqa: E731
    und = f"   ← {L('dash_undocumented')}"
    lines = [f"# {L('dash_title')}", "", L("dash_note"), "",
             f"{L('dash_memories')}: {cov['memories']}", "", f"## {L('dash_themes')}"]
    for th, n in cov["themes"].items():
        lines.append(f"- {i18n.label(lang, 'theme', th)}: {n}" + (und if n == 0 else ""))
    lines += ["", f"## {L('dash_periods')}"]
    for p, n in cov["periods"].items():
        lines.append(f"- {i18n.label(lang, 'period', p)}: {n}" + (und if n == 0 else ""))
    if cov["people"]:
        lines += ["", f"## {L('dash_people')}"]
        lines += [f"- {name}: {n}" for name, n in cov["people"].items()]
    for child, facets in cov["children"].items():
        lines += ["", f"## {child}"]
        lines += [f"- {i18n.label(lang, 'facet', f)}: {n}" for f, n in facets.items()]
    lines += ["", f"## {L('dash_traits')}"]
    lines += [f"- {i18n.label(lang, 'trait', c)}: {n}" for c, n in cov["traits"].items()]
    if cov["media"]:
        lines += ["", f"## {L('dash_media')}"]
        lines += [f"- {k}: {n}" for k, n in cov["media"].items()]
    lines += ["", f"## {L('dash_open')} ({len(cov['open_questions'])})"]
    lines += [f"- {q['text']}" for q in cov["open_questions"][:20]]
    return "\n".join(lines)
