"""Acceptance: dual lifecycle, legacy activation, estate (§1, §9, §10)."""
import datetime as dt
import sqlite3

import pytest

from conftest import PW, activate_legacy
from ido import auth, chronicle, estate, identity, representative, talk
from ido.chronicle import MemoryInput
from ido.core import LEGACY, LIVING, IdoError, ModeError, PermissionDenied

H = "ab" * 32


def test_vault_starts_in_living_mode(life):
    assert life.vault.mode == LIVING


def test_inactivity_never_activates_legacy(life):
    """The only code that can switch the vault to legacy mode is
    estate.activate, which requires a custodian, evidence and a waiting
    period. No scheduler, timer or inference path writes the mode."""
    import pathlib
    import re
    import ido
    writers = []
    for f in pathlib.Path(ido.__file__).parent.glob("*.py"):
        if re.search(r"set_meta\(\s*[\"']mode[\"']", f.read_text()):
            writers.append(f.name)
    assert writers == ["estate.py"]
    assert life.vault.mode == LIVING
    with pytest.raises(PermissionDenied):
        estate.activate(life.vault, life.p("noa"), "nonexistent")


def test_only_designated_custodians_may_request(life):
    with pytest.raises(PermissionDenied):
        estate.request_activation(life.vault, life.p("noa"), "2070-01-01", "cert", H)


def test_custodians_are_designated_only_by_the_living_subject(life):
    with pytest.raises(PermissionDenied):
        estate.designate_custodian(life.vault, life.p("maya"), life.ids["noa"])


def test_waiting_period_and_second_custodian_are_required(life):
    v, maya, dan = life.vault, life.p("maya"), life.p("dan")
    rid = estate.request_activation(v, maya, "2070-01-01", "death certificate", H)
    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=31)
    with pytest.raises(PermissionDenied, match="waiting period"):
        estate.activate(v, maya, rid)
    with pytest.raises(PermissionDenied, match="second"):
        estate.activate(v, maya, rid, now=future)
    with pytest.raises(PermissionDenied, match="different"):
        estate.confirm_activation(v, maya, rid, H)
    with pytest.raises(PermissionDenied, match="evidence"):
        estate.confirm_activation(v, dan, rid, "cd" * 32)
    estate.confirm_activation(v, dan, rid, H)
    estate.activate(v, maya, rid, now=future)
    assert v.mode == LEGACY


def test_subject_can_cancel_with_proof_of_life(life):
    v = life.vault
    rid = estate.request_activation(v, life.p("maya"), "2070-01-01", "mistake", H)
    estate.cancel_activation(v, life.owner, rid, "I am fine")
    assert estate.activation_status(v, rid)["status"] == "cancelled"
    assert v.mode == LIVING


def test_activation_freezes_identity_and_locks_subject(life):
    v = life.vault
    snap = activate_legacy(life)
    assert v.mode == LEGACY
    assert identity.final(v)["id"] == snap
    assert v.subject()["death_date"] == "2070-01-01"
    with pytest.raises(PermissionDenied):
        auth.authenticate(v, v.owner().id, PW)
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        v.conn.execute("UPDATE memories SET body = 'rewritten' WHERE layer = 'life'")
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        v.conn.execute("INSERT INTO traits(id, category, statement, authenticity, recorded_at)"
                       " VALUES ('x','value','new value','original_statement','2071')")
    with pytest.raises(ModeError):
        chronicle.add_memory(v, v.owner(), MemoryInput(title="x", body="y", source_type="a",
                                                       source_ref="b"))


def test_legacy_disables_professional_impersonation(life):
    v = life.vault
    aid = representative.propose(v, "send_email", {"to": "boss@example.com"})
    representative.approve(v, life.owner, aid)
    activate_legacy(life)
    assert not representative.can_execute(v, aid)
    with pytest.raises(ModeError):
        representative.propose(v, "attend_meeting", {})
    row = v.conn.execute("SELECT status FROM representative_actions WHERE id = ?", (aid,)).fetchone()
    assert row["status"] == "refused"


def test_posthumous_layer_is_separate_and_owned_by_contributor(life):
    v = life.vault
    activate_legacy(life)
    noa = life.p("noa")
    mid = chronicle.contribute_posthumous(v, noa, MemoryInput(
        title="I got into medical school", body="Dad, I got into medical school today.",
        source_type="family", source_ref="Noa", authenticity="original_statement"))
    r = chronicle.get_memory(v, mid)
    assert r["layer"] == "posthumous" and r["owner_principal"] == noa.id
    assert auth.can_view(v, noa, "memory", r)
    assert not auth.can_view(v, life.p("maya"), "memory", r)  # private to Noa by default
    # the life record is untouched
    assert v.conn.execute("SELECT COUNT(*) FROM memories WHERE layer='life' AND created_by = ?",
                          (noa.id,)).fetchone()[0] == 0
    # Noa may delete her own contribution
    chronicle.delete_memory(v, noa, mid, "changed my mind")


def test_legacy_only_allows_factual_snapshot_corrections_with_evidence(life):
    v = life.vault
    snap = activate_legacy(life)
    maya = life.p("maya")
    with pytest.raises(PermissionDenied):
        identity.correct_snapshot(v, maya, snap, f"identity.value.{life.ids['t_honesty']}", None,
                                  "factual", "we disagree with it")
    with pytest.raises(IdoError, match="evidence"):
        identity.correct_snapshot(v, maya, snap, "facts.birth_date", "1980-03-15", "factual", "typo")
    identity.correct_snapshot(v, maya, snap, "facts.birth_date", "1980-03-15", "factual",
                              "birth certificate says 15th", evidence="birth certificate scan sha256 ...")
    assert identity.verify_chain(v) == []


def test_never_disclose_purged_on_activation_when_directed(life):
    v = life.vault
    estate.add_directive(v, life.owner, "purge_never_disclose_on_activation",
                         "Destroy my never-disclose material when I die.")
    activate_legacy(life)
    r = chronicle.get_memory(v, life.ids["m_private"])
    assert r["deleted_at"] and "bankruptcy" not in r["body"]


def test_stewardship_transfer_needs_cosigner(life):
    v = life.vault
    activate_legacy(life)
    maya, dan = life.p("maya"), life.p("dan")
    with pytest.raises(PermissionDenied):
        estate.transfer_stewardship(v, maya, life.ids["noa"])
    estate.transfer_stewardship(v, maya, life.ids["noa"], co_signer=dan)
    assert v.principal(life.ids["noa"]).role == "custodian"
    assert v.principal(life.ids["maya"]).role == "family"


def test_retirement_stops_conversation_but_keeps_archive(life):
    v = life.vault
    did = estate.add_directive(v, life.owner, "shutdown_condition",
                               "Shut the conversation down 25 years after my death.")
    activate_legacy(life)
    estate.retire(v, life.p("maya"), "25 years passed", did)
    with pytest.raises(PermissionDenied, match="retired"):
        talk.TalkSession(v, life.p("noa"))
    assert chronicle.timeline(v, life.p("noa"))  # the archive is still readable


def test_legacy_does_not_depend_on_external_accounts(life):
    """Activation and the family experience need nothing beyond the vault."""
    activate_legacy(life)
    cfg = life.vault.config()
    assert cfg["inference"]["backend"] == "none"
    reply = talk.TalkSession(life.vault, life.p("noa")).ask("Tell me about the day Noa was born")
    assert "SAID" in reply.labels
