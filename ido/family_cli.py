"""`ido-family` — Talk to Dad.

A deliberately simple, quiet interface for family members, separate from
the subject's command center. It never nudges, never counts streaks, never
asks anyone to come back. Every account can pause, disable or permanently
discontinue itself at any time.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from . import auth, capsules, chronicle, identity, media, talk
from .cli import default_vault
from .core import IdoError, Principal, Vault

HELP_HE = """
  פשוט לכתוב שאלה.
  /memories <מילים>   חיפוש בזיכרונות המתועדים
  /recordings         הקלטות מקוריות
  /photos             תמונות מקוריות
  /messages           הודעות שהושארו (נפתחות רק כשבוחרים)
  /open <id>          פתיחת הודעה
  /later <id>         לשמור הודעה לאחר כך
  /decline <id>       לא עכשיו (אפשר לחזור לזה תמיד)
  /then <תווית>       לדבר עם גרסה מוקדמת יותר, למשל /then age 40
  /forget             מחיקת היסטוריית השיחות שלי
  /pause              השהיית הגישה (אפשר לחזור אחר כך)
  /stop               יציאה
"""

HELP = """
  Just type to ask a question.
  /memories <words>   look through documented memories
  /recordings         original audio and video you can play
  /photos             original photographs
  /messages           messages left for you (opened only when you choose)
  /open <id>          open a message
  /later <id>         keep a message for later
  /decline <id>       not now (you can reconsider any time)
  /then <label>       talk to an earlier documented version, e.g. /then age 40
  /forget             delete my conversation history
  /pause              pause my access (you can resume later)
  /stop               leave now
"""


def _login(v: Vault, who: str) -> Principal:
    pw = os.environ.get("IDO_PASSPHRASE") or getpass.getpass(f"Passphrase for {who}: ")
    return auth.authenticate(v, who, pw)


def _name(v: Vault) -> str:
    s = v.subject()
    return s["preferred_name"] or s["full_name"].split()[0]


def talk_loop(v: Vault, me: Principal, snapshot: str | None) -> None:
    sess = talk.TalkSession(v, me, snapshot)
    name = _name(v)
    he = v.config().get("language") == "he"
    if he:
        print(f"\nהארכיון של {name}." + (f"  (כפי שתועד עד: {sess.snapshot['label']})" if sess.historical else ""))
        print("‏/help לאפשרויות. כל תשובה מראה מה באמת שייך ל" + name + ".\n")
    else:
        print(f"\n{name}'s archive." + (f"  (as of: {sess.snapshot['label']})" if sess.historical else ""))
        print("Type /help for options. Every answer shows what is really theirs.\n")
    for n in capsules.notifications(v, me):
        print(f"  {n}\n")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line in ("/stop", "/quit", "/exit"):
            return
        if line == "/help":
            print(HELP_HE if he else HELP)
        elif line.startswith("/memories"):
            q = line[len("/memories"):].strip()
            rows = chronicle.search_memories(v, me, q) if q else chronicle.timeline(v, me)[:15]
            for r in rows:
                print(f"  {r['date_text'] or r['date_start'] or '':<14} {r['title']}  [{r['authenticity']}]")
        elif line in ("/recordings", "/photos"):
            kinds = ("audio", "video") if line == "/recordings" else ("photo",)
            rows = [r for k in kinds for r in media.accessible(v, me, k)]
            if not rows:
                print("  Nothing here (or this is turned off in your settings).")
            for r in rows:
                print(f"  {r['recorded_at'] or 'undated':<12} {r['description'] or r['original_filename']}\n"
                      f"      {media.path_of(v, r)}")
        elif line == "/messages":
            items = capsules.available_for(v, me)
            if not items:
                print("  No messages for you right now.")
            for c in items:
                lock = "  (for later in life)" if c["age_locked"] else ""
                print(f"  {c['id']}  for: {c['occasion'].replace('_', ' ')}  [{c['status']}]{lock}")
        elif line.startswith("/open "):
            try:
                c = capsules.open_capsule(v, me, line.split(maxsplit=1)[1])
            except IdoError as exc:
                print(f"  {exc}")
                continue
            print(f"\n  {c['title']}\n  (sealed {c['sealed_at'][:10]} — {c['provenance']})\n")
            if c["text"]:
                print("  " + c["text"].replace("\n", "\n  "))
            if c["media"]:
                print(f"\n  Original {c['media']['kind']}: {c['media']['path']}")
            print()
        elif line.startswith(("/later ", "/decline ")):
            cmd, cid = line.split(maxsplit=1)
            capsules.respond(v, me, cid, "defer" if cmd == "/later" else "decline")
            print("  Okay.")
        elif line.startswith("/then "):
            try:
                sess = talk.TalkSession(v, me, line.split(maxsplit=1)[1])
                print(f"  Now talking to the documented {name} as of '{sess.snapshot['label']}'.")
            except IdoError as exc:
                print(f"  {exc}")
        elif line == "/forget":
            n = talk.delete_my_conversations(v, me)
            print(f"  Deleted {n} conversation(s).")
            sess = talk.TalkSession(v, me, snapshot)
        elif line == "/pause":
            auth.set_status(v, me, me.id, "paused")
            print("  Paused. Resume any time with `ido-family resume`.")
            return
        else:
            reply = sess.ask(line)
            print("\n" + reply.render(name) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ido-family", description="Talk to Dad")
    p.add_argument("--vault", default=str(default_vault()))
    p.add_argument("--as", dest="as_", required=True, help="your name")
    sub = p.add_subparsers(dest="cmd")
    t = sub.add_parser("talk"); t.add_argument("--then", help="e.g. 'age 40'")
    sub.add_parser("messages")
    sub.add_parser("pause"); sub.add_parser("resume")
    d = sub.add_parser("discontinue", help="permanently stop using this")
    d.add_argument("--erase", action="store_true", help="also delete my conversations and contributions")
    s = sub.add_parser("settings")
    s.add_argument("--modality", action="append", choices=auth.MODALITIES)
    s.add_argument("--notify", choices=["on", "off"], help="neutral notice when a message is available")
    sh = sub.add_parser("share", help="share something new from your life (legacy mode)")
    sh.add_argument("title"); sh.add_argument("text")
    sh.add_argument("--with-family", action="store_true", help="let other family members see it")
    a = p.parse_args(argv)
    try:
        v = Vault(a.vault)
        if a.cmd == "resume":
            pw = os.environ.get("IDO_PASSPHRASE") or getpass.getpass("Passphrase: ")
            row = v.conn.execute("SELECT * FROM principals WHERE lower(display_name) = lower(?)",
                                 (a.as_,)).fetchone()
            if row is None or not auth.verify_passphrase(row["passphrase_hash"], pw):
                raise IdoError("authentication failed")
            me = Principal.from_row(row)
            auth.set_status(v, me, me.id, "active")
            print("Welcome back.")
            return 0
        me = _login(v, a.as_)
        if a.cmd in (None, "talk"):
            talk_loop(v, me, getattr(a, "then", None))
        elif a.cmd == "messages":
            for c in capsules.available_for(v, me):
                print(f"{c['id']}  for: {c['occasion']}  [{c['status']}]")
        elif a.cmd == "pause":
            auth.set_status(v, me, me.id, "paused")
            print("Paused.")
        elif a.cmd == "discontinue":
            confirm = input("This is permanent. Type 'yes' to discontinue: ")
            if confirm.strip().lower() == "yes":
                auth.set_status(v, me, me.id, "discontinued", erase_my_data=a.erase)
                print("Done. Take care of yourself.")
        elif a.cmd == "settings":
            if a.modality:
                auth.set_modalities(v, me, me.id, a.modality)
            if a.notify:
                auth.set_capsule_notifications(v, me, a.notify == "on")
            me = v.principal(me.id)
            print(f"modalities: {', '.join(me.modalities)}; message notices: "
                  f"{'on' if me.capsule_notifications else 'off'}")
        elif a.cmd == "share":
            m = chronicle.MemoryInput(title=a.title, body=a.text, source_type="family",
                                      source_ref=me.display_name, authenticity="original_statement",
                                      )
            print(chronicle.contribute_posthumous(v, me, m, share_with_family=a.with_family))
        return 0
    except IdoError as exc:
        print(f"ido-family: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
