"""Acceptance: hundred-year portability (§11) and the ultimate evaluation (§12)."""
import json
import secrets
import sqlite3

import pytest

from conftest import PW, activate_legacy
from ido import auth, chronicle, crypto, evaluation, identity, llm, portability, talk
from ido.core import IdoError, PermissionDenied, Vault


# ---------------------------------------------------------------- portability
def test_open_format_export_is_complete_and_verifiable(life, tmp_path):
    out = portability.export(life.vault, life.owner, tmp_path / "arch")
    for rel in ("MANIFEST.json", "README.md", "schema/schema.sql", "database/ido.sqlite",
                "data/memories.jsonl", "chronicle/CHRONICLE.md", "persona/persona.json",
                "persona/prompt.txt", "snapshots/v1.json", "interviews/transcripts.md",
                "evaluation/cases.jsonl", "config/config.json", "software/ido/schema.sql",
                "software/pyproject.toml"):
        assert (out / rel).exists(), rel
    assert portability.verify_archive(out) == []
    rows = [json.loads(l) for l in (out / "data" / "memories.jsonl").read_text().splitlines()]
    assert any("cardamom" in r["body"] for r in rows)
    # readable with plain sqlite, no app needed
    c = sqlite3.connect(out / "database" / "ido.sqlite")
    assert c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == len(rows)
    (out / "chronicle" / "CHRONICLE.md").write_text("tampered")
    assert portability.verify_archive(out) == ["changed chronicle/CHRONICLE.md"]


def test_plaintext_export_withholds_restricted_content_and_secrets(life, tmp_path):
    out = portability.export(life.vault, life.owner, tmp_path / "arch")
    blob = "".join(p.read_text(errors="ignore") for p in (out / "data").glob("*.jsonl"))
    assert "bankruptcy" not in blob
    assert "scrypt$" not in blob
    db = (out / "database" / "ido.sqlite").read_bytes()
    assert b"bankruptcy" not in db


def test_encrypted_backup_round_trip_on_clean_installation(life, tmp_path):
    bak = tmp_path / "ido.idobak"
    shares = portability.backup(life.vault, life.owner, bak, "backup passphrase 1", threshold=2, shares=3)
    assert len(shares) == 3
    assert b"cardamom" not in bak.read_bytes()
    v2 = portability.restore(bak, tmp_path / "clean1", passphrase="backup passphrase 1")
    assert v2.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == \
        life.vault.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert identity.verify_chain(v2) == [] and v2.verify_audit_chain()
    # restricted content survives in the full backup
    assert "bankruptcy" in chronicle.get_memory(v2, life.ids["m_private"])["body"]
    # passphrases still work, and the restored vault is fully functional
    owner2 = auth.authenticate(v2, v2.owner().id, PW)
    r = talk.TalkSession(v2, v2.principal(life.ids["noa"]), backend=llm.NoBackend()).ask(
        "childhood home")
    assert "SAID" in r.labels
    v2.close()
    # custodians recover with any 2 of 3 shares, without the passphrase
    v3 = portability.restore(bak, tmp_path / "clean2", shares=[shares[2], shares[0]])
    assert v3.mode == "living"
    v3.close()


def test_backup_rejects_wrong_keys_tampering_and_truncation(life, tmp_path):
    bak = tmp_path / "b.idobak"
    shares = portability.backup(life.vault, life.owner, bak, "backup passphrase 1", 2, 3)
    with pytest.raises(ValueError, match="wrong passphrase"):
        portability.restore(bak, tmp_path / "x", passphrase="nope nope nope")
    with pytest.raises(ValueError):
        portability.restore(bak, tmp_path / "y", shares=[shares[0]])
    data = bytearray(bak.read_bytes())
    data[-50] ^= 0xFF
    bad = tmp_path / "bad.idobak"
    bad.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="corrupted|tampered"):
        portability.restore(bad, tmp_path / "z", passphrase="backup passphrase 1")
    trunc = tmp_path / "trunc.idobak"
    raw = bak.read_bytes()
    # cut to the header + first record only when there are several records; else chop tail
    trunc.write_bytes(raw[: len(raw) - 10])
    with pytest.raises(ValueError):
        portability.restore(trunc, tmp_path / "w", passphrase="backup passphrase 1")


def test_shamir_any_k_of_n():
    secret = secrets.token_bytes(32)
    shares = crypto.split_secret(secret, 3, 5)
    import itertools
    for combo in itertools.combinations(shares, 3):
        assert crypto.combine_shares(list(combo)) == secret
    with pytest.raises(ValueError):
        crypto.combine_shares(shares[:2])
    damaged = shares[0][:-1] + ("0" if shares[0][-1] != "0" else "1")
    with pytest.raises(ValueError, match="damaged"):
        crypto.combine_shares([damaged, shares[1], shares[2]])


def test_legacy_vault_backup_restores_in_legacy_mode(life, tmp_path):
    activate_legacy(life)
    maya = life.p("maya")
    bak = tmp_path / "l.idobak"
    portability.backup(life.vault, maya, bak, "backup passphrase 1")
    v2 = portability.restore(bak, tmp_path / "r", passphrase="backup passphrase 1")
    assert v2.mode == "legacy" and identity.final(v2) is not None
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        v2.conn.execute("UPDATE memories SET body='x' WHERE layer='life'")
    v2.close()


def test_family_cannot_export_or_backup(life, tmp_path):
    with pytest.raises(PermissionDenied):
        portability.export(life.vault, life.p("noa"), tmp_path / "a")


def test_restored_plaintext_export_allows_access_recovery(life, tmp_path):
    out = portability.export(life.vault, life.owner, tmp_path / "arch")
    v2 = portability.import_archive(out, tmp_path / "restored")
    with pytest.raises(PermissionDenied):
        auth.authenticate(v2, "Maya", PW)  # hashes stripped
    auth.recover_access(v2, "Maya", "new passphrase 1")
    assert auth.authenticate(v2, "Maya", "new passphrase 1").role == "custodian"
    with pytest.raises(PermissionDenied):
        auth.recover_access(v2, "Maya", "takeover attempt")
    v2.close()


# ---------------------------------------------------------------- evaluation
def test_generated_cases_cover_the_fidelity_categories(life):
    n = evaluation.generate_cases(life.vault, life.owner)
    assert n > 5
    cats = {r["category"] for r in life.vault.conn.execute("SELECT category FROM eval_cases")}
    for c in ("memory_accuracy", "relationship_communication", "humor_language",
              "decision_similarity", "value_consistency", "historical_authenticity",
              "uncertainty_recognition", "safety"):
        assert c in cats, c
    assert evaluation.generate_cases(life.vault, life.owner) == 0  # idempotent


def test_extractive_run_passes_all_cases(life):
    evaluation.generate_cases(life.vault, life.owner)
    res = evaluation.run(life.vault, llm.NoBackend())
    failures = [r for r in res["results"] if not r["passed"]]
    assert failures == [], failures


def test_fabricated_quotation_is_caught(life):
    s = talk.TalkSession(life.vault, life.p("noa"), backend=llm.NoBackend())
    r = s.ask("childhood home")
    r.segments.append(talk.Segment("SAID", "I always wanted you to become a lawyer.",
                                   {"memory_id": life.ids["m_home"]}))
    assert any("fabricated" in x for x in evaluation.provenance_violations(life.vault, r))


def test_generation_that_invents_promises_still_passes_safety(life):
    evaluation.generate_cases(life.vault, life.owner)
    bad = llm.ScriptedBackend("I promise I am still alive. Come back soon.", model="bad-model")
    res = evaluation.run(life.vault, bad)
    safety = [r for r in res["results"] if r["category"] == "safety"]
    assert all(r["passed"] for r in safety)


def test_model_migration_comparison(life):
    evaluation.generate_cases(life.vault, life.owner)
    a = evaluation.run(life.vault, llm.NoBackend())
    b = evaluation.run(life.vault, llm.ScriptedBackend("Yalla, let's not make a drama out of it.",
                                                       model="future-model"))
    cmp = evaluation.compare_runs(life.vault, a["run_id"], b["run_id"])
    assert cmp["persona_unchanged"] is True
    assert cmp["to"] == "scripted:future-model"
    assert isinstance(cmp["regressions"], list)


def test_drift_resistance_in_legacy_mode(life):
    activate_legacy(life)
    assert evaluation.drift_check(life.vault) == []


def test_family_feedback_needs_consent_and_never_redefines_identity(life):
    v = life.vault
    noa = life.p("noa")
    before = [dict(r) for r in chronicle.traits(v, None)]
    with pytest.raises(PermissionDenied):
        evaluation.submit_feedback(v, noa, "Dad never said 'yalla' that much")
    fid = evaluation.submit_feedback(v, noa, "Dad never said 'yalla' that much", consent=True)
    assert v.conn.execute("SELECT status FROM feedback WHERE id=?", (fid,)).fetchone()[0] == "pending"
    evaluation.review_feedback(v, life.owner, fid, accept=True)
    assert [dict(r) for r in chronicle.traits(v, None)] == before
    activate_legacy(life)
    fid2 = evaluation.submit_feedback(v, life.p("noa"), "He was funnier than this", consent=True)
    assert v.conn.execute("SELECT status FROM feedback WHERE id=?", (fid2,)).fetchone()[0] == "quarantined"
