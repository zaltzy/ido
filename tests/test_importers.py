"""Acceptance: importing the subject's existing digital life."""
import json
import zipfile

import pytest

from ido import auth, chronicle, importers, llm, talk
from ido.core import IdoError, PermissionDenied

# iOS export, Hebrew, with the invisible direction marks WhatsApp inserts
WA_IOS = (
    "‎[02.05.2023, 21:14:05] Ido: יאללה, לא עושים מזה דרמה\n"
    "[02.05.2023, 21:15:10] Noa: אבא אתה מגזים\n"
    "[02.05.2023, 21:16:00] Ido: אני? אף פעם.\n"
    "שורה שנייה של אותה הודעה\n"
    "[13.05.2023, 08:01:00] Ido: ‎image omitted\n"
    "[13.05.2023, 08:02:00] Ido: בוקר טוב נושי\n"
    "[13.05.2023, 08:03:00] Ido: ‎<attached: 00000012-AUDIO-2023-05-13.opus>\n"
    "[14.05.2023, 09:00:00] Noa: This message was deleted\n"
)
# Android export, English, US month/day order
WA_ANDROID = (
    "5/13/23, 9:41 PM - Messages and calls are end-to-end encrypted.\n"
    "5/13/23, 9:41 PM - Ido: Sleep on it, then walk by the sea.\n"
    "5/13/23, 9:42 PM - Avi: ok boss\n"
    "5/14/23, 7:05 AM - Ido: <Media omitted>\n"
)


def mojibake(s: str) -> str:
    return s.encode("utf-8").decode("latin-1")


def test_whatsapp_keeps_only_my_words_grouped_by_day(life, tmp_path):
    v = life.vault
    f = tmp_path / "WhatsApp Chat with Noa.txt"
    f.write_text(WA_IOS, encoding="utf-8")
    rep = importers.import_whatsapp(v, life.owner, f, me="Ido")
    assert rep.created == 2 and rep.other_people_messages_dropped == 2
    rows = v.conn.execute("SELECT * FROM memories WHERE source_type = 'import:whatsapp'"
                          " ORDER BY date_start").fetchall()
    assert rows[0]["date_start"] == "2023-05-02"
    assert rows[0]["body"] == "יאללה, לא עושים מזה דרמה\nאני? אף פעם.\nשורה שנייה של אותה הודעה"
    assert rows[1]["body"] == "בוקר טוב נושי"  # 'image omitted' dropped
    assert all(r["visibility"] == "private" and r["authenticity"] == "original_statement" for r in rows)
    # linked to the child, counted in the fatherhood model
    assert ("Noa", "conversation") in {(p["name"], p["facet"]) for p in chronicle.memory_people(v, rows[0]["id"])}
    # other people's words are stored nowhere
    raw = b"".join(p.read_bytes() for p in v.path.glob("ido.sqlite*"))
    assert "אבא אתה מגזים".encode() not in raw


def test_whatsapp_reimport_only_adds_new(life, tmp_path):
    f = tmp_path / "WhatsApp Chat with Noa.txt"
    f.write_text(WA_IOS, encoding="utf-8")
    importers.import_whatsapp(life.vault, life.owner, f, me="Ido")
    f.write_text(WA_IOS + "[20.06.2023, 10:00:00] Ido: מזל טוב!\n", encoding="utf-8")
    rep = importers.import_whatsapp(life.vault, life.owner, f, me="Ido")
    assert rep.created == 1 and rep.skipped_existing == 2


def test_whatsapp_zip_preserves_my_voice_messages(life, tmp_path):
    z = tmp_path / "WhatsApp Chat - Noa.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("_chat.txt", WA_IOS)
        zf.writestr("00000012-AUDIO-2023-05-13.opus", b"OggS fake opus voice")
    rep = importers.import_whatsapp(life.vault, life.owner, z, me="Ido")
    assert rep.media == 1
    m = life.vault.conn.execute("SELECT * FROM media WHERE original_filename LIKE '%AUDIO%'").fetchone()
    assert m["is_subject_likeness"] == 1 and m["visibility"] == "private"


def test_whatsapp_android_us_dates_and_unknown_sender(life, tmp_path):
    f = tmp_path / "WhatsApp Chat with Avi.txt"
    f.write_text(WA_ANDROID, encoding="utf-8")
    rep = importers.import_whatsapp(life.vault, life.owner, f, me="Ido")
    row = life.vault.conn.execute("SELECT * FROM memories WHERE source_type='import:whatsapp'").fetchone()
    assert row["date_start"] == "2023-05-13" and "walk by the sea" in row["body"]
    with pytest.raises(IdoError, match="does not appear"):
        importers.import_whatsapp(life.vault, life.owner, f, me="Someone Else")


def test_ai_chats_keep_only_my_prompts(life, tmp_path):
    gpt = [{"id": "c1", "title": "Bedtime story", "create_time": 1700000000, "mapping": {
        "a": {"message": {"author": {"role": "user"}, "create_time": 1700000000,
                          "content": {"parts": ["Help me write a bedtime story for Eli about a brave turtle"]}}},
        "b": {"message": {"author": {"role": "assistant"}, "create_time": 1700000005,
                          "content": {"parts": ["Once upon a time, a GENERATED turtle..."]}}}}}]
    cl = [{"uuid": "u1", "name": "Career advice", "chat_messages": [
        {"sender": "human", "text": "Should I leave my job to start a bakery?", "created_at": "2024-01-02T10:00:00Z"},
        {"sender": "assistant", "text": "GENERATED advice", "created_at": "2024-01-02T10:00:05Z"}]}]
    (tmp_path / "gpt.json").write_text(json.dumps(gpt))
    (tmp_path / "claude.json").write_text(json.dumps(cl))
    importers.import_chatgpt(life.vault, life.owner, tmp_path / "gpt.json")
    importers.import_claude(life.vault, life.owner, tmp_path / "claude.json")
    bodies = " ".join(r["body"] for r in life.vault.conn.execute(
        "SELECT body FROM memories WHERE source_type IN ('import:chatgpt','import:claude')"))
    assert "brave turtle" in bodies and "bakery" in bodies
    assert "GENERATED" not in bodies


def test_facebook_instagram_twitter_and_fix_hebrew_encoding(life, tmp_path):
    fb = tmp_path / "fb" / "your_activity_across_facebook" / "posts"
    fb.mkdir(parents=True)
    (fb / "your_posts__check_ins__photos_and_videos_1.json").write_text(json.dumps(
        [{"timestamp": 1600000000, "data": [{"post": mojibake("חג שמח לכולם")}]}]))
    ig = tmp_path / "ig"
    (ig / "media" / "posts").mkdir(parents=True)
    (ig / "media" / "posts" / "p1.jpg").write_bytes(b"\xff\xd8 fake jpeg")
    (ig / "content").mkdir()
    (ig / "content" / "posts_1.json").write_text(json.dumps(
        [{"media": [{"uri": "media/posts/p1.jpg", "creation_timestamp": 1650000000,
                     "title": mojibake("הים בדור")}]}]))
    tw = tmp_path / "tw" / "data"
    tw.mkdir(parents=True)
    (tw / "tweets.js").write_text("window.YTD.tweets.part0 = " + json.dumps([
        {"tweet": {"id_str": "1", "full_text": "Remote work is a fad.", "created_at": "Wed Oct 10 20:19:24 +0000 2018"}},
        {"tweet": {"id_str": "2", "full_text": "RT @x: not mine", "created_at": "Wed Oct 10 20:19:24 +0000 2018"}}]))
    importers.import_facebook(life.vault, life.owner, tmp_path / "fb")
    rep = importers.import_instagram(life.vault, life.owner, ig)
    importers.import_twitter(life.vault, life.owner, tmp_path / "tw")
    bodies = [r["body"] for r in life.vault.conn.execute(
        "SELECT body FROM memories WHERE source_type LIKE 'import:%'")]
    assert "חג שמח לכולם" in bodies and "הים בדור" in bodies
    assert "Remote work is a fad." in bodies and not any("not mine" in b for b in bodies)
    assert rep.media == 1


def test_messenger_threads_keep_only_my_messages(life, tmp_path):
    d = tmp_path / "inbox" / "maya_123"
    d.mkdir(parents=True)
    (d / "message_1.json").write_text(json.dumps({
        "title": "Maya", "participants": [{"name": "Maya"}, {"name": "Ido Example"}],
        "messages": [{"sender_name": "Ido Example", "timestamp_ms": 1600000000000, "content": mojibake("אוהב אותך")},
                     {"sender_name": "Maya", "timestamp_ms": 1600000001000, "content": "her words"}]}))
    rep = importers.import_messenger(life.vault, life.owner, tmp_path, me="Ido Example")
    assert rep.created == 1 and rep.other_people_messages_dropped == 1
    row = life.vault.conn.execute("SELECT * FROM memories WHERE source_type='import:messenger'").fetchone()
    assert row["body"] == "אוהב אותך"


def test_imports_are_private_until_published(life, tmp_path):
    v = life.vault
    f = tmp_path / "WhatsApp Chat with Noa.txt"
    f.write_text(WA_IOS, encoding="utf-8")
    importers.import_whatsapp(v, life.owner, f, me="Ido")
    noa = life.p("noa")
    sess = talk.TalkSession(v, noa, backend=llm.NoBackend())
    assert "דרמה" not in sess.ask("יאללה דרמה").render()
    assert importers.conversations(v, "whatsapp") == [("Noa", 2)]
    assert importers.publish(v, life.owner, "whatsapp", "family", conversation="Noa") == 2
    r = talk.TalkSession(v, noa, backend=llm.NoBackend()).ask("יאללה דרמה")
    said = [s for s in r.segments if s.label == "SAID"]
    assert said and "לא עושים מזה דרמה" in said[0].text


def test_only_the_living_subject_imports(life, tmp_path):
    f = tmp_path / "WhatsApp Chat with Noa.txt"
    f.write_text(WA_IOS, encoding="utf-8")
    with pytest.raises(PermissionDenied):
        importers.import_whatsapp(life.vault, life.p("maya"), f, me="Ido")


def test_style_suggestions_never_become_traits_automatically(life, tmp_path):
    lines = "".join(f"[{d:02d}.03.2023, 10:00:00] Ido: יאללה ביי 😂\n" for d in range(1, 8))
    f = tmp_path / "WhatsApp Chat with Avi.txt"
    f.write_text(lines, encoding="utf-8")
    before = len(chronicle.traits(life.vault, None))
    importers.import_whatsapp(life.vault, life.owner, f, me="Ido")
    s = importers.suggest_traits(life.vault, life.owner)
    assert ("יאללה ביי", 7) in s["signature_messages"]
    assert s["emoji"][0][0] == "😂"
    assert len(chronicle.traits(life.vault, None)) == before
