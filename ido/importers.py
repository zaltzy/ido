"""Import the subject's existing digital life, and keep enriching it over time.

Supported sources (all from the platforms' own "download your data" exports,
processed locally; nothing is uploaded anywhere):

    whatsapp   "Export chat" .txt or .zip (iOS and Android, Hebrew/English)
    messenger  Facebook / Instagram message threads (message_*.json)
    facebook   Facebook posts (your_posts*.json)
    instagram  Instagram posts with captions and the original photos
    twitter    X / Twitter archive (tweets.js)
    chatgpt    ChatGPT export (conversations.json)
    claude     Claude export (conversations.json)
    notes      a folder of .txt / .md files (diaries, notes)

Rules (CLAUDE.md requirements 2, 3, 9):

* **Only the subject's own words are kept.** Other people's messages are
  never stored — not in the life record, not as context. Participants are
  only matched to people already in the vault, by name.
* **AI replies are never kept.** From AI chats only the subject's prompts
  are imported; an AI's text is generated and cannot enter the life record.
* **Everything arrives private.** Visible only to the living subject until
  they choose to publish a source or a conversation (`publish`).
* **Re-importing is safe.** Each memory has a deterministic source
  reference, so a newer export only adds what is new.
* **Style is suggested, never decided.** `suggest_traits` surfaces phrases
  the subject repeats; only the subject turns a suggestion into a trait.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import tempfile
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import auth, chronicle, media
from .chronicle import MemoryInput
from .core import IdoError, Principal, Vault, jl

SOURCES = ("whatsapp", "messenger", "facebook", "instagram", "twitter", "chatgpt", "claude", "notes")
_INVISIBLE = re.compile("[‎‏‪-‮⁦-⁩﻿]")


@dataclass
class Report:
    source: str
    created: int = 0
    skipped_existing: int = 0
    media: int = 0
    other_people_messages_dropped: int = 0
    unmatched_people: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        s = (f"{self.source}: {self.created} new memories, {self.skipped_existing} already imported, "
             f"{self.media} original files")
        if self.other_people_messages_dropped:
            s += f", {self.other_people_messages_dropped} messages by others not stored"
        if self.unmatched_people:
            names = ", ".join(n for n, _ in self.unmatched_people.most_common(8))
            s += f"\n  People not in your vault yet (add them to link conversations): {names}"
        return s


# ---------------------------------------------------------------------- shared helpers
def _exists(vault: Vault, source_type: str, source_ref: str) -> bool:
    return vault.conn.execute("SELECT 1 FROM memories WHERE source_type = ? AND source_ref = ?",
                              (source_type, source_ref)).fetchone() is not None


def _people_index(vault: Vault) -> dict[str, tuple[str, bool]]:
    idx = {}
    for p in chronicle.people(vault):
        for n in [p["name"], *jl(p["nicknames"])]:
            idx[_norm(n)] = (p["id"], bool(p["is_child"]))
    return idx


def _norm(name: str) -> str:
    return _INVISIBLE.sub("", name).strip().lower()


def _link(idx, names, report: Report, me: str = "") -> list[tuple[str, str]]:
    out, seen = [], set()
    for n in names:
        key = _norm(n)
        if not key or key == _norm(me):
            continue
        hit = idx.get(key) or idx.get(key.split()[0] if key.split() else key)
        if hit and hit[0] not in seen:
            seen.add(hit[0])
            out.append((hit[0], "conversation" if hit[1] else "involved"))
        elif not hit:
            report.unmatched_people[n.strip()] += 1
    return out


def _add(vault: Vault, owner: Principal, report: Report, *, source: str, ref: str, title: str,
         body: str, when: dt.datetime | dt.date | None, people=(), media_id: str | None = None,
         authenticity: str = "original_statement", themes=("everyday_life",)) -> None:
    st = f"import:{source}"
    if _exists(vault, st, ref):
        report.skipped_existing += 1
        return
    d = when.date() if isinstance(when, dt.datetime) else when
    chronicle.add_memory(vault, owner, MemoryInput(
        title=title[:160], body=body, source_type=st, source_ref=ref, authenticity=authenticity,
        date_text=d.isoformat() if d else "", date_start=d.isoformat() if d else None,
        date_end=d.isoformat() if d else None, date_precision="day" if d else "unknown",
        themes=list(themes), people=list(people), visibility="private", media_id=media_id))
    report.created += 1


def _ingest(vault: Vault, owner: Principal, path: Path, desc: str, when, report: Report,
            likeness: bool = False) -> str | None:
    if not path.is_file():
        return None
    d = when.date().isoformat() if isinstance(when, dt.datetime) else (when.isoformat() if when else None)
    mid = media.ingest(vault, owner, path, description=desc, recorded_at=d, visibility="private",
                       likeness=likeness)
    report.media += 1
    return mid


def _fix_meta_text(s: str) -> str:
    """Facebook/Instagram JSON stores UTF-8 bytes as latin-1 escapes ("×©×××")."""
    if not s:
        return ""
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


# ---------------------------------------------------------------------- WhatsApp
_WA = re.compile(
    r"^\[?(\d{1,4})[./-](\d{1,2})[./-](\d{1,4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp]\.?[Mm]\.?)?\]?"
    r"\s*(?:-\s*)?([^:]{1,80}?):\s?(.*)$")
_WA_ATTACH = [re.compile(r"<attached:\s*([^>]+)>"),
              re.compile(r"^(\S+\.\w{2,5})\s*\((?:file attached|קובץ מצורף)\)\s*$")]
_WA_SKIP = re.compile(r"^(?:<?[^>]*(?:omitted|הושמט|לא נכלל)[^<]*>?|This message was deleted\.?|"
                      r"You deleted this message\.?|הודעה זו נמחקה\.?|מחקת את ההודעה הזו\.?|"
                      r"<This message was edited>)$", re.I)


@dataclass
class _Msg:
    when: dt.datetime
    author: str
    text: str
    attachment: str | None = None


def parse_whatsapp(text: str, date_order: str | None = None) -> list[_Msg]:
    raw = []
    for line in text.splitlines():
        line = _INVISIBLE.sub("", line).replace(" ", " ").replace(" ", " ")
        m = _WA.match(line)
        if m:
            raw.append([m.groups(), m.group(9)])
        elif raw:
            raw[-1][1] += "\n" + line
    if date_order is None:
        a_big = any(int(g[0]) > 12 and len(g[0]) <= 2 for g, _ in raw)
        b_big = any(int(g[1]) > 12 for g, _ in raw)
        date_order = "mdy" if b_big and not a_big else "dmy"
    out = []
    for g, body in raw:
        a, b, c, hh, mm, ss, ampm, author = g[:8]
        if len(a) == 4:
            y, mo, d = int(a), int(b), int(c)
        else:
            y = int(c) + (2000 if len(c) <= 2 else 0)
            d, mo = (int(a), int(b)) if date_order == "dmy" else (int(b), int(a))
        h = int(hh)
        if ampm:
            pm = ampm.lower().startswith("p")
            h = (h % 12) + (12 if pm else 0)
        try:
            when = dt.datetime(y, mo, d, h, int(mm), int(ss or 0))
        except ValueError:
            continue
        body = body.strip()
        att = None
        for pat in _WA_ATTACH:
            am = pat.search(body)
            if am:
                att = am.group(1).strip()
                body = pat.sub("", body).strip()
        out.append(_Msg(when, author.strip(), body, att))
    return out


def _chat_name(path: Path) -> str:
    stem = _INVISIBLE.sub("", path.stem)
    for pre in ("WhatsApp Chat with ", "WhatsApp Chat - ", "WhatsApp Chat ", "צ'אט WhatsApp עם ",
                "צ׳אט WhatsApp עם ", "שיחת WhatsApp עם "):
        if stem.startswith(pre):
            return stem[len(pre):].strip()
    return "" if stem.startswith("_chat") else stem.strip()


def import_whatsapp(vault: Vault, owner: Principal, path: Path | str, me: str,
                    chat: str | None = None, date_order: str | None = None) -> Report:
    auth.require_owner(vault, owner, "import your messages")
    path = Path(path)
    rep = Report("whatsapp")
    with tempfile.TemporaryDirectory() as td:
        root = path.parent
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                z.extractall(td)
            root = Path(td)
            txts = sorted(root.rglob("*.txt"))
            if not txts:
                raise IdoError("no chat text found in the zip")
            text = txts[0].read_text(encoding="utf-8", errors="replace")
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        chat = chat or _chat_name(path) or "WhatsApp"
        msgs = parse_whatsapp(text, date_order)
        if not msgs:
            raise IdoError("no messages recognised; is this a WhatsApp 'Export chat' file?")
        authors = {m.author for m in msgs}
        if _norm(me) not in {_norm(a) for a in authors}:
            raise IdoError(f"'{me}' does not appear as a sender. Senders found: "
                           + ", ".join(sorted(authors)[:10]))
        idx = _people_index(vault)
        people = _link(idx, [a for a in authors] + [chat], rep, me)
        by_day: dict[dt.date, list[str]] = defaultdict(list)
        for m in msgs:
            if _norm(m.author) != _norm(me):
                rep.other_people_messages_dropped += 1
                continue
            if m.attachment:
                kind = Path(m.attachment).suffix.lower()
                is_voice = kind in (".opus", ".m4a", ".ogg", ".aac", ".mp3", ".wav")
                ref = f"{chat}|{m.when.isoformat()}|{m.attachment}"
                if not _exists(vault, "import:whatsapp", ref):
                    mid = _ingest(vault, owner, root / m.attachment,
                                  f"{'Voice message' if is_voice else 'Sent'} in WhatsApp chat with {chat}",
                                  m.when, rep, likeness=is_voice)
                    if mid:
                        body = (f"[original audio recording: voice message in WhatsApp chat with {chat};"
                                " not yet transcribed]") if is_voice else (m.text or f"Shared in chat with {chat}")
                        _add(vault, owner, rep, source="whatsapp", ref=ref, media_id=mid,
                             title=f"{'Voice message' if is_voice else 'Shared'} — WhatsApp with {chat}",
                             body=body, when=m.when, people=people,
                             authenticity="original_recording" if is_voice else "original_statement")
                else:
                    rep.skipped_existing += 1
            if m.text and not _WA_SKIP.match(m.text):
                by_day[m.when.date()].append(m.text)
        themes = ("fatherhood",) if any(f == "conversation" for _, f in people) else ("everyday_life",)
        for day, lines in sorted(by_day.items()):
            _add(vault, owner, rep, source="whatsapp", ref=f"{chat}|{day.isoformat()}",
                 title=f"WhatsApp with {chat}, {day.isoformat()}", body="\n".join(lines), when=day,
                 people=people, themes=themes)
    vault.audit(owner.id, "import.whatsapp", chat, {"created": rep.created})
    return rep


# ---------------------------------------------------------------------- Messenger / Instagram DMs
def import_messenger(vault: Vault, owner: Principal, root: Path | str, me: str) -> Report:
    auth.require_owner(vault, owner, "import your messages")
    rep = Report("messenger")
    idx = _people_index(vault)
    for f in sorted(Path(root).rglob("message_*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        title = _fix_meta_text(data.get("title", "")) or f.parent.name
        names = [_fix_meta_text(p.get("name", "")) for p in data.get("participants", [])]
        people = _link(idx, names, rep, me)
        by_day: dict[dt.date, list[tuple[int, str]]] = defaultdict(list)
        for m in data.get("messages", []):
            if _norm(_fix_meta_text(m.get("sender_name", ""))) != _norm(me):
                rep.other_people_messages_dropped += 1
                continue
            text = _fix_meta_text(m.get("content", "")).strip()
            if text:
                ts = m.get("timestamp_ms", 0)
                by_day[dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc).date()].append((ts, text))
        for day, items in sorted(by_day.items()):
            _add(vault, owner, rep, source="messenger", ref=f"{title}|{day.isoformat()}",
                 title=f"Messages with {title}, {day.isoformat()}",
                 body="\n".join(t for _, t in sorted(items)), when=day, people=people)
    return rep


# ---------------------------------------------------------------------- Facebook / Instagram posts
def import_facebook(vault: Vault, owner: Principal, root: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your posts")
    rep, root = Report("facebook"), Path(root)
    for f in sorted(root.rglob("your_posts*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        for item in data if isinstance(data, list) else data.get("status_updates_v2", []):
            ts = item.get("timestamp")
            when = dt.datetime.fromtimestamp(ts, dt.timezone.utc) if ts else None
            text = " ".join(_fix_meta_text(d.get("post", "")) for d in item.get("data", []) if "post" in d).strip()
            mid = None
            for att in item.get("attachments", []):
                for d in att.get("data", []):
                    uri = (d.get("media") or {}).get("uri")
                    if uri and mid is None:
                        mid = _ingest(vault, owner, root / uri, text[:80] or "Facebook photo", when, rep)
            if not text and not mid:
                continue
            _add(vault, owner, rep, source="facebook", ref=f"post|{ts}",
                 title=_fix_meta_text(item.get("title", "")) or f"Facebook post {when.date() if when else ''}",
                 body=text or "Shared a photo on Facebook.", when=when, media_id=mid)
    return rep


def import_instagram(vault: Vault, owner: Principal, root: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your posts")
    rep, root = Report("instagram"), Path(root)
    for f in sorted(root.rglob("posts_*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        for item in data:
            medias = item.get("media", [])
            ts = item.get("creation_timestamp") or (medias[0].get("creation_timestamp") if medias else None)
            when = dt.datetime.fromtimestamp(ts, dt.timezone.utc) if ts else None
            caption = _fix_meta_text(item.get("title") or (medias[0].get("title") if medias else "") or "").strip()
            mid = None
            if medias and medias[0].get("uri"):
                mid = _ingest(vault, owner, root / medias[0]["uri"], caption[:80] or "Instagram post", when, rep)
            if not caption and not mid:
                continue
            _add(vault, owner, rep, source="instagram", ref=f"post|{ts}",
                 title=f"Instagram post {when.date() if when else ''}".strip(),
                 body=caption or "Posted a photo on Instagram.", when=when, media_id=mid)
    return rep


# ---------------------------------------------------------------------- X / Twitter
def import_twitter(vault: Vault, owner: Principal, root: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your posts")
    rep, root = Report("twitter"), Path(root)
    files = sorted(root.rglob("tweets.js")) + sorted(root.rglob("tweet.js"))
    for f in files:
        raw = f.read_text(encoding="utf-8")
        data = json.loads(raw[raw.index("=") + 1:])
        for entry in data:
            t = entry.get("tweet", entry)
            text = t.get("full_text", "").strip()
            if not text or text.startswith("RT @"):
                continue
            when = dt.datetime.strptime(t["created_at"], "%a %b %d %H:%M:%S %z %Y")
            _add(vault, owner, rep, source="twitter", ref=f"tweet|{t.get('id_str')}",
                 title=f"Post on X, {when.date()}", body=text, when=when)
    return rep


# ---------------------------------------------------------------------- AI chats: your prompts only
def import_chatgpt(vault: Vault, owner: Principal, path: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your AI conversations")
    rep = Report("chatgpt")
    for conv in json.loads(Path(path).read_text(encoding="utf-8")):
        mine = []
        for node in (conv.get("mapping") or {}).values():
            m = node.get("message") or {}
            role = (m.get("author") or {}).get("role")
            if role != "user":
                if role == "assistant":
                    rep.other_people_messages_dropped += 1
                continue
            parts = (m.get("content") or {}).get("parts") or []
            text = "\n".join(p for p in parts if isinstance(p, str)).strip()
            if text:
                mine.append((m.get("create_time") or 0, text))
        if not mine:
            continue
        mine.sort()
        ts = mine[0][0] or conv.get("create_time")
        when = dt.datetime.fromtimestamp(ts, dt.timezone.utc) if ts else None
        _add(vault, owner, rep, source="chatgpt", ref=f"conv|{conv.get('id') or conv.get('conversation_id') or ts}",
             title=f"Asked an AI: {conv.get('title') or 'conversation'}",
             body="\n\n".join(t for _, t in mine), when=when)
    return rep


def import_claude(vault: Vault, owner: Principal, path: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your AI conversations")
    rep = Report("claude")
    for conv in json.loads(Path(path).read_text(encoding="utf-8")):
        mine = []
        for m in conv.get("chat_messages", []):
            if m.get("sender") != "human":
                rep.other_people_messages_dropped += 1
                continue
            text = (m.get("text") or "").strip() or "\n".join(
                c.get("text", "") for c in m.get("content", []) if c.get("type") == "text").strip()
            if text:
                mine.append((m.get("created_at", ""), text))
        if not mine:
            continue
        mine.sort()
        when = dt.datetime.fromisoformat(mine[0][0].replace("Z", "+00:00")) if mine[0][0] else None
        _add(vault, owner, rep, source="claude", ref=f"conv|{conv.get('uuid')}",
             title=f"Asked an AI: {conv.get('name') or 'conversation'}",
             body="\n\n".join(t for _, t in mine), when=when)
    return rep


# ---------------------------------------------------------------------- notes / diaries
def import_notes(vault: Vault, owner: Principal, root: Path | str) -> Report:
    auth.require_owner(vault, owner, "import your notes")
    rep, root = Report("notes"), Path(root)
    for f in sorted(list(root.rglob("*.txt")) + list(root.rglob("*.md"))):
        text = f.read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            continue
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", f.name)
        when = None
        if m:
            try:
                when = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass
        _add(vault, owner, rep, source="notes", ref=f.relative_to(root).as_posix(), title=f.stem,
             body=text, when=when)
    return rep


# ---------------------------------------------------------------------- review & publish
def status(vault: Vault) -> list[dict]:
    rows = vault.conn.execute(
        "SELECT source_type, visibility, COUNT(*) AS n, MIN(date_start) AS first, MAX(date_start) AS last"
        " FROM memories WHERE source_type LIKE 'import:%' AND deleted_at IS NULL"
        " GROUP BY source_type, visibility ORDER BY source_type").fetchall()
    return [dict(r) for r in rows]


def conversations(vault: Vault, source: str) -> list[tuple[str, int]]:
    rows = vault.conn.execute(
        "SELECT source_ref FROM memories WHERE source_type = ? AND deleted_at IS NULL",
        (f"import:{source}",)).fetchall()
    return Counter(r["source_ref"].split("|")[0] for r in rows).most_common()


def publish(vault: Vault, owner: Principal, source: str, visibility: str = "family",
            conversation: str | None = None) -> int:
    """The subject decides which imported material the family may see."""
    auth.require_owner(vault, owner, "publish imported material")
    if visibility not in ("family", "private", "never_disclose"):
        raise IdoError("visibility must be family, private or never_disclose")
    q = "SELECT id FROM memories WHERE source_type = ? AND deleted_at IS NULL AND visibility != ?"
    args: list = [f"import:{source}", visibility]
    if conversation:
        q += " AND source_ref LIKE ?"
        args.append(conversation + "|%")
    ids = [r["id"] for r in vault.conn.execute(q, args).fetchall()]
    for mid in ids:
        chronicle.correct_memory(vault, owner, mid, visibility=visibility,
                                 reason=f"subject published imported {source}")
        row = vault.conn.execute("SELECT media_id FROM memories WHERE id = ?", (mid,)).fetchone()
        if row["media_id"]:
            vault.conn.execute("UPDATE media SET visibility = ? WHERE id = ?", (visibility, row["media_id"]))
    return len(ids)


# ---------------------------------------------------------------------- style suggestions
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def suggest_traits(vault: Vault, owner: Principal, min_days: int = 4) -> dict:
    """Phrases the subject repeats on many different days. Suggestions only:
    the subject decides whether any of them is really 'them'."""
    auth.require_owner(vault, owner, "review style suggestions")
    rows = vault.conn.execute(
        "SELECT body, date_start FROM memories WHERE authenticity = 'original_statement'"
        " AND deleted_at IS NULL AND layer = 'life'").fetchall()
    short_days: dict[str, set] = defaultdict(set)
    gram_days: dict[str, set] = defaultdict(set)
    emoji = Counter()
    for r in rows:
        day = r["date_start"] or r["body"][:20]
        for line in r["body"].splitlines():
            line = line.strip()
            emoji.update(_EMOJI.findall(line))
            words = re.findall(r"[\w']+", line.lower())
            if 1 <= len(words) <= 4:
                short_days[" ".join(words)].add(day)
            for n in (3, 4):
                for i in range(len(words) - n + 1):
                    gram_days[" ".join(words[i:i + n])].add(day)
    sig = sorted(((p, len(d)) for p, d in short_days.items() if len(d) >= min_days), key=lambda x: -x[1])
    grams = sorted(((p, len(d)) for p, d in gram_days.items() if len(d) >= min_days), key=lambda x: -x[1])
    shorts = {p for p, _ in sig}
    grams = [(p, n) for p, n in grams if p not in shorts]
    return {"signature_messages": sig[:20], "repeated_phrases": grams[:20],
            "emoji": emoji.most_common(10)}
