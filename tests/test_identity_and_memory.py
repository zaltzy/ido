"""Acceptance: persistent identity & memory (§1, §2, §7, §8)."""
import json
import sqlite3

import pytest

from ido import chronicle, identity
from ido.chronicle import MemoryInput
from ido.core import IdoError, PermissionDenied


def test_every_memory_records_source_date_people_permissions_confidence_authenticity(life):
    r = chronicle.get_memory(life.vault, life.ids["m_noa_birth"])
    for col in ("source_type", "source_ref", "date_start", "date_precision", "visibility",
                "confidence", "authenticity", "content_hash"):
        assert r[col] not in (None, "")
    assert [p["name"] for p in chronicle.memory_people(life.vault, r["id"])] == ["Noa"]


def test_memory_without_source_is_rejected(life):
    with pytest.raises(IdoError, match="source"):
        chronicle.add_memory(life.vault, life.owner, MemoryInput(
            title="x", body="y", source_type="", source_ref=""))


def test_generated_content_never_enters_life_record(life):
    with pytest.raises(IdoError):
        chronicle.add_memory(life.vault, life.owner, MemoryInput(
            title="x", body="I probably loved fishing", source_type="ai", source_ref="model",
            authenticity="generated_interpretation"))
    # also enforced by the database itself
    with pytest.raises(sqlite3.IntegrityError):
        life.vault.conn.execute(
            "INSERT INTO memories(id, layer, title, body, authenticity, source_type, source_ref,"
            " created_at, content_hash) VALUES ('x','life','t','b','generated_interpretation','a','b','now','h')")


def test_third_party_account_requires_attribution(life):
    with pytest.raises(IdoError, match="who told"):
        chronicle.add_third_party_account(life.vault, life.owner, MemoryInput(
            title="story", body="he once...", source_type="family", source_ref="x"))


def test_only_the_subject_writes_the_life_record(life):
    with pytest.raises(PermissionDenied):
        chronicle.add_memory(life.vault, life.p("maya"), MemoryInput(
            title="x", body="y", source_type="a", source_ref="b"))


def test_snapshots_are_immutable_in_sql(life):
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        life.vault.conn.execute("UPDATE identity_snapshots SET label = 'hacked'")
    with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
        life.vault.conn.execute("DELETE FROM identity_snapshots")


def test_snapshot_chain_verifies_and_detects_tampering(life):
    v = life.vault
    assert identity.verify_chain(v) == []
    sid = life.ids["s_40"]
    with v.tx():
        with v.authorized_mutation("identity_snapshots", sid, "test tamper"):
            v.conn.execute("UPDATE identity_snapshots SET content = replace(content, 'truth', 'lies')"
                           " WHERE id = ?", (sid,))
    assert identity.verify_chain(v)  # problems reported


def test_opinion_changes_are_preserved_as_history(life):
    v = life.vault
    rows = {r["id"]: r for r in chronicle.traits(v, None)}
    assert rows[life.ids["t_remote"]]["status"] == "revised"
    assert rows[life.ids["t_remote2"]]["supersedes"] == life.ids["t_remote"]
    then = identity.content(identity.get_snapshot(v, "age 40"))
    now = identity.content(identity.latest(v))
    assert any("fad" in e["statement"] for e in then["identity"]["opinion"])
    assert not any("fad" in e["statement"] for e in now["identity"]["opinion"])
    assert any("good for families" in e["statement"] for e in now["identity"]["opinion"])


def test_historical_snapshot_never_contains_later_beliefs(life):
    then = identity.content(identity.get_snapshot(life.vault, "age 40"))
    assert "good for families" not in json.dumps(then)


def test_imperfections_and_contradictions_are_kept(life):
    spec = identity.persona_spec(life.vault, identity.latest(life.vault))
    assert spec["identity"]["contradiction"][0]["statement"].startswith("Preaches patience")
    assert "Contradictions (keep them)" in identity.render_prompt(spec)


def test_owner_can_correct_snapshot_fact_with_trail(life):
    v = life.vault
    identity.correct_snapshot(v, life.owner, life.ids["s_now"], "facts.preferred_name", "Idoo",
                              "factual", "typo fix")
    assert identity.content(identity.latest(v))["facts"]["preferred_name"] == "Idoo"
    assert identity.verify_chain(v) == []
    assert v.conn.execute("SELECT COUNT(*) FROM snapshot_corrections").fetchone()[0] == 1


def test_identity_entries_cannot_be_rewritten_only_removed_for_privacy(life):
    v = life.vault
    with pytest.raises(PermissionDenied):
        identity.correct_snapshot(v, life.owner, life.ids["s_now"],
                                  f"identity.value.{life.ids['t_honesty']}", "Lie freely",
                                  "factual", "rewrite")
    identity.correct_snapshot(v, life.owner, life.ids["s_now"],
                              f"identity.value.{life.ids['t_honesty']}", None,
                              "privacy_deletion", "owner request")
    assert identity.content(identity.latest(v))["identity"]["value"] == []


def test_memory_corrections_are_traceable(life):
    v = life.vault
    chronicle.correct_memory(v, life.owner, life.ids["m_home"], date_text="around 1986",
                             reason="checked with my sister")
    ev = v.conn.execute("SELECT details FROM audit_log WHERE action='memory.correct'").fetchone()
    assert json.loads(ev["details"])["previous"]["date_text"] == "around 1987"


def test_persona_prompt_is_provider_independent(life):
    txt = identity.render_prompt(identity.persona_spec(life.vault, identity.latest(life.vault)))
    for vendor in ("Anthropic", "OpenAI", "Claude", "GPT", "Gemini", "Google", "Microsoft"):
        assert vendor not in txt
    assert "not alive" in txt


def test_audit_log_is_append_only_and_chained(life):
    v = life.vault
    assert v.verify_audit_chain()
    with pytest.raises(sqlite3.IntegrityError):
        v.conn.execute("DELETE FROM audit_log")
    with pytest.raises(sqlite3.IntegrityError):
        v.conn.execute("UPDATE audit_log SET action = 'x'")


def test_privacy_deletion_erases_bytes_from_disk(life):
    v = life.vault
    chronicle.delete_memory(v, life.owner, life.ids["m_army"], "subject asked")
    r = chronicle.get_memory(v, life.ids["m_army"])
    assert r["deleted_at"] and "patrol" not in r["body"]
    raw = b"".join(p.read_bytes() for p in v.path.glob("ido.sqlite*"))
    assert b"never told" not in raw
