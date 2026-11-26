"""`ido serve` — a phone-friendly web interface (iPhone Safari first).

Pure Python standard library, server-rendered HTML, zero JavaScript, no
external assets, no cloud. Two experiences behind one login:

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

from . import auth, capsules, chronicle, identity, interviewer, media, talk
from .core import LEGACY, LIVING, IdoError, Principal, Vault, today

MAX_UPLOAD = 300 * 1024 * 1024  # 300 MB — enough for a long phone video

CSS = """
:root{--bg:#faf8f5;--fg:#1f1d1a;--muted:#6b665e;--card:#fff;--line:#e7e2da;--accent:#7a4f2a;
--said:#2f6b3a;--rec:#2a5a7a;--mem:#6b4f8a;--interp:#9a6a00;--unk:#666;--notice:#555}
@media (prefers-color-scheme:dark){:root{--bg:#161412;--fg:#ece7e0;--muted:#a39d94;--card:#201d1a;
--line:#34302b;--accent:#d9a575;--said:#7fc48c;--rec:#7fb5d9;--mem:#b9a1d9;--interp:#e0b44a;
--unk:#aaa;--notice:#bbb}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:18px/1.5 -apple-system,system-ui,sans-serif;
padding:16px 16px calc(84px + env(safe-area-inset-bottom))}
main{max-width:640px;margin:0 auto}h1{font-size:1.5em;margin:.4em 0 .6em}h2{font-size:1.15em;margin:1.2em 0 .4em}
a{color:var(--accent)}p{margin:.5em 0}.muted{color:var(--muted);font-size:.9em}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px;margin:12px 0}
label{display:block;margin:12px 0 4px;font-weight:600}
input,textarea,select{width:100%;font:inherit;padding:12px;border:1px solid var(--line);border-radius:10px;
background:var(--card);color:var(--fg)}textarea{min-height:9em}
button,.btn{display:inline-block;font:inherit;font-weight:600;padding:12px 18px;border-radius:12px;border:0;
background:var(--accent);color:#fff;margin:10px 8px 0 0;text-decoration:none;-webkit-appearance:none}
button.ghost,.btn.ghost{background:transparent;color:var(--accent);border:1px solid var(--line)}
form.inline{display:inline}
nav{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--line);
display:flex;justify-content:space-around;padding:8px 4px calc(8px + env(safe-area-inset-bottom))}
nav a{text-decoration:none;color:var(--muted);font-size:.78em;text-align:center;flex:1;padding:4px}
nav a.on{color:var(--accent);font-weight:700}
.seg{border-left:4px solid var(--line);padding:6px 0 6px 12px;margin:10px 0}
.seg .tag{font-size:.75em;font-weight:700;letter-spacing:.03em;text-transform:uppercase}
.SAID{border-color:var(--said)}.SAID .tag{color:var(--said)}
.RECORDED{border-color:var(--rec)}.RECORDED .tag{color:var(--rec)}
.MEMORY{border-color:var(--mem)}.MEMORY .tag{color:var(--mem)}
.INTERPRETATION{border-color:var(--interp)}.INTERPRETATION .tag{color:var(--interp)}
.UNKNOWN{border-color:var(--unk)}.UNKNOWN .tag{color:var(--unk)}
.NOTICE{border-color:var(--notice);color:var(--notice);font-size:.93em}
.you{text-align:right;margin:18px 0 6px}.you span{display:inline-block;background:var(--line);
padding:8px 12px;border-radius:14px 14px 4px 14px;text-align:left}
audio,video,img{width:100%;border-radius:10px;margin-top:6px}
.badge{font-size:.72em;border:1px solid var(--line);border-radius:8px;padding:1px 6px;color:var(--muted)}
.ok{color:var(--said);font-weight:600}.err{color:#b3261e;font-weight:600}
"""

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
                items = [("/home", "Today"), ("/interview", "Interview"), ("/add", "Add"),
                         ("/memories", "Memories"), ("/capsules", "Messages"), ("/talk", "Preview")]
            else:
                items = [("/talk", "Talk"), ("/memories", "Memories"), ("/recordings", "Recordings"),
                         ("/messages", "Messages"), ("/settings", "Settings")]
            nav = "<nav>" + "".join(
                f'<a href="{h}" class="{"on" if h == tab else ""}">{esc(t)}</a>' for h, t in items) + "</nav>"
        flash = ""
        if sess is not None and sess.flash:
            flash = f'<p class="ok">{esc(sess.flash)}</p>'
            sess.flash = ""
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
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

    # ------------------------------------------------------------------ rendering bits
    def render_segments(self, reply: talk.Reply) -> str:
        out, name = [], self.name()
        for s in reply.segments:
            src = s.source
            if s.label == "SAID":
                meta = " · ".join(x for x in (src.get("date"), src.get("recorded_later")) if x)
                out.append(f'<div class="seg SAID"><div class="tag">{esc(name)} said'
                           f'{" · " + esc(meta) if meta else ""}</div>“{esc(s.text)}”</div>')
            elif s.label == "RECORDED":
                out.append(f'<div class="seg RECORDED"><div class="tag">Original recording · '
                           f'{esc(src.get("date") or "undated")}</div>{esc(s.text)}'
                           f'{self.media_tag(src.get("media_id"), src.get("kind"))}</div>')
            elif s.label == "MEMORY":
                who = f" · as told by {src['attributed_to']}" if src.get("attributed_to") else ""
                out.append(f'<div class="seg MEMORY"><div class="tag">Documented memory · '
                           f'{esc(src.get("date") or "date unknown")}{esc(who)}</div>{esc(s.text)}</div>')
            elif s.label == "INTERPRETATION":
                out.append(f'<div class="seg INTERPRETATION"><div class="tag">Interpretation — '
                           f'generated by AI, not {esc(name)}\'s words</div>{esc(s.text)}</div>')
            elif s.label == "UNKNOWN":
                out.append(f'<div class="seg UNKNOWN"><div class="tag">Can\'t know</div>{esc(s.text)}</div>')
            else:
                out.append(f'<div class="seg NOTICE">{esc(s.text)}</div>')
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
        return f'<p><a href="{url}">Open file</a></p>'

    # ------------------------------------------------------------------ owner pages
    def home(self, me, sess):
        cov = interviewer.coverage(self.vault)
        gaps_t = ", ".join(t.replace("_", " ") for t in cov["undocumented_themes"][:6]) or "none"
        gaps_p = ", ".join(p.replace("_", " ") for p in cov["undocumented_periods"][:6]) or "none"
        kids = "".join(
            f"<p><b>{esc(n)}</b>: " + ", ".join(
                f"{k.replace('_', ' ')} {v}" for k, v in f.items() if v) + (
                " — nothing yet" if not any(f.values()) else "") + "</p>"
            for n, f in cov["children"].items())
        body = f"""<h1>Hello, {esc(self.name())}</h1>
<div class="card"><p>Your life record: <b>{cov['memories']}</b> memories,
<b>{sum(cov['traits'].values())}</b> traits, <b>{sum(cov['media'].values())}</b> original files.</p>
<a class="btn" href="/interview">Answer today's question</a></div>
<h2>Not documented yet</h2><div class="card"><p><b>Themes:</b> {esc(gaps_t)}</p>
<p><b>Life periods:</b> {esc(gaps_p)}</p></div>
{"<h2>Your children</h2><div class='card'>" + kids + "</div>" if kids else ""}
<p class="muted">These are counts of what is written down — not a measure of you.</p>
{self.form(sess, "/snapshot", '<button class="ghost">Save a snapshot of who I am today</button>')}
{self.form(sess, "/logout", '<button class="ghost">Sign out</button>')}"""
        return self.page(me, sess, "Today", body, "/home")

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
        if q is None:
            return self.page(me, sess, "Interview", "<h1>Interview</h1><p>No questions right now.</p>",
                             "/interview")
        follow = '<p class="muted">Follow-up</p>' if q.origin == "follow_up" else ""
        body = f"""<h1>Interview</h1>{f'<p class="err">{esc(error)}</p>' if error else ''}
<div class="card">{follow}<p style="font-size:1.15em">{esc(q.text)}</p></div>
{self.form(sess, "/interview", f'''<input type="hidden" name="qid" value="{esc(q.id)}">
<label for="a">Your answer, in your own words</label>
<textarea id="a" name="answer" placeholder="Take your time. Tip: tap the microphone on the keyboard to dictate."></textarea>
<label for="w">When was this, roughly? (optional)</label>
<input id="w" name="when" placeholder="e.g. summer 1987, when I was 12">
<label for="vis">Who may see this?</label>
<select id="vis" name="visibility"><option value="family">My family</option>
<option value="private">Only me</option><option value="never_disclose">Never disclose</option></select>
<button>Save answer</button>''')}
{self.form(sess, "/interview/skip", f'<input type="hidden" name="qid" value="{esc(q.id)}">'
           '<button class="ghost" name="how" value="later">Ask me later</button>'
           '<button class="ghost" name="how" value="skip">Skip</button>', cls="inline")}
<p class="muted">Your answer is saved exactly as you write it. Nothing is ever made up.</p>"""
        return self.page(me, sess, "Interview", body, "/interview")

    def add_page(self, me, sess):
        themes = "".join(f'<option value="{t}">{t.replace("_", " ")}</option>' for t in chronicle.THEMES)
        body = f"""<h1>Add to your life record</h1>
<h2>Journal</h2><div class="card">{self.form(sess, "/journal", f'''
<label for="jt">Title (optional)</label><input id="jt" name="title">
<label for="jb">What's on your mind?</label><textarea id="jb" name="text"></textarea>
<label for="jth">Theme</label><select id="jth" name="theme">{themes}</select>
<button>Save entry</button>''')}</div>
<h2>Voice, video or photo</h2><div class="card">{self.form(sess, "/upload", f'''
<label for="f">File</label>
<input id="f" type="file" name="file" accept="audio/*,video/*,image/*">
<p class="muted">Record a video or take a photo here, or choose a Voice Memo you saved to Files.
The original is kept exactly as recorded.</p>
<label for="ut">What is it?</label><input id="ut" name="title" placeholder="e.g. Telling Noa about my father">
<label for="utr">Transcript or description, in your words (optional)</label>
<textarea id="utr" name="transcript"></textarea>
<label for="uth">Theme</label><select id="uth" name="theme">{themes}</select>
<button>Upload</button>''', enctype="multipart/form-data")}</div>"""
        return self.page(me, sess, "Add", body, "/add")

    def capsules_page(self, me, sess):
        v = self.vault
        family = [r for r in v.conn.execute(
            "SELECT id, display_name FROM principals WHERE role != 'owner' ORDER BY display_name")]
        opts = "".join(f'<option value="{r["id"]}">{esc(r["display_name"])}</option>' for r in family)
        occ = "".join(f'<option value="{o}">{o.replace("_", " ")}</option>' for o in capsules.OCCASIONS)
        rows = capsules.list_all(v, me)
        items = []
        for r in rows:
            who = v.principal(r["recipient_id"]).display_name
            seal = "" if r["status"] != "draft" else self.form(
                sess, f"/capsules/{r['id']}/seal",
                '<button class="ghost">Seal (cannot be changed after)</button>', cls="inline")
            items.append(f'<div class="card"><b>{esc(r["title"])}</b> <span class="badge">'
                         f'{esc(r["status"])}</span><p class="muted">For {esc(who)} · '
                         f'{esc(r["occasion"].replace("_", " "))} · release: {esc(r["release_type"])}'
                         f' {esc(r["release_date"] or r["release_event"] or "")}</p>{seal}</div>')
        create = self.form(sess, "/capsules", f'''
<label for="ct">Title</label><input id="ct" name="title" required>
<label for="cto">For</label><select id="cto" name="to">{opts}</select>
<label for="co">Occasion</label><select id="co" name="occasion">{occ}</select>
<label for="cb">Your message</label><textarea id="cb" name="body"></textarea>
<label for="cf">Or attach a recording (optional)</label>
<input id="cf" type="file" name="file" accept="audio/*,video/*">
<label for="cr">When may it be released?</label>
<select id="cr" name="release"><option value="event">When an event happens</option>
<option value="date">On a date</option><option value="manual">When a custodian decides</option></select>
<label for="cd">Date (for date release)</label><input id="cd" type="date" name="date">
<label for="ce">Event (for event release)</label><input id="ce" name="event" placeholder="e.g. Noa's wedding">
<button>Save draft</button>''', enctype="multipart/form-data") if family else \
            "<p>Add family members first (with the `ido principal add` command).</p>"
        body = (f"<h1>Messages for the future</h1>{''.join(items) or '<p class=muted>None yet.</p>'}"
                f"<h2>New message</h2><div class='card'>{create}</div>"
                "<p class='muted'>Recipients always choose whether and when to open a message.</p>")
        return self.page(me, sess, "Messages", body, "/capsules")

    # ------------------------------------------------------------------ shared / family pages
    def memories_page(self, me, sess, query: str = ""):
        v = self.vault
        rows = chronicle.search_memories(v, me, query, limit=40) if query else \
            list(reversed(chronicle.timeline(v, me)))[:60]
        if not query and me.role != "owner":
            rows += [r for r in chronicle.timeline(v, me, "posthumous")][:20]
        items = []
        for r in rows:
            when = r["date_text"] or r["date_start"] or ""
            mtag = ""
            if r["media_id"]:
                m = v.conn.execute("SELECT * FROM media WHERE id = ?", (r["media_id"],)).fetchone()
                if m and auth.can_view(v, me, "media", m) and (
                        me.role == "owner" or auth.media_modality(m["kind"]) in me.modalities):
                    mtag = self.media_tag(m["id"], m["kind"])
            who = f" · told by {esc(r['attributed_to'])}" if r["attributed_to"] else ""
            layer = " · shared by family" if r["layer"] == "posthumous" else ""
            body = r["body"] if not r["body"].startswith("[original audio") else ""
            items.append(f'<div class="card"><b>{esc(r["title"])}</b><p class="muted">{esc(when)} '
                         f'<span class="badge">{esc(AUTH_LABELS.get(r["authenticity"], r["authenticity"]))}'
                         f'</span>{who}{layer}</p><p>{esc(body)}</p>{mtag}</div>')
        body = f"""<h1>Memories</h1><form method="get" action="/memories">
<input name="q" value="{esc(query)}" placeholder="Search memories"></form>
{''.join(items) or '<p class="muted">Nothing found.</p>'}"""
        return self.page(me, sess, "Memories", body, "/memories")

    def talk_page(self, me, sess, error: str = ""):
        name = self.name()
        if sess.talk is None:
            try:
                sess.talk = talk.TalkSession(self.vault, me)
            except IdoError as exc:
                return self.page(me, sess, "Talk", f"<h1>Talk</h1><p>{esc(exc)}</p>", "/talk")
        n = len(sess.transcript)
        hist = "".join(f'<div class="you"{" id=latest" if i == n - 1 else ""}><span>{esc(q)}</span></div>'
                       f'{self.render_segments(r)}' for i, (q, r) in enumerate(sess.transcript))
        snaps = [s for s in identity.snapshots(self.vault) if not s["is_final"]]
        then_opts = "".join(f'<option value="{esc(s["label"])}">{esc(s["label"])}</option>' for s in snaps)
        hist_label = (f" — as of {esc(sess.talk.snapshot['label'])}" if sess.talk.historical else "")
        intro = "" if sess.transcript else (
            f'<p class="muted">Ask anything about {esc(name)}\'s life. Every answer shows what is '
            f'really {esc(name)}\'s — and says so when it can\'t know.</p>')
        body = f"""<h1>{esc(name)}{hist_label}</h1>{intro}{hist}
{f'<p class="err">{esc(error)}</p>' if error else ''}
{self.form(sess, "/talk", '<label for="m">Your question</label>'
           '<textarea id="m" name="message" style="min-height:4em" required></textarea><button>Ask</button>')}
<details class="card"><summary>Talk to an earlier {esc(name)}</summary>
{self.form(sess, "/talk/new", f'<select name="then"><option value="">Latest</option>{then_opts}</select>'
           '<button class="ghost">Start new conversation</button>')}</details>"""
        return self.page(me, sess, "Talk", body, "/talk")

    def recordings_page(self, me, sess):
        rows = [r for k in ("audio", "video", "photo") for r in media.accessible(self.vault, me, k)]
        items = "".join(f'<div class="card"><b>{esc(r["description"] or r["original_filename"])}</b>'
                        f'<p class="muted">{esc(r["recorded_at"] or "undated")}</p>'
                        f'{self.media_tag(r["id"], r["kind"])}</div>' for r in rows)
        body = (f"<h1>Recordings & photos</h1>"
                f"{items or '<p class=muted>Nothing here, or it is turned off in your settings.</p>'}")
        return self.page(me, sess, "Recordings", body, "/recordings")

    def messages_page(self, me, sess, opened: dict | None = None):
        v = self.vault
        parts = ["<h1>Messages</h1>"]
        if opened:
            parts.append(f'<div class="card"><b>{esc(opened["title"])}</b><p class="muted">Sealed '
                         f'{esc(opened["sealed_at"][:10])} — {esc(opened["provenance"])}</p>'
                         f'<p style="white-space:pre-wrap">{esc(opened["text"])}</p>'
                         f'{self.media_tag(opened["media"]["id"], opened["media"]["kind"]) if opened["media"] else ""}'
                         f'</div>')
        items = capsules.available_for(v, me)
        if not items and not opened:
            parts.append("<p class='muted'>No messages for you right now.</p>")
        for c in items:
            if c["age_locked"]:
                parts.append(f'<div class="card">A message for: {esc(c["occasion"].replace("_", " "))}'
                             '<p class="muted">Meant for later in life.</p></div>')
                continue
            parts.append(f'<div class="card">A message for: <b>{esc(c["occasion"].replace("_", " "))}</b>'
                         f' <span class="badge">{esc(c["status"])}</span>'
                         f'<p class="muted">Open it whenever you choose — or never. There\'s no rush.</p>'
                         + self.form(sess, f"/messages/{c['id']}/open", "<button>Open</button>", cls="inline")
                         + self.form(sess, f"/messages/{c['id']}/later",
                                     '<button class="ghost">Later</button>', cls="inline")
                         + self.form(sess, f"/messages/{c['id']}/decline",
                                     '<button class="ghost">Not now</button>', cls="inline") + "</div>")
        return self.page(me, sess, "Messages", "".join(parts), "/messages")

    def settings_page(self, me, sess):
        body = f"""<h1>Settings</h1><div class="card"><p>Signed in as <b>{esc(me.display_name)}</b>.</p>
<p class="muted">You can step away at any time. Nothing here will ever ask you to come back.</p>
{self.form(sess, "/settings/notify", f'<input type="hidden" name="on" value="{"0" if me.capsule_notifications else "1"}">'
           f'<button class="ghost">{"Turn off" if me.capsule_notifications else "Turn on"} message notices</button>')}
{self.form(sess, "/settings/forget", '<button class="ghost">Delete my conversation history</button>')}
{self.form(sess, "/settings/pause", '<button class="ghost">Pause my access</button>')}
{self.form(sess, "/logout", '<button class="ghost">Sign out</button>')}</div>
<p class="muted">To stop permanently (and optionally erase what you shared), use
<code>ido-family discontinue</code> or ask the custodian.</p>"""
        return self.page(me, sess, "Settings", body, "/settings")

    def login_page(self, error: str = "") -> str:
        csrf = ""  # login has no session yet; SameSite=Strict cookie is set only after success
        body = f"""<h1>{esc(self.name())}'s archive</h1>
{f'<p class="err">{esc(error)}</p>' if error else ''}
<form method="post" action="/login">{csrf}
<label for="n">Your name</label><input id="n" name="name" autocomplete="username" autocapitalize="words">
<label for="p">Passphrase</label><input id="p" name="passphrase" type="password" autocomplete="current-password">
<button>Sign in</button></form>
<p class="muted">An AI representation built only from what {esc(self.name())} recorded and documented.</p>"""
        return self.page(None, None, "Sign in", body)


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
            raise IdoError("that file is too large (limit 300 MB)")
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
            return self._send(app.page(me, sess, "Not found", "<h1>Not found</h1>"), 404)
        except IdoError as exc:
            return self._send(app.page(None, None, "Problem", f"<h1>Sorry</h1><p>{esc(exc)}</p>"), 400)

    def do_POST(self):
        app = self.app
        path = urllib.parse.urlparse(self.path).path
        try:
            fields, files = self._form()
        except IdoError as exc:
            return self._send(app.page(None, None, "Problem", f"<h1>Sorry</h1><p>{esc(exc)}</p>"), 413)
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
            return self._send(app.page(me, sess, "Problem", f"<h1>Sorry</h1><p>{esc(exc)}</p>"
                                       "<p><a href='/'>Back</a></p>"), 400)

    def _login(self, fields):
        app = self.app
        try:
            me = auth.authenticate(app.vault, fields.get("name", "").strip(), fields.get("passphrase", ""))
        except IdoError:
            return self._send(app.login_page("That name and passphrase don't match."), 401)
        token = secrets.token_urlsafe(32)
        app.sessions[token] = Session(me.id)
        return self._redirect("/", {"Set-Cookie": f"ido_session={token}; HttpOnly; SameSite=Strict; Path=/"})

    def _post(self, app: App, me, sess, path, fields, files):
        v = app.vault
        owner_view = app.is_owner_view(me)
        if owner_view and path == "/interview":
            text = fields.get("answer", "").strip()
            if not text:
                return self._send(app.interview_page(me, sess, "Write an answer first, or tap Skip."))
            vis = fields.get("visibility", "family")
            interviewer.answer(v, me, fields["qid"], text, date_text=fields.get("when", "").strip(),
                               visibility=vis if vis in ("family", "private", "never_disclose") else "family")
            sess.current_question = None
            sess.flash = "Saved in your own words."
            return self._redirect("/interview")
        if owner_view and path == "/interview/skip":
            interviewer.skip(v, me, fields["qid"], defer=fields.get("how") == "later")
            sess.current_question = None
            return self._redirect("/interview")
        if owner_view and path == "/journal":
            if not fields.get("text", "").strip():
                raise IdoError("the journal entry is empty")
            theme = fields.get("theme") if fields.get("theme") in chronicle.THEMES else "everyday_life"
            interviewer.journal(v, me, fields["text"].strip(), fields.get("title") or None, [theme])
            sess.flash = "Journal entry saved."
            return self._redirect("/add")
        if owner_view and path == "/upload":
            return self._upload(app, me, sess, fields, files)
        if owner_view and path == "/snapshot":
            identity.take_snapshot(v, me)
            sess.flash = "Snapshot saved. It can never be changed."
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
            sess.flash = "Draft saved. Seal it when it says what you want."
            return self._redirect("/capsules")
        if owner_view and path.startswith("/capsules/") and path.endswith("/seal"):
            capsules.seal(v, me, path.split("/")[2])
            sess.flash = "Sealed."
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
            sess.flash = "Your conversation history is deleted."
            return self._redirect("/settings")
        if not owner_view and path == "/settings/pause":
            auth.set_status(v, me, me.id, "paused")
            app.sessions.pop(self._token() or "", None)
            return self._send(app.page(None, None, "Paused", "<h1>Paused</h1><p>Your access is paused. "
                                       "You can resume any time with <code>ido-family resume</code>."
                                       " Take care.</p>"))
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
            raise IdoError("choose a file first")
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
        sess.flash = "Saved. The original file is kept exactly as recorded."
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
