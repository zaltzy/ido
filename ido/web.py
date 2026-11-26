"""`ido serve` — a phone-friendly web interface (iPhone Safari first).

Pure Python standard library, server-rendered HTML, zero JavaScript, no
external assets, no cloud. English or Hebrew (right-to-left), following
the vault's language. Two experiences behind one login:

* the subject (living mode): Today, Interview, Add (journal / voice / photo),
  Memories, Messages (time capsules), Family preview;
* family members and custodians: Talk, Memories, Recordings, Messages,
  Settings — calm, no streaks, no reminders, no pressure to return.

Security: binds to 127.0.0.1 unless ``--lan`` is given; scrypt passphrase
login; random session tokens in HttpOnly SameSite=Strict cookies; a CSRF
token on every form; strict Content-Security-Policy; every item passes
``auth.can_view`` and the viewer's modality choices before it is shown.
"""
from __future__ import annotations

import html
import http.server
import mimetypes
import secrets
import socket
import tempfile
import urllib.parse
from email import policy
from email.parser import BytesParser
from pathlib import Path

from . import auth, capsules, chronicle, i18n, identity, interviewer, media, talk
from .core import LEGACY, LIVING, IdoError, Principal, Vault, today

MAX_UPLOAD = 300 * 1024 * 1024  # 300 MB — enough for a long phone video

CSS = """
:root{--bg:#faf8f5;--fg:#1f1d1a;--muted:#6b665e;--card:#fff;--line:#e7e2da;--accent:#7a4f2a;
--said:#2f6b3a;--rec:#2a5a7a;--mem:#6b4f8a;--interp:#9a6a00;--unk:#666;--notice:#555}
@media (prefers-color-scheme:dark){:root{--bg:#161412;--fg:#ece7e0;--muted:#a39d94;--card:#201d1a;
--line:#34302b;--accent:#d9a575;--said:#7fc48c;--rec:#7fb5d9;--mem:#b9a1d9;--interp:#e0b44a;
--unk:#aaa;--notice:#bbb}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:18px/1.55 -apple-system,system-ui,"Arial Hebrew",sans-serif;
padding:16px 16px calc(84px + env(safe-area-inset-bottom))}
main{max-width:640px;margin:0 auto}h1{font-size:1.5em;margin:.4em 0 .6em}h2{font-size:1.15em;margin:1.2em 0 .4em}
a{color:var(--accent)}p{margin:.5em 0}.muted{color:var(--muted);font-size:.9em}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;margin:12px 0}
label{display:block;margin:12px 0 4px;font-weight:600}
input,textarea,select{width:100%;font:inherit;padding:12px;border:1px solid var(--line);border-radius:10px;
background:var(--card);color:var(--fg)}textarea{min-height:9em}
button,.btn{display:inline-block;font:inherit;font-weight:600;padding:12px 18px;border-radius:12px;border:0;
background:var(--accent);color:#fff;margin-block:10px 0;margin-inline:0 8px;text-decoration:none;-webkit-appearance:none}
button.ghost,.btn.ghost{background:transparent;color:var(--accent);border:1px solid var(--line)}
form.inline{display:inline}
nav{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--line);
display:flex;justify-content:space-around;padding:8px 4px calc(8px + env(safe-area-inset-bottom))}
nav a{text-decoration:none;color:var(--muted);font-size:.78em;text-align:center;flex:1;padding:4px}
nav a.on{color:var(--accent);font-weight:700}
.seg{border-inline-start:4px solid var(--line);padding-block:6px;padding-inline:12px 0;margin:10px 0}
.seg .tag{font-size:.75em;font-weight:700;letter-spacing:.03em;text-transform:uppercase}
.SAID{border-color:var(--said)}.SAID .tag{color:var(--said)}
.RECORDED{border-color:var(--rec)}.RECORDED .tag{color:var(--rec)}
.MEMORY{border-color:var(--mem)}.MEMORY .tag{color:var(--mem)}
.INTERPRETATION{border-color:var(--interp)}.INTERPRETATION .tag{color:var(--interp)}
.UNKNOWN{border-color:var(--unk)}.UNKNOWN .tag{color:var(--unk)}
.NOTICE{border-color:var(--notice);color:var(--notice);font-size:.93em}
.you{text-align:end;margin:18px 0 6px}.you span{display:inline-block;background:var(--line);
padding:8px 12px;border-radius:14px;border-end-end-radius:4px;text-align:start}
audio,video,img{width:100%;border-radius:10px;margin-top:6px}
.badge{font-size:.72em;border:1px solid var(--line);border-radius:8px;padding:1px 6px;color:var(--muted)}
.ok{color:var(--said);font-weight:600}.err{color:#b3261e;font-weight:600}
"""

W: dict[str, dict[str, str]] = {
    "en": {
        "nav_today": "Today", "nav_interview": "Interview", "nav_add": "Add", "nav_memories": "Memories",
        "nav_messages": "Messages", "nav_preview": "Preview", "nav_talk": "Talk",
        "nav_recordings": "Recordings", "nav_settings": "Settings",
        "hello": "Hello, {name}",
        "counts": "Your life record: <b>{m}</b> memories, <b>{t}</b> traits, <b>{f}</b> original files.",
        "answer_today": "Answer today's question", "not_documented": "Not documented yet",
        "themes": "Themes", "periods": "Life periods", "your_children": "Your children",
        "nothing_yet": "nothing yet", "none": "none",
        "counts_note": "These are counts of what is written down — not a measure of you.",
        "save_snapshot": "Save a snapshot of who I am today", "sign_out": "Sign out",
        "snapshot_saved": "Snapshot saved. It can never be changed.",
        "interview": "Interview", "no_questions": "No questions right now.", "followup": "Follow-up",
        "your_answer": "Your answer, in your own words",
        "answer_ph": "Take your time. Tip: tap the microphone on the keyboard to dictate.",
        "when": "When was this, roughly? (optional)", "when_ph": "e.g. summer 1987, when I was 12",
        "who_sees": "Who may see this?", "vis_family": "My family", "vis_private": "Only me",
        "vis_never": "Never disclose", "save_answer": "Save answer", "later": "Ask me later",
        "skip": "Skip", "verbatim": "Your answer is saved exactly as you write it. Nothing is ever made up.",
        "write_first": "Write an answer first, or tap Skip.", "saved_answer": "Saved in your own words.",
        "add_title": "Add to your life record", "journal": "Journal", "title_opt": "Title (optional)",
        "on_mind": "What's on your mind?", "theme": "Theme", "save_entry": "Save entry",
        "media_h": "Voice, video or photo", "file": "File",
        "media_note": ("Record a video or take a photo here, or choose a Voice Memo you saved to Files. "
                       "The original is kept exactly as recorded."),
        "what_is_it": "What is it?", "what_ph": "e.g. Telling Noa about my father",
        "transcript": "Transcript or description, in your words (optional)", "upload": "Upload",
        "journal_saved": "Journal entry saved.",
        "upload_saved": "Saved. The original file is kept exactly as recorded.",
        "empty_journal": "The journal entry is empty.", "choose_file": "Choose a file first.",
        "cap_title": "Messages for the future", "none_yet": "None yet.", "new_msg": "New message",
        "title": "Title", "for": "For", "occasion": "Occasion", "your_message": "Your message",
        "attach": "Or attach a recording (optional)", "release_when": "When may it be released?",
        "rel_event": "When an event happens", "rel_date": "On a date", "rel_manual": "When a custodian decides",
        "date_l": "Date (for date release)", "event_l": "Event (for event release)",
        "event_ph": "e.g. Noa's wedding", "save_draft": "Save draft",
        "seal": "Seal (cannot be changed after)",
        "recipients_choose": "Recipients always choose whether and when to open a message.",
        "add_family_first": "Add family members first (with the `ido principal add` command).",
        "draft_saved": "Draft saved. Seal it when it says what you want.", "sealed": "Sealed.",
        "cap_meta": "For {who} · {occasion} · release: {release} {detail}",
        "memories": "Memories", "search_ph": "Search memories", "nothing_found": "Nothing found.",
        "ask_intro": ("Ask anything about {name}'s life. Every answer shows what is really {name}'s — "
                      "and says so when it can't know."),
        "your_question": "Your question", "ask": "Ask", "earlier": "Talk to an earlier {name}",
        "latest": "Latest", "new_conv": "Start new conversation", "as_of": " — as of {label}",
        "rec_title": "Recordings & photos",
        "rec_none": "Nothing here, or it is turned off in your settings.",
        "msgs": "Messages", "sealed_on": "Sealed {date} — written or recorded and sealed by {name}. Not generated.",
        "msg_for": "A message for:", "later_in_life": "Meant for later in life.",
        "no_rush": "Open it whenever you choose — or never. There's no rush.",
        "open": "Open", "later_btn": "Later", "not_now": "Not now", "no_msgs": "No messages for you right now.",
        "settings": "Settings", "account": "Signed in as <b>{name}</b>.",
        "step_away": "You can step away at any time. Nothing here will ever ask you to come back.",
        "notices_on": "Turn on message notices", "notices_off": "Turn off message notices",
        "forget": "Delete my conversation history", "pause": "Pause my access",
        "discontinue": ("To stop permanently (and optionally erase what you shared), use "
                        "<code>ido-family discontinue</code> or ask the custodian."),
        "forgotten": "Your conversation history is deleted.", "paused_t": "Paused",
        "paused_b": ("Your access is paused. You can resume any time with <code>ido-family resume</code>. "
                     "Take care."),
        "archive_of": "{name}'s archive", "name": "Your name", "passphrase": "Passphrase",
        "sign_in": "Sign in", "login_footer": "An AI representation built only from what was recorded and documented.",
        "bad_login": "That name and passphrase don't match.",
        "sorry": "Sorry", "back": "Back", "not_found": "Not found", "too_large": "That file is too large (limit 300 MB).",
    },
    "he": {
        "nav_today": "היום", "nav_interview": "ראיון", "nav_add": "הוספה", "nav_memories": "זיכרונות",
        "nav_messages": "הודעות", "nav_preview": "תצוגה", "nav_talk": "שיחה",
        "nav_recordings": "הקלטות", "nav_settings": "הגדרות",
        "hello": "שלום, {name}",
        "counts": "מה שמתועד עד עכשיו: <b>{m}</b> זיכרונות, <b>{t}</b> תכונות, <b>{f}</b> קבצים מקוריים.",
        "answer_today": "לשאלה של היום", "not_documented": "עוד לא מתועד",
        "themes": "נושאים", "periods": "תקופות חיים", "your_children": "הילדים",
        "nothing_yet": "עדיין אין תיעוד", "none": "אין",
        "counts_note": "אלה ספירות של מה שנכתב והוקלט — לא מדד של אדם.",
        "save_snapshot": "שמירת תמונת מצב של מי שאני היום", "sign_out": "יציאה",
        "snapshot_saved": "תמונת המצב נשמרה. אי אפשר לשנות אותה.",
        "interview": "ראיון", "no_questions": "אין שאלות כרגע.", "followup": "שאלת המשך",
        "your_answer": "התשובה, במילים שלך",
        "answer_ph": "אין צורך למהר. טיפ: אפשר להקיש על המיקרופון במקלדת ולהכתיב.",
        "when": "מתי זה היה, בערך? (לא חובה)", "when_ph": "למשל: קיץ 1987, בגיל 12",
        "who_sees": "מי יכול לראות את זה?", "vis_family": "המשפחה שלי", "vis_private": "רק אני",
        "vis_never": "לעולם לא לחשוף", "save_answer": "שמירה", "later": "לשאול בפעם אחרת",
        "skip": "דילוג", "verbatim": "התשובה נשמרת בדיוק כפי שנכתבה. שום דבר לא מומצא.",
        "write_first": "צריך לכתוב תשובה קודם, או לבחור דילוג.", "saved_answer": "נשמר במילים שלך.",
        "add_title": "הוספה לתיעוד החיים", "journal": "יומן", "title_opt": "כותרת (לא חובה)",
        "on_mind": "מה עובר לך בראש?", "theme": "נושא", "save_entry": "שמירה",
        "media_h": "קול, וידאו או תמונה", "file": "קובץ",
        "media_note": ("אפשר לצלם וידאו או תמונה כאן, או לבחור הקלטה מ'תזכורות קוליות' ששמרת בקבצים. "
                       "הקובץ המקורי נשמר בדיוק כפי שהוקלט."),
        "what_is_it": "מה זה?", "what_ph": "למשל: סיפור לנועה על אבא שלי",
        "transcript": "תמליל או תיאור, במילים שלך (לא חובה)", "upload": "העלאה",
        "journal_saved": "נשמר ביומן.", "upload_saved": "נשמר. הקובץ המקורי נשמר בדיוק כפי שהוקלט.",
        "empty_journal": "רשומת היומן ריקה.", "choose_file": "צריך לבחור קובץ קודם.",
        "cap_title": "הודעות לעתיד", "none_yet": "אין עדיין.", "new_msg": "הודעה חדשה",
        "title": "כותרת", "for": "עבור", "occasion": "אירוע", "your_message": "ההודעה שלך",
        "attach": "או לצרף הקלטה (לא חובה)", "release_when": "מתי אפשר לשחרר אותה?",
        "rel_event": "כשאירוע מסוים קורה", "rel_date": "בתאריך מסוים", "rel_manual": "כשהאחראים יחליטו",
        "date_l": "תאריך (לשחרור לפי תאריך)", "event_l": "אירוע (לשחרור לפי אירוע)",
        "event_ph": "למשל: החתונה של נועה", "save_draft": "שמירת טיוטה",
        "seal": "חתימה (אי אפשר לשנות אחר כך)",
        "recipients_choose": "הנמענים תמיד בוחרים אם ומתי לפתוח הודעה.",
        "add_family_first": "קודם צריך להוסיף בני משפחה (בפקודה ido principal add).",
        "draft_saved": "הטיוטה נשמרה. אפשר לחתום כשהיא אומרת בדיוק את מה שרצית.", "sealed": "נחתם.",
        "cap_meta": "עבור {who} · {occasion} · שחרור: {release} {detail}",
        "memories": "זיכרונות", "search_ph": "חיפוש בזיכרונות", "nothing_found": "לא נמצא כלום.",
        "ask_intro": ("אפשר לשאול כל דבר על החיים של {name}. כל תשובה מראה מה באמת שייך ל{name} — "
                      "ואומרת בגלוי כשאי אפשר לדעת."),
        "your_question": "השאלה שלך", "ask": "לשאול", "earlier": "לדבר עם {name} מתקופה מוקדמת יותר",
        "latest": "העדכני ביותר", "new_conv": "התחלת שיחה חדשה", "as_of": " — כפי שתועד עד {label}",
        "rec_title": "הקלטות ותמונות", "rec_none": "אין כאן כלום, או שזה כבוי בהגדרות.",
        "msgs": "הודעות", "sealed_on": "נחתם ב-{date} — נכתב או הוקלט ונחתם על ידי {name}. לא נוצר על ידי AI.",
        "msg_for": "הודעה עבור:", "later_in_life": "מיועדת לשלב מאוחר יותר בחיים.",
        "no_rush": "אפשר לפתוח מתי שרוצים — או לעולם לא. אין שום לחץ.",
        "open": "פתיחה", "later_btn": "אחר כך", "not_now": "לא עכשיו", "no_msgs": "אין הודעות כרגע.",
        "settings": "הגדרות", "account": "החשבון: <b>{name}</b>",
        "step_away": "אפשר להתרחק בכל רגע. שום דבר כאן לא יבקש לחזור.",
        "notices_on": "הפעלת התראות על הודעות", "notices_off": "כיבוי התראות על הודעות",
        "forget": "מחיקת היסטוריית השיחות שלי", "pause": "השהיית הגישה שלי",
        "discontinue": ("כדי להפסיק לצמיתות (ולמחוק את מה ששיתפת, אם רוצים), אפשר להשתמש ב-"
                        "<code>ido-family discontinue</code> או לפנות לאחראים על הארכיון."),
        "forgotten": "היסטוריית השיחות נמחקה.", "paused_t": "הגישה הושהתה",
        "paused_b": ("הגישה הושהתה. אפשר לחזור בכל עת עם <code>ido-family resume</code>. שיהיה לך טוב."),
        "archive_of": "הארכיון של {name}", "name": "השם שלך", "passphrase": "סיסמה",
        "sign_in": "כניסה", "login_footer": "ייצוג AI שנבנה רק ממה שתועד והוקלט.",
        "bad_login": "השם והסיסמה לא תואמים.",
        "sorry": "סליחה", "back": "חזרה", "not_found": "לא נמצא", "too_large": "הקובץ גדול מדי (עד 300MB).",
    },
}

STATUS_HE = {"draft": "טיוטה", "sealed": "חתום", "released": "זמין", "opened": "נפתח",
             "declined": "לא עכשיו", "deferred": "מאוחר יותר"}
RELEASE_HE = {"event": "לפי אירוע", "date": "לפי תאריך", "manual": "ידני"}
AUTH_LABELS = {"original_statement": "own words", "original_recording": "original recording",
               "documented_memory": "documented", "third_party_account": "told by someone else"}


def esc(s) -> str:
    return html.escape("" if s is None else str(s))


class Session:
    def __init__(self, principal_id: str):
        self.principal_id = principal_id
        self.csrf = secrets.token_urlsafe(24)
        self.talk: talk.TalkSession | None = None
        self.transcript: list[tuple[str, talk.Reply]] = []
        self.interview_session: str | None = None
        self.current_question: str | None = None
        self.flash: str = ""


class App:
    def __init__(self, vault: Vault):
        self.vault = vault
        self.sessions: dict[str, Session] = {}

    # ------------------------------------------------------------------ helpers
    @property
    def lang(self) -> str:
        return i18n.vault_lang(self.vault)

    def w(self, key: str, **kw) -> str:
        table = W.get(self.lang, W["en"])
        s = table.get(key, W["en"][key])
        return s.format(**kw) if kw else s

    def lbl(self, kind: str, value: str) -> str:
        if self.lang == "he":
            if kind == "status":
                return STATUS_HE.get(value, value)
            if kind == "release":
                return RELEASE_HE.get(value, value)
            return i18n.label("he", kind, value)
        if kind == "authenticity":
            return AUTH_LABELS.get(value, value)
        return value.replace("_", " ")

    def name(self) -> str:
        s = self.vault.subject()
        return s["preferred_name"] or s["full_name"].split()[0]

    def principal(self, sess: Session) -> Principal:
        return self.vault.principal(sess.principal_id)

    def is_owner_view(self, me: Principal) -> bool:
        return me.role == "owner" and self.vault.mode == LIVING

    def page(self, me: Principal | None, sess: Session | None, title: str, body: str,
             tab: str = "") -> str:
        nav = ""
        if me is not None:
            if self.is_owner_view(me):
                items = [("/home", "nav_today"), ("/interview", "nav_interview"), ("/add", "nav_add"),
                         ("/memories", "nav_memories"), ("/capsules", "nav_messages"),
                         ("/talk", "nav_preview")]
            else:
                items = [("/talk", "nav_talk"), ("/memories", "nav_memories"),
                         ("/recordings", "nav_recordings"), ("/messages", "nav_messages"),
                         ("/settings", "nav_settings")]
            nav = "<nav>" + "".join(
                f'<a href="{h}" class="{"on" if h == tab else ""}">{esc(self.w(k))}</a>'
                for h, k in items) + "</nav>"
        flash = ""
        if sess is not None and sess.flash:
            flash = f'<p class="ok">{esc(sess.flash)}</p>'
            sess.flash = ""
        lang = self.lang
        direction = "rtl" if lang == "he" else "ltr"
        return f"""<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="{esc(self.name())}">
<meta name="theme-color" content="#7a4f2a"><title>{esc(title)}</title>
<style>{CSS}</style></head><body><main>{flash}{body}</main>{nav}</body></html>"""

    def form(self, sess: Session, action: str, inner: str, enctype: str = "",
             cls: str = "") -> str:
        enc = f' enctype="{enctype}"' if enctype else ""
        c = f' class="{cls}"' if cls else ""
        return (f'<form method="post" action="{action}"{enc}{c}>'
                f'<input type="hidden" name="csrf" value="{esc(sess.csrf)}">{inner}</form>')

    def theme_options(self) -> str:
        return "".join(f'<option value="{t}">{esc(self.lbl("theme", t))}</option>' for t in chronicle.THEMES)

    # ------------------------------------------------------------------ rendering bits
    def render_segments(self, reply: talk.Reply) -> str:
        out, name, lg = [], self.name(), reply.lang
        T = i18n.t
        for s in reply.segments:
            src = s.source
            d = f' dir="{"rtl" if lg == "he" else "ltr"}"'
            if s.label == "SAID":
                meta = " · ".join(x for x in (src.get("date"), src.get("recorded_later")) if x)
                out.append(f'<div class="seg SAID"{d}><div class="tag">{esc(T(lg, "said", name=name))}'
                           f'{" · " + esc(meta) if meta else ""}</div>“{esc(s.text)}”</div>')
            elif s.label == "RECORDED":
                out.append(f'<div class="seg RECORDED"{d}><div class="tag">{esc(T(lg, "recorded"))} · '
                           f'{esc(src.get("date") or T(lg, "undated"))}</div>{esc(s.text)}'
                           f'{self.media_tag(src.get("media_id"), src.get("kind"))}</div>')
            elif s.label == "MEMORY":
                who = f" · {T(lg, 'told_by', who=src['attributed_to'])}" if src.get("attributed_to") else ""
                out.append(f'<div class="seg MEMORY"{d}><div class="tag">{esc(T(lg, "memory"))} · '
                           f'{esc(src.get("date") or T(lg, "date_unknown"))}{esc(who)}</div>{esc(s.text)}</div>')
            elif s.label == "INTERPRETATION":
                out.append(f'<div class="seg INTERPRETATION"{d}><div class="tag">'
                           f'{esc(T(lg, "interpretation", name=name))}</div>{esc(s.text)}</div>')
            elif s.label == "UNKNOWN":
                out.append(f'<div class="seg UNKNOWN"{d}><div class="tag">{esc(T(lg, "cant_know"))}</div>'
                           f'{esc(s.text)}</div>')
            else:
                out.append(f'<div class="seg NOTICE"{d}>{esc(s.text)}</div>')
        return "".join(out)

    def media_tag(self, media_id: str | None, kind: str | None) -> str:
        if not media_id:
            return ""
        url = f"/media/{esc(media_id)}"
        if kind == "audio":
            return f'<audio controls preload="metadata" src="{url}"></audio>'
        if kind == "video":
            return f'<video controls playsinline preload="metadata" src="{url}"></video>'
        if kind == "photo":
            return f'<img src="{url}" alt="">'
        return f'<p><a href="{url}">{esc(self.w("file"))}</a></p>'

    # ------------------------------------------------------------------ owner pages
    def home(self, me, sess):
        cov = interviewer.coverage(self.vault)
        gaps_t = ", ".join(self.lbl("theme", t) for t in cov["undocumented_themes"][:6]) or self.w("none")
        gaps_p = ", ".join(self.lbl("period", p) for p in cov["undocumented_periods"][:6]) or self.w("none")
        kids = "".join(
            f"<p><b>{esc(n)}</b>: " + esc(", ".join(
                f"{self.lbl('facet', k)} {v}" for k, v in f.items() if v)) + (
                f" — {esc(self.w('nothing_yet'))}" if not any(f.values()) else "") + "</p>"
            for n, f in cov["children"].items())
        counts = self.w("counts", m=cov["memories"], t=sum(cov["traits"].values()),
                        f=sum(cov["media"].values()))
        body = f"""<h1>{esc(self.w("hello", name=self.name()))}</h1>
<div class="card"><p>{counts}</p>
<a class="btn" href="/interview">{esc(self.w("answer_today"))}</a></div>
<h2>{esc(self.w("not_documented"))}</h2><div class="card"><p><b>{esc(self.w("themes"))}:</b> {esc(gaps_t)}</p>
<p><b>{esc(self.w("periods"))}:</b> {esc(gaps_p)}</p></div>
{f"<h2>{esc(self.w('your_children'))}</h2><div class='card'>{kids}</div>" if kids else ""}
<p class="muted">{esc(self.w("counts_note"))}</p>
{self.form(sess, "/snapshot", f'<button class="ghost">{esc(self.w("save_snapshot"))}</button>')}
{self.form(sess, "/logout", f'<button class="ghost">{esc(self.w("sign_out"))}</button>')}"""
        return self.page(me, sess, self.w("nav_today"), body, "/home")

    def interview_page(self, me, sess, error: str = ""):
        v = self.vault
        if sess.interview_session is None:
            identity.ensure_birthday_snapshot(v, me)
            sess.interview_session = interviewer.start_session(v, me, "daily")
        q = None
        if sess.current_question:
            row = v.conn.execute("SELECT * FROM interview_questions WHERE id = ? AND status = 'open'",
                                 (sess.current_question,)).fetchone()
            q = row and interviewer._row_q(row)
        if q is None:
            q = interviewer.next_question(v, me, sess.interview_session)
            sess.current_question = q.id if q else None
        title = self.w("interview")
        if q is None:
            return self.page(me, sess, title, f"<h1>{esc(title)}</h1><p>{esc(self.w('no_questions'))}</p>",
                             "/interview")
        qdir = "rtl" if i18n.has_hebrew(q.text) else "ltr"
        follow = f'<p class="muted">{esc(self.w("followup"))}</p>' if q.origin == "follow_up" else ""
        body = f"""<h1>{esc(title)}</h1>{f'<p class="err">{esc(error)}</p>' if error else ''}
<div class="card" dir="{qdir}">{follow}<p style="font-size:1.15em">{esc(q.text)}</p></div>
{self.form(sess, "/interview", f'''<input type="hidden" name="qid" value="{esc(q.id)}">
<label for="a">{esc(self.w("your_answer"))}</label>
<textarea id="a" name="answer" dir="auto" placeholder="{esc(self.w("answer_ph"))}"></textarea>
<label for="w">{esc(self.w("when"))}</label>
<input id="w" name="when" dir="auto" placeholder="{esc(self.w("when_ph"))}">
<label for="vis">{esc(self.w("who_sees"))}</label>
<select id="vis" name="visibility"><option value="family">{esc(self.w("vis_family"))}</option>
<option value="private">{esc(self.w("vis_private"))}</option><option value="never_disclose">{esc(self.w("vis_never"))}</option></select>
<button>{esc(self.w("save_answer"))}</button>''')}
{self.form(sess, "/interview/skip", f'<input type="hidden" name="qid" value="{esc(q.id)}">'
           f'<button class="ghost" name="how" value="later">{esc(self.w("later"))}</button>'
           f'<button class="ghost" name="how" value="skip">{esc(self.w("skip"))}</button>', cls="inline")}
<p class="muted">{esc(self.w("verbatim"))}</p>"""
        return self.page(me, sess, title, body, "/interview")

    def add_page(self, me, sess):
        themes = self.theme_options()
        body = f"""<h1>{esc(self.w("add_title"))}</h1>
<h2>{esc(self.w("journal"))}</h2><div class="card">{self.form(sess, "/journal", f'''
<label for="jt">{esc(self.w("title_opt"))}</label><input id="jt" name="title" dir="auto">
<label for="jb">{esc(self.w("on_mind"))}</label><textarea id="jb" name="text" dir="auto"></textarea>
<label for="jth">{esc(self.w("theme"))}</label><select id="jth" name="theme">{themes}</select>
<button>{esc(self.w("save_entry"))}</button>''')}</div>
<h2>{esc(self.w("media_h"))}</h2><div class="card">{self.form(sess, "/upload", f'''
<label for="f">{esc(self.w("file"))}</label>
<input id="f" type="file" name="file" accept="audio/*,video/*,image/*">
<p class="muted">{esc(self.w("media_note"))}</p>
<label for="ut">{esc(self.w("what_is_it"))}</label><input id="ut" name="title" dir="auto" placeholder="{esc(self.w("what_ph"))}">
<label for="utr">{esc(self.w("transcript"))}</label>
<textarea id="utr" name="transcript" dir="auto"></textarea>
<label for="uth">{esc(self.w("theme"))}</label><select id="uth" name="theme">{themes}</select>
<button>{esc(self.w("upload"))}</button>''', enctype="multipart/form-data")}</div>"""
        return self.page(me, sess, self.w("nav_add"), body, "/add")

    def capsules_page(self, me, sess):
        v = self.vault
        family = [r for r in v.conn.execute(
            "SELECT id, display_name FROM principals WHERE role != 'owner' ORDER BY display_name")]
        opts = "".join(f'<option value="{r["id"]}">{esc(r["display_name"])}</option>' for r in family)
        occ = "".join(f'<option value="{o}">{esc(self.lbl("occasion", o))}</option>' for o in capsules.OCCASIONS)
        items = []
        for r in capsules.list_all(v, me):
            who = v.principal(r["recipient_id"]).display_name
            seal = "" if r["status"] != "draft" else self.form(
                sess, f"/capsules/{r['id']}/seal",
                f'<button class="ghost">{esc(self.w("seal"))}</button>', cls="inline")
            meta = self.w("cap_meta", who=who, occasion=self.lbl("occasion", r["occasion"]),
                          release=self.lbl("release", r["release_type"]),
                          detail=r["release_date"] or r["release_event"] or "")
            items.append(f'<div class="card"><b>{esc(r["title"])}</b> <span class="badge">'
                         f'{esc(self.lbl("status", r["status"]))}</span><p class="muted">{esc(meta)}</p>'
                         f'{seal}</div>')
        create = self.form(sess, "/capsules", f'''
<label for="ct">{esc(self.w("title"))}</label><input id="ct" name="title" dir="auto" required>
<label for="cto">{esc(self.w("for"))}</label><select id="cto" name="to">{opts}</select>
<label for="co">{esc(self.w("occasion"))}</label><select id="co" name="occasion">{occ}</select>
<label for="cb">{esc(self.w("your_message"))}</label><textarea id="cb" name="body" dir="auto"></textarea>
<label for="cf">{esc(self.w("attach"))}</label>
<input id="cf" type="file" name="file" accept="audio/*,video/*">
<label for="cr">{esc(self.w("release_when"))}</label>
<select id="cr" name="release"><option value="event">{esc(self.w("rel_event"))}</option>
<option value="date">{esc(self.w("rel_date"))}</option><option value="manual">{esc(self.w("rel_manual"))}</option></select>
<label for="cd">{esc(self.w("date_l"))}</label><input id="cd" type="date" name="date">
<label for="ce">{esc(self.w("event_l"))}</label><input id="ce" name="event" dir="auto" placeholder="{esc(self.w("event_ph"))}">
<button>{esc(self.w("save_draft"))}</button>''', enctype="multipart/form-data") if family else \
            f"<p>{esc(self.w('add_family_first'))}</p>"
        body = (f"<h1>{esc(self.w('cap_title'))}</h1>"
                f"{''.join(items) or '<p class=muted>' + esc(self.w('none_yet')) + '</p>'}"
                f"<h2>{esc(self.w('new_msg'))}</h2><div class='card'>{create}</div>"
                f"<p class='muted'>{esc(self.w('recipients_choose'))}</p>")
        return self.page(me, sess, self.w("cap_title"), body, "/capsules")

    # ------------------------------------------------------------------ shared / family pages
    def memories_page(self, me, sess, query: str = ""):
        v = self.vault
        rows = chronicle.search_memories(v, me, query, limit=40) if query else \
            list(reversed(chronicle.timeline(v, me)))[:60]
        if not query and me.role != "owner":
            rows += [r for r in chronicle.timeline(v, me, "posthumous")][:20]
        items = []
        lg = self.lang
        for r in rows:
            when = r["date_text"] or r["date_start"] or ""
            mtag = ""
            if r["media_id"]:
                m = v.conn.execute("SELECT * FROM media WHERE id = ?", (r["media_id"],)).fetchone()
                if m and auth.can_view(v, me, "media", m) and (
                        me.role == "owner" or auth.media_modality(m["kind"]) in me.modalities):
                    mtag = self.media_tag(m["id"], m["kind"])
            who = f" · {esc(i18n.t(lg, 'told_by', who=r['attributed_to']))}" if r["attributed_to"] else ""
            layer = f" · {esc(i18n.t(lg, 'shared_by_family'))}" if r["layer"] == "posthumous" else ""
            body = r["body"] if not r["body"].startswith("[original audio") else ""
            items.append(f'<div class="card" dir="auto"><b>{esc(r["title"])}</b><p class="muted">{esc(when)} '
                         f'<span class="badge">{esc(self.lbl("authenticity", r["authenticity"]))}'
                         f'</span>{who}{layer}</p><p style="white-space:pre-wrap">{esc(body)}</p>{mtag}</div>')
        body = f"""<h1>{esc(self.w("memories"))}</h1><form method="get" action="/memories">
<input name="q" value="{esc(query)}" dir="auto" placeholder="{esc(self.w("search_ph"))}"></form>
{''.join(items) or f'<p class="muted">{esc(self.w("nothing_found"))}</p>'}"""
        return self.page(me, sess, self.w("memories"), body, "/memories")

    def talk_page(self, me, sess, error: str = ""):
        name = self.name()
        if sess.talk is None:
            try:
                sess.talk = talk.TalkSession(self.vault, me)
            except IdoError as exc:
                return self.page(me, sess, self.w("nav_talk"),
                                 f"<h1>{esc(self.w('nav_talk'))}</h1><p>{esc(exc)}</p>", "/talk")
        n = len(sess.transcript)
        hist = "".join(f'<div class="you"{" id=latest" if i == n - 1 else ""}><span dir="auto">{esc(q)}</span></div>'
                       f'{self.render_segments(r)}' for i, (q, r) in enumerate(sess.transcript))
        snaps = [s for s in identity.snapshots(self.vault) if not s["is_final"]]
        then_opts = "".join(f'<option value="{esc(s["label"])}">{esc(s["label"])}</option>' for s in snaps)
        hist_label = esc(self.w("as_of", label=sess.talk.snapshot["label"])) if sess.talk.historical else ""
        intro = "" if sess.transcript else f'<p class="muted">{esc(self.w("ask_intro", name=name))}</p>'
        body = f"""<h1>{esc(name)}{hist_label}</h1>{intro}{hist}
{f'<p class="err">{esc(error)}</p>' if error else ''}
{self.form(sess, "/talk", f'<label for="m">{esc(self.w("your_question"))}</label>'
           f'<textarea id="m" name="message" dir="auto" style="min-height:4em" required></textarea>'
           f'<button>{esc(self.w("ask"))}</button>')}
<details class="card"><summary>{esc(self.w("earlier", name=name))}</summary>
{self.form(sess, "/talk/new", f'<select name="then"><option value="">{esc(self.w("latest"))}</option>{then_opts}</select>'
           f'<button class="ghost">{esc(self.w("new_conv"))}</button>')}</details>"""
        return self.page(me, sess, self.w("nav_talk"), body, "/talk")

    def recordings_page(self, me, sess):
        rows = [r for k in ("audio", "video", "photo") for r in media.accessible(self.vault, me, k)]
        items = "".join(f'<div class="card"><b dir="auto">{esc(r["description"] or r["original_filename"])}</b>'
                        f'<p class="muted">{esc(r["recorded_at"] or i18n.t(self.lang, "undated"))}</p>'
                        f'{self.media_tag(r["id"], r["kind"])}</div>' for r in rows)
        body = (f"<h1>{esc(self.w('rec_title'))}</h1>"
                f"{items or '<p class=muted>' + esc(self.w('rec_none')) + '</p>'}")
        return self.page(me, sess, self.w("rec_title"), body, "/recordings")

    def messages_page(self, me, sess, opened: dict | None = None):
        v = self.vault
        parts = [f"<h1>{esc(self.w('msgs'))}</h1>"]
        if opened:
            parts.append(f'<div class="card" dir="auto"><b>{esc(opened["title"])}</b><p class="muted">'
                         f'{esc(self.w("sealed_on", date=opened["sealed_at"][:10], name=self.name()))}</p>'
                         f'<p style="white-space:pre-wrap">{esc(opened["text"])}</p>'
                         f'{self.media_tag(opened["media"]["id"], opened["media"]["kind"]) if opened["media"] else ""}'
                         f'</div>')
        items = capsules.available_for(v, me)
        if not items and not opened:
            parts.append(f"<p class='muted'>{esc(self.w('no_msgs'))}</p>")
        for c in items:
            occ = esc(self.lbl("occasion", c["occasion"]))
            if c["age_locked"]:
                parts.append(f'<div class="card">{esc(self.w("msg_for"))} {occ}'
                             f'<p class="muted">{esc(self.w("later_in_life"))}</p></div>')
                continue
            parts.append(f'<div class="card">{esc(self.w("msg_for"))} <b>{occ}</b>'
                         f' <span class="badge">{esc(self.lbl("status", c["status"]))}</span>'
                         f'<p class="muted">{esc(self.w("no_rush"))}</p>'
                         + self.form(sess, f"/messages/{c['id']}/open",
                                     f"<button>{esc(self.w('open'))}</button>", cls="inline")
                         + self.form(sess, f"/messages/{c['id']}/later",
                                     f'<button class="ghost">{esc(self.w("later_btn"))}</button>', cls="inline")
                         + self.form(sess, f"/messages/{c['id']}/decline",
                                     f'<button class="ghost">{esc(self.w("not_now"))}</button>', cls="inline")
                         + "</div>")
        return self.page(me, sess, self.w("msgs"), "".join(parts), "/messages")

    def settings_page(self, me, sess):
        notify = self.w("notices_off" if me.capsule_notifications else "notices_on")
        body = f"""<h1>{esc(self.w("settings"))}</h1><div class="card"><p>{self.w("account", name=esc(me.display_name))}</p>
<p class="muted">{esc(self.w("step_away"))}</p>
{self.form(sess, "/settings/notify", f'<input type="hidden" name="on" value="{"0" if me.capsule_notifications else "1"}">'
           f'<button class="ghost">{esc(notify)}</button>')}
{self.form(sess, "/settings/forget", f'<button class="ghost">{esc(self.w("forget"))}</button>')}
{self.form(sess, "/settings/pause", f'<button class="ghost">{esc(self.w("pause"))}</button>')}
{self.form(sess, "/logout", f'<button class="ghost">{esc(self.w("sign_out"))}</button>')}</div>
<p class="muted">{self.w("discontinue")}</p>"""
        return self.page(me, sess, self.w("settings"), body, "/settings")

    def login_page(self, error: str = "") -> str:
        body = f"""<h1>{esc(self.w("archive_of", name=self.name()))}</h1>
{f'<p class="err">{esc(error)}</p>' if error else ''}
<form method="post" action="/login">
<label for="n">{esc(self.w("name"))}</label><input id="n" name="name" dir="auto" autocomplete="username" autocapitalize="words">
<label for="p">{esc(self.w("passphrase"))}</label><input id="p" name="passphrase" type="password" autocomplete="current-password">
<button>{esc(self.w("sign_in"))}</button></form>
<p class="muted">{esc(self.w("login_footer"))}</p>"""
        return self.page(None, None, self.w("sign_in"), body)

    def problem(self, me, sess, message: str) -> str:
        return self.page(me, sess, self.w("sorry"), f"<h1>{esc(self.w('sorry'))}</h1><p>{esc(message)}</p>"
                         f"<p><a href='/'>{esc(self.w('back'))}</a></p>")


# ---------------------------------------------------------------------- HTTP layer
class Handler(http.server.BaseHTTPRequestHandler):
    app: App  # set on the class by make_server
    server_version = "ido"
    sys_version = ""

    def log_message(self, fmt, *args):  # quiet; never log request contents
        pass

    # ---- plumbing
    def _send(self, body: str | bytes, status: int = 200, ctype: str = "text/html; charset=utf-8",
              headers: dict | None = None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                         "media-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _redirect(self, to: str, headers: dict | None = None):
        h = {"Location": to}
        h.update(headers or {})
        self._send(b"", 303, "text/plain", h)

    def _session(self) -> Session | None:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            k, _, val = part.strip().partition("=")
            if k == "ido_session":
                return self.app.sessions.get(val)
        return None

    def _token(self) -> str | None:
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, val = part.strip().partition("=")
            if k == "ido_session":
                return val
        return None

    def _form(self) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            raise IdoError(self.app.w("too_large"))
        raw = self.rfile.read(length) if length else b""
        ctype = self.headers.get("Content-Type", "")
        fields: dict[str, str] = {}
        files: dict[str, tuple[str, bytes]] = {}
        if ctype.startswith("multipart/form-data"):
            msg = BytesParser(policy=policy.HTTP).parsebytes(
                f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode() + raw)
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if not name:
                    continue
                filename = part.get_filename()
                payload = part.get_payload(decode=True) or b""
                if filename:
                    if payload:
                        files[name] = (Path(filename).name, payload)
                else:
                    fields[name] = payload.decode("utf-8", "replace")
        else:
            for k, vals in urllib.parse.parse_qs(raw.decode("utf-8", "replace"),
                                                  keep_blank_values=True).items():
                fields[k] = vals[0]
        return fields, files

    # ---- routing
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        app = self.app
        url = urllib.parse.urlparse(self.path)
        path, qs = url.path, urllib.parse.parse_qs(url.query)
        if path == "/login":
            return self._send(app.login_page())
        sess = self._session()
        if sess is None:
            return self._redirect("/login")
        try:
            me = app.principal(sess)
            if me.status != "active" or (me.role == "owner" and app.vault.mode == LEGACY):
                app.sessions.pop(self._token() or "", None)
                return self._redirect("/login")
            owner_view = app.is_owner_view(me)
            if path == "/":
                return self._redirect("/home" if owner_view else "/talk")
            if path.startswith("/media/"):
                return self._media(me, path.split("/", 2)[2])
            if owner_view and path == "/home":
                return self._send(app.home(me, sess))
            if owner_view and path == "/interview":
                return self._send(app.interview_page(me, sess))
            if owner_view and path == "/add":
                return self._send(app.add_page(me, sess))
            if owner_view and path == "/capsules":
                return self._send(app.capsules_page(me, sess))
            if path == "/memories":
                return self._send(app.memories_page(me, sess, (qs.get("q") or [""])[0]))
            if path == "/talk":
                return self._send(app.talk_page(me, sess))
            if path == "/recordings":
                return self._send(app.recordings_page(me, sess))
            if path == "/messages":
                return self._send(app.messages_page(me, sess))
            if path == "/settings" and not owner_view:
                return self._send(app.settings_page(me, sess))
            return self._send(app.page(me, sess, app.w("not_found"),
                                       f"<h1>{esc(app.w('not_found'))}</h1>"), 404)
        except IdoError as exc:
            return self._send(app.problem(None, None, str(exc)), 400)

    def do_POST(self):
        app = self.app
        path = urllib.parse.urlparse(self.path).path
        try:
            fields, files = self._form()
        except IdoError as exc:
            return self._send(app.problem(None, None, str(exc)), 413)
        if path == "/login":
            return self._login(fields)
        sess = self._session()
        if sess is None:
            return self._redirect("/login")
        if not secrets.compare_digest(fields.get("csrf", ""), sess.csrf):
            return self._send("forbidden", 403, "text/plain")
        if path == "/logout":
            app.sessions.pop(self._token() or "", None)
            return self._redirect("/login", {"Set-Cookie": "ido_session=; Max-Age=0; Path=/"})
        try:
            me = app.principal(sess)
            if me.status != "active" or (me.role == "owner" and app.vault.mode == LEGACY):
                return self._redirect("/login")
            return self._post(app, me, sess, path, fields, files)
        except IdoError as exc:
            back = {"/interview": app.interview_page, "/talk": app.talk_page}.get(path)
            if back:
                return self._send(back(me, sess, str(exc)))
            return self._send(app.problem(me, sess, str(exc)), 400)

    def _login(self, fields):
        app = self.app
        try:
            me = auth.authenticate(app.vault, fields.get("name", "").strip(), fields.get("passphrase", ""))
        except IdoError:
            return self._send(app.login_page(app.w("bad_login")), 401)
        token = secrets.token_urlsafe(32)
        app.sessions[token] = Session(me.id)
        return self._redirect("/", {"Set-Cookie": f"ido_session={token}; HttpOnly; SameSite=Strict; Path=/"})

    def _post(self, app: App, me, sess, path, fields, files):
        v = app.vault
        owner_view = app.is_owner_view(me)
        if owner_view and path == "/interview":
            text = fields.get("answer", "").strip()
            if not text:
                return self._send(app.interview_page(me, sess, app.w("write_first")))
            vis = fields.get("visibility", "family")
            interviewer.answer(v, me, fields["qid"], text, date_text=fields.get("when", "").strip(),
                               visibility=vis if vis in ("family", "private", "never_disclose") else "family")
            sess.current_question = None
            sess.flash = app.w("saved_answer")
            return self._redirect("/interview")
        if owner_view and path == "/interview/skip":
            interviewer.skip(v, me, fields["qid"], defer=fields.get("how") == "later")
            sess.current_question = None
            return self._redirect("/interview")
        if owner_view and path == "/journal":
            if not fields.get("text", "").strip():
                raise IdoError(app.w("empty_journal"))
            theme = fields.get("theme") if fields.get("theme") in chronicle.THEMES else "everyday_life"
            interviewer.journal(v, me, fields["text"].strip(), fields.get("title") or None, [theme])
            sess.flash = app.w("journal_saved")
            return self._redirect("/add")
        if owner_view and path == "/upload":
            return self._upload(app, me, sess, fields, files)
        if owner_view and path == "/snapshot":
            identity.take_snapshot(v, me)
            sess.flash = app.w("snapshot_saved")
            return self._redirect("/home")
        if owner_view and path == "/capsules":
            mid = None
            if "file" in files:
                mid = self._ingest_upload(me, files["file"], fields.get("title", "capsule recording"))
            capsules.create(v, me, title=fields.get("title", "").strip() or "A message",
                            occasion=fields.get("occasion", "other"), recipient_id=fields["to"],
                            body_text=fields.get("body", ""), media_id=mid,
                            release_type=fields.get("release", "manual"),
                            release_date=fields.get("date") or None,
                            release_event=fields.get("event") or None)
            sess.flash = app.w("draft_saved")
            return self._redirect("/capsules")
        if owner_view and path.startswith("/capsules/") and path.endswith("/seal"):
            capsules.seal(v, me, path.split("/")[2])
            sess.flash = app.w("sealed")
            return self._redirect("/capsules")
        if path == "/talk":
            msg = fields.get("message", "").strip()
            if msg:
                if sess.talk is None:
                    sess.talk = talk.TalkSession(v, me)
                sess.transcript.append((msg, sess.talk.ask(msg)))
            return self._redirect("/talk#latest")
        if path == "/talk/new":
            sess.talk = talk.TalkSession(v, me, fields.get("then") or None)
            sess.transcript = []
            return self._redirect("/talk")
        if path.startswith("/messages/"):
            _, _, cid, action = path.split("/")
            if action == "open":
                opened = capsules.open_capsule(v, me, cid)
                return self._send(app.messages_page(me, sess, opened))
            capsules.respond(v, me, cid, {"later": "defer", "decline": "decline"}[action])
            return self._redirect("/messages")
        if not owner_view and path == "/settings/notify":
            auth.set_capsule_notifications(v, me, fields.get("on") == "1")
            return self._redirect("/settings")
        if not owner_view and path == "/settings/forget":
            talk.delete_my_conversations(v, me)
            sess.talk, sess.transcript = None, []
            sess.flash = app.w("forgotten")
            return self._redirect("/settings")
        if not owner_view and path == "/settings/pause":
            auth.set_status(v, me, me.id, "paused")
            app.sessions.pop(self._token() or "", None)
            return self._send(app.page(None, None, app.w("paused_t"),
                                       f"<h1>{esc(app.w('paused_t'))}</h1><p>{app.w('paused_b')}</p>"))
        return self._send("not found", 404, "text/plain")

    def _ingest_upload(self, me, upload: tuple[str, bytes], title: str) -> str:
        filename, data = upload
        with tempfile.TemporaryDirectory(dir=self.app.vault.path) as td:
            p = Path(td) / (filename or "upload.bin")
            p.write_bytes(data)
            return media.ingest(self.app.vault, me, p, description=title, recorded_at=today(),
                                likeness=True)

    def _upload(self, app, me, sess, fields, files):
        if "file" not in files:
            raise IdoError(app.w("choose_file"))
        v = app.vault
        title = fields.get("title", "").strip() or files["file"][0]
        transcript = fields.get("transcript", "").strip() or None
        theme = fields.get("theme") if fields.get("theme") in chronicle.THEMES else "everyday_life"
        mime = mimetypes.guess_type(files["file"][0])[0] or ""
        if mime.startswith("image/"):
            mid = self._ingest_upload(me, files["file"], title)
            chronicle.add_memory(v, me, chronicle.MemoryInput(
                title=title, body=transcript or title, source_type="photo", source_ref=mid,
                authenticity="original_statement", date_start=today(), date_precision="day",
                themes=[theme], media_id=mid))
        else:
            filename, data = files["file"]
            with tempfile.TemporaryDirectory(dir=v.path) as td:
                p = Path(td) / (filename or "recording.m4a")
                p.write_bytes(data)
                interviewer.voice_entry(v, me, str(p), title, transcript, themes=[theme])
        sess.flash = app.w("upload_saved")
        return self._redirect("/add")

    def _media(self, me, media_id: str):
        v = self.app.vault
        row = v.conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        if row is None or not auth.can_view(v, me, "media", row) or (
                me.role != "owner" and auth.media_modality(row["kind"]) not in me.modalities):
            return self._send("not found", 404, "text/plain")
        path = media.path_of(v, row)
        size = path.stat().st_size
        rng = self.headers.get("Range")
        start, end, status = 0, size - 1, 200
        if rng and rng.startswith("bytes="):  # Safari needs byte ranges for audio/video
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start = int(a)
                    end = min(int(b), size - 1) if b else size - 1
                else:
                    start = max(0, size - int(b))
                status = 206
            except ValueError:
                pass
            if start > end or start >= size:
                return self._send(b"", 416, "text/plain", {"Content-Range": f"bytes */{size}"})
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", row["mime"])
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1 << 16, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)


def make_server(vault: Vault, host: str = "127.0.0.1", port: int = 8765) -> http.server.HTTPServer:
    """Single-threaded on purpose: one SQLite connection, one request at a time."""
    handler = type("IdoHandler", (Handler,), {"app": App(vault)})
    return http.server.HTTPServer((host, port), handler)


def lan_addresses() -> list[str]:
    out = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packets are sent; picks the LAN interface
        out.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(out)
