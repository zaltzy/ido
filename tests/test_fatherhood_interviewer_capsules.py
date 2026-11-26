"""Acceptance: fatherhood engine (§3), lifelong interviewer (§4), time capsules (§5)."""
import datetime as dt
import sqlite3

import pytest

from conftest import activate_legacy
from ido import auth, capsules, chronicle, interviewer, media
from ido.core import IdoError, IntegrityError, PermissionDenied


# ---------------------------------------------------------------- fatherhood
def test_each_child_has_an_individual_relationship_model(life):
    cov = interviewer.coverage(life.vault)
    assert set(cov["children"]) == {"Noa", "Eli"}
    assert cov["children"]["Noa"]["birth_story"] == 1
    assert cov["children"]["Noa"]["private_joke"] == 1
    assert cov["children"]["Eli"]["birth_story"] == 0


def test_interviewer_asks_child_specific_questions(life):
    cands = interviewer.candidate_questions(life.vault)
    prio = {q.text: p for p, q in cands}
    eli_birth = next(t for t in prio if t.startswith("Tell the story") and "Eli" in t)
    noa_birth = next(t for t in prio if t.startswith("Tell the story") and "Noa" in t)
    # Noa's birth story is documented, Eli's is not: Eli's ranks higher
    assert prio[eli_birth] > prio[noa_birth]


def test_child_answers_are_linked_to_that_child_with_facet(life):
    v, owner = life.vault, life.owner
    q = next(q for _, q in interviewer.candidate_questions(v) if "Eli" in q.text and "born" in q.text)
    interviewer._insert(v, q, 100, None)
    mid, _ = interviewer.answer(v, owner, q.id, "Eli arrived early, on a snowy morning, and "
                                "screamed louder than any baby on the ward.")
    facets = {(p["name"], p["facet"]) for p in chronicle.memory_people(v, mid)}
    assert ("Eli", "birth_story") in facets


# ---------------------------------------------------------------- interviewer
def test_next_question_targets_undocumented_areas(life):
    q = interviewer.next_question(life.vault, life.owner)
    cov = interviewer.coverage(life.vault)
    assert q is not None
    documented = {t for t, n in cov["themes"].items() if n >= 2}
    assert q.theme not in documented or q.person_id


def test_answers_are_stored_verbatim_as_original_statements(life):
    v, owner = life.vault, life.owner
    q = interviewer.next_question(v, owner)
    text = "My father taught me to fix bicycles with nothing but a spoon and patience."
    mid, follow = interviewer.answer(v, owner, q.id, text, date_text="1988")
    r = chronicle.get_memory(v, mid)
    assert r["body"] == text and r["authenticity"] == "original_statement"
    assert r["source_type"] == "interview"
    assert follow, "short answers produce storytelling follow-ups"
    assert any("take me back" in f.text for f in follow)


def test_follow_ups_ask_about_new_people_and_feelings(life):
    v, owner = life.vault, life.owner
    q = interviewer.ask_custom(v, owner, "Tell me about your first job.")
    _, follow = interviewer.answer(v, owner, q.id, "I worked for Shlomo at the bakery and I was "
                                   "terrified of the ovens every single morning for a year.")
    texts = " ".join(f.text for f in follow)
    assert "Shlomo" in texts and "terrified" in texts


def test_follow_up_depth_is_capped(life):
    v, owner = life.vault, life.owner
    q = interviewer.ask_custom(v, owner, "Start")
    for _ in range(5):
        _, follow = interviewer.answer(v, owner, q.id, "short")
        if not follow:
            break
        q = follow[0]
    assert follow == []


def test_coverage_dashboard_has_no_fake_completeness_score(life):
    cov = interviewer.coverage(life.vault)
    flat = repr(cov).lower()
    assert "percent" not in flat and "complete" not in flat and "score" not in flat
    md = interviewer.render_dashboard(cov)
    assert "%" not in md
    assert "not a measure of a person" in md
    assert "undocumented" in md


def test_journal_and_voice_entries(life, tmp_path):
    v, owner = life.vault, life.owner
    jid = interviewer.journal(v, owner, "Today Eli asked why the sea is salty.")
    assert chronicle.get_memory(v, jid)["authenticity"] == "original_statement"
    wav = tmp_path / "v.wav"
    wav.write_bytes(b"RIFF fake voice note")
    vid = interviewer.voice_entry(v, owner, str(wav), "Voice note about the sea",
                                  transcript="The sea is salty because of the rocks, I told him.")
    r = chronicle.get_memory(v, vid)
    assert r["authenticity"] == "original_recording" and r["media_id"]
    assert media.get(v, r["media_id"])["transcript_source"] == "owner"


# ---------------------------------------------------------------- capsules
def _capsule(life, **kw):
    args = dict(title="For your wedding day", occasion="wedding", recipient_id=life.ids["noa"],
                body_text="Noush — dance badly, and on purpose.", release_type="event",
                release_event="Noa's wedding")
    args.update(kw)
    return capsules.create(life.vault, life.owner, **args)


def test_only_the_subject_creates_capsules(life):
    with pytest.raises(PermissionDenied):
        capsules.create(life.vault, life.p("maya"), title="x", occasion="other",
                        recipient_id=life.ids["noa"], body_text="fake message")


def test_sealed_capsules_are_immutable_and_verified(life):
    v = life.vault
    cid = _capsule(life)
    capsules.seal(v, life.owner, cid)
    assert capsules.verify(v, cid)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        v.conn.execute("UPDATE capsules SET body_text = 'forged' WHERE id = ?", (cid,))
    with pytest.raises(PermissionDenied):
        capsules.edit_draft(v, life.owner, cid, body_text="changed")


def test_unsealed_drafts_are_never_delivered(life):
    v = life.vault
    cid = _capsule(life)
    activate_legacy(life)
    with pytest.raises(IdoError):
        capsules.release(v, life.p("maya"), cid, "wedding happened")
    assert capsules.available_for(v, life.p("noa")) == []


def test_event_release_then_recipient_chooses(life):
    v = life.vault
    cid = _capsule(life)
    capsules.seal(v, life.owner, cid)
    activate_legacy(life)
    noa = life.p("noa")
    assert capsules.available_for(v, noa) == []
    capsules.release(v, life.p("maya"), cid, "Noa got married")
    items = capsules.available_for(v, noa)
    assert items[0]["occasion"] == "wedding" and "title" not in items[0]
    assert capsules.notifications(v, noa) == []  # not opted in: no notices at all
    auth.set_capsule_notifications(v, noa, True)
    assert "no rush" in capsules.notifications(v, v.principal(noa.id))[0]
    capsules.respond(v, noa, cid, "decline")
    capsules.respond(v, noa, cid, "reconsider")
    c = capsules.open_capsule(v, noa, cid)
    assert c["text"].startswith("Noush") and c["authentic"]
    with pytest.raises(PermissionDenied):
        capsules.open_capsule(v, life.p("maya"), cid)


def test_date_release(life):
    v = life.vault
    cid = _capsule(life, release_type="date", release_date="2030-09-10", occasion="birthday",
                   release_event=None)
    capsules.seal(v, life.owner, cid)
    assert capsules.release_due(v, on="2030-09-09") == []
    assert capsules.release_due(v, on="2030-09-10") == [cid]


def test_minor_needs_guardian_and_age(life):
    v = life.vault
    cid = _capsule(life, recipient_id=life.ids["eli"], occasion="birthday", min_age=0)
    capsules.seal(v, life.owner, cid)
    capsules.release(v, life.owner, cid, "Eli's birthday")
    eli = life.p("eli")
    with pytest.raises(PermissionDenied, match="guardian"):
        capsules.open_capsule(v, eli, cid)
    capsules.guardian_approve(v, life.p("maya"), cid)
    assert capsules.open_capsule(v, eli, cid)["text"]
    cid2 = _capsule(life, recipient_id=life.ids["eli"], occasion="military_service", min_age=18)
    capsules.seal(v, life.owner, cid2)
    capsules.release(v, life.owner, cid2, "enlisted")
    capsules.guardian_approve(v, life.p("maya"), cid2)
    with pytest.raises(PermissionDenied, match="18"):
        capsules.open_capsule(v, eli, cid2)


def test_capsule_with_corrupted_recording_fails_authenticity(life, tmp_path):
    v = life.vault
    f = tmp_path / "msg.wav"
    f.write_bytes(b"RIFF original message")
    mid = media.ingest(v, life.owner, f)
    cid = _capsule(life, media_id=mid, body_text="")
    capsules.seal(v, life.owner, cid)
    capsules.release(v, life.owner, cid, "now")
    p = media.path_of(v, media.get(v, mid))
    p.chmod(0o644)
    p.write_bytes(b"RIFF tampered")
    with pytest.raises(IntegrityError):
        capsules.open_capsule(v, life.p("noa"), cid)
