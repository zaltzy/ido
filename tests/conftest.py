"""Shared fixtures: a realistic, small life record for acceptance tests."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import pytest

from ido import auth, capsules, chronicle, estate, identity, media
from ido.chronicle import MemoryInput
from ido.core import Principal, Vault

PW = "correct horse battery"


@dataclass
class Life:
    vault: Vault
    owner: Principal
    ids: dict = field(default_factory=dict)

    def p(self, key: str) -> Principal:
        return self.vault.principal(self.ids[key])


@pytest.fixture
def vault(tmp_path):
    v = Vault.create(tmp_path / "vault", "Ido Example", "1980-03-14", PW, preferred_name="Ido")
    yield v
    v.close()


@pytest.fixture
def owner(vault):
    return auth.authenticate(vault, vault.owner().id, PW)


@pytest.fixture
def life(vault, owner, tmp_path) -> Life:
    """Subject with a wife (custodian), a backup custodian, two children
    (one adult, one minor), memories, traits, media and a snapshot."""
    L = Life(vault, owner)
    ids = L.ids
    ids["wife_person"] = chronicle.add_person(vault, owner, "Maya", "spouse", "1982-06-01")
    ids["noa_person"] = chronicle.add_person(vault, owner, "Noa", "child", "2005-09-10", is_child=True,
                                             nicknames=["Noush"])
    ids["eli_person"] = chronicle.add_person(vault, owner, "Eli", "child", "2016-02-02", is_child=True)
    ids["friend_person"] = chronicle.add_person(vault, owner, "Avi", "friend")

    wife = auth.add_principal(vault, owner, "Maya", "family", PW, ids["wife_person"], "1982-06-01")
    estate.designate_custodian(vault, owner, wife.id)
    ids["maya"] = wife.id
    ids["dan"] = auth.add_principal(vault, owner, "Dan", "family", PW, None, "1975-01-01").id
    estate.designate_custodian(vault, owner, ids["dan"], backup=True)
    ids["noa"] = auth.add_principal(vault, owner, "Noa", "family", PW, ids["noa_person"], "2005-09-10").id
    ids["eli"] = auth.add_principal(vault, owner, "Eli", "family", PW, ids["eli_person"], "2016-02-02",
                                    guardian_id=wife.id).id

    ids["m_home"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="What did your childhood home feel like?",
        body="Our apartment in Haifa always smelled of my mother's cardamom coffee. The balcony "
             "looked at the port and I counted the ships every evening before dinner.",
        source_type="interview", source_ref="q:1", authenticity="original_statement",
        date_text="around 1987", date_start="1987-01-01", date_precision="approximate",
        themes=["childhood"]))
    ids["m_noa_birth"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="The day Noa was born",
        body="Noa was born at four in the morning during a thunderstorm. I was so nervous I "
             "forgot my shoes at the hospital and walked the corridor barefoot.",
        source_type="interview", source_ref="q:2", authenticity="original_statement",
        date_text="10 September 2005", date_start="2005-09-10", date_end="2005-09-10",
        date_precision="day", themes=["fatherhood"],
        people=[(ids["noa_person"], "birth_story")]))
    ids["m_private"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="Something only for me", body="The secret regret about the bankruptcy lawsuit.",
        source_type="journal", source_ref="2019-01-01", authenticity="original_statement",
        date_start="2019-01-01", themes=["failures_and_regrets"], visibility="never_disclose"))
    ids["m_letter_noa"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="For Noa only", body="Noush, the pancake rule still stands: whoever burns one eats it.",
        source_type="letter", source_ref="letter-1", authenticity="original_statement",
        date_start="2020-05-01", themes=["fatherhood"], visibility="specific",
        people=[(ids["noa_person"], "private_joke")]))
    auth.grant(vault, owner, "memory", ids["m_letter_noa"], ids["noa"])
    ids["m_army"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="A hard night in the army", body="I saw things on that patrol in 1999 I never told "
        "anyone about, and the fear stayed with me for years.", source_type="interview",
        source_ref="q:3", authenticity="original_statement", date_start="1999-07-01",
        themes=["life_changing_decisions"], min_age=18))
    ids["m_story"] = chronicle.add_third_party_account(vault, owner, MemoryInput(
        title="The wedding speech", body="Avi says Ido's wedding speech was eleven minutes long "
        "and mostly about falafel.", source_type="family", source_ref="Avi, 2021",
        date_start="2004-08-15", themes=["marriage", "humor"], attributed_to="Avi",
        people=[(ids["friend_person"], "involved")]))

    old = dt.date(2015, 1, 1).isoformat() + "T00:00:00Z"
    ids["t_honesty"] = chronicle.add_trait(vault, owner, "value",
                                           "Tell the truth even when it costs you.", recorded_at=old)
    ids["t_remote"] = chronicle.add_trait(vault, owner, "opinion",
                                          "Remote work is a fad that will pass.", recorded_at=old)
    ids["t_phrase"] = chronicle.add_trait(vault, owner, "phrase",
                                          "Yalla, let's not make a drama out of it.", recorded_at=old)
    ids["t_decision"] = chronicle.add_trait(vault, owner, "decision_pattern",
                                            "Sleep on every big decision, then walk by the sea before deciding.",
                                            recorded_at=old)
    ids["t_noa_style"] = chronicle.add_trait(vault, owner, "communication_style",
                                             "With Noa I joke first and get serious second.",
                                             about_person_id=ids["noa_person"], recorded_at=old)
    ids["t_contradiction"] = chronicle.add_trait(vault, owner, "contradiction",
                                                 "Preaches patience, honks in traffic.", recorded_at=old)
    # a snapshot of "me at 40" frozen as of 2020, then an opinion change
    ids["s_40"] = identity.take_snapshot(vault, owner, label="age 40", as_of="2020-06-01")
    ids["t_remote2"] = chronicle.revise_trait(vault, owner, ids["t_remote"],
                                              "Remote work turned out to be good for families.")
    ids["s_now"] = identity.take_snapshot(vault, owner)

    audio = tmp_path / "laugh.wav"
    audio.write_bytes(b"RIFF....WAVEfmt fake audio bytes for test")
    ids["media_laugh"] = media.ingest(vault, owner, audio, description="Ido laughing at the beach",
                                      recorded_at="2019-08-01", likeness=True)
    ids["m_laugh"] = chronicle.add_memory(vault, owner, MemoryInput(
        title="Beach day laugh", body="Recording of me laughing at the beach in Dor.",
        source_type="recording", source_ref=ids["media_laugh"], authenticity="original_recording",
        date_start="2019-08-01", themes=["humor", "everyday_life"], media_id=ids["media_laugh"]))
    return L


def activate_legacy(L: Life, death_date: str = "2070-01-01") -> str:
    """Run the full human activation process with the clock advanced."""
    v = L.vault
    maya, dan = L.p("maya"), L.p("dan")
    h = "ab" * 32
    rid = estate.request_activation(v, maya, death_date, "death certificate #123", h)
    estate.confirm_activation(v, dan, rid, h)
    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=31)
    return estate.activate(v, maya, rid, now=future)
