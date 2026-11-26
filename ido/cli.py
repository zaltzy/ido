"""`ido` — the owner / steward command center.

The family-facing experience is a separate program: `ido-family`
(see ido/family_cli.py). Passphrases are read interactively, or from the
IDO_PASSPHRASE environment variable for scripting.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import (auth, capsules, chronicle, crypto, estate, evaluation, identity, interviewer,
               llm, media, portability)
from .core import IdoError, Principal, Vault, sha256_file


def default_vault() -> Path:
    return Path(os.environ.get("IDO_VAULT", Path.home() / ".ido" / "vault"))


def _pass(prompt: str = "Passphrase: ", confirm: bool = False) -> str:
    env = os.environ.get("IDO_PASSPHRASE")
    if env:
        return env
    p = getpass.getpass(prompt)
    if confirm and getpass.getpass("Repeat: ") != p:
        raise IdoError("passphrases do not match")
    return p


def _login(v: Vault, who: str | None) -> Principal:
    ref = who or v.owner().id
    return auth.authenticate(v, ref, _pass(f"Passphrase for {who or 'owner'}: "))


def _people_arg(v: Vault, items: list[str] | None) -> list[tuple[str, str]]:
    out = []
    for it in items or []:
        name, _, facet = it.partition(":")
        out.append((chronicle.person(v, name)["id"], facet or "involved"))
    return out


def _read_body(args) -> str:
    if getattr(args, "file", None):
        return Path(args.file).read_text(encoding="utf-8")
    if args.body == "-":
        return sys.stdin.read()
    return args.body


def _multiline(prompt: str) -> str:
    print(prompt)
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip() == "" and (not lines or lines[-1].strip() == ""):
            break
        lines.append(line)
    return "\n".join(lines).strip()


# ---------------------------------------------------------------------- commands
def cmd_init(a):
    p = Path(a.vault)
    pw = _pass("Choose your passphrase (at least 8 characters): ", confirm=True)
    v = Vault.create(p, a.name, a.birth, pw, a.preferred, a.language)
    print(f"Created vault for {a.name} at {p}. Mode: living.")
    print("Next: add people (`ido person add`), then start `ido interview`.")
    v.close()


def cmd_person(a, v):
    me = _login(v, a.as_)
    if a.action == "add":
        pid = chronicle.add_person(v, me, a.name, a.relation, a.birth, a.child, a.nickname or [])
        print(pid)
    else:
        for p in chronicle.people(v):
            print(f"{p['id']}  {p['name']:<20} {p['relation']:<12} {p['birth_date'] or ''}"
                  f"{'  (child)' if p['is_child'] else ''}")


def cmd_principal(a, v):
    me = _login(v, a.as_)
    if a.action == "add":
        pw = None
        if not a.no_passphrase:
            pw = os.environ.get("IDO_NEW_PASSPHRASE") or getpass.getpass(f"Passphrase for {a.name}: ")
        person = chronicle.person(v, a.person)["id"] if a.person else None
        guardian = v.principal(a.guardian).id if a.guardian else None
        p = auth.add_principal(v, me, a.name, a.role, pw, person, a.birth, guardian,
                               a.modality or None)
        print(p.id)
    else:
        for r in v.conn.execute("SELECT * FROM principals ORDER BY created_at"):
            print(f"{r['id']}  {r['display_name']:<20} {r['role']:<17} {r['status']}")


def cmd_memory(a, v):
    me = _login(v, a.as_)
    if a.action == "add":
        m = chronicle.MemoryInput(
            title=a.title, body=_read_body(a), source_type=a.source_type, source_ref=a.source_ref,
            authenticity=a.authenticity, date_text=a.date_text or "", date_start=a.date,
            date_end=a.date_end, date_precision=a.precision, themes=a.theme or [],
            people=_people_arg(v, a.person), confidence=a.confidence, visibility=a.visibility,
            min_age=a.min_age, attributed_to=a.attributed_to,
            media_id=a.media)
        fn = chronicle.add_third_party_account if a.authenticity == "third_party_account" \
            else chronicle.add_memory
        print(fn(v, me, m))
    elif a.action == "list":
        for r in chronicle.timeline(v, me):
            print(f"{r['id']}  {r['date_start'] or '????':<10} {r['authenticity']:<20} {r['title'][:60]}")
    elif a.action == "show":
        r = chronicle.get_memory(v, a.id)
        if not auth.can_view(v, me, "memory", r):
            raise IdoError("not visible to you")
        print(json.dumps(dict(r), indent=2, ensure_ascii=False))
    elif a.action == "correct":
        chronicle.correct_memory(v, me, a.id, body=a.body, date_text=a.date_text,
                                 date_start=a.date, visibility=a.visibility, reason=a.reason)
        print("corrected")
    elif a.action == "delete":
        chronicle.delete_memory(v, me, a.id, a.reason)
        print("deleted for privacy")


def cmd_trait(a, v):
    me = _login(v, a.as_)
    if a.action == "add":
        about = chronicle.person(v, a.about)["id"] if a.about else None
        print(chronicle.add_trait(v, me, a.category, a.statement, a.evidence or [],
                                  a.authenticity, about, a.visibility))
    elif a.action == "revise":
        print(chronicle.revise_trait(v, me, a.id, a.statement))
    elif a.action == "retract":
        chronicle.retract_trait(v, me, a.id, a.reason)
    else:
        for t in chronicle.traits(v, None if a.all else "current"):
            print(f"{t['id']}  {t['category']:<18} {t['status']:<9} {t['statement'][:70]}")


def cmd_interview(a, v):
    me = _login(v, a.as_)
    identity.ensure_birthday_snapshot(v, me)
    sid = interviewer.start_session(v, me, a.kind)
    n = 0
    limit = interviewer.SESSION_LENGTH[a.kind] or 1
    he = v.config().get("language") == "he"
    print("אפשר לענות בהרחבה. שתי שורות ריקות מסיימות תשובה." if he else
          "Answer in as much detail as you like. Blank line twice to finish an answer.")
    print(("פקודות: /skip לדילוג  /later לפעם אחרת  /quit ליציאה\n") if he else "Commands: /skip  /later  /quit\n")
    try:
        while n < limit + 3:
            q = interviewer.next_question(v, me, sid)
            if q is None:
                print("אין שאלות כרגע." if he else "No more questions right now.")
                break
            ans = _multiline(f"\n{q.text}\n")
            if ans in ("/quit", ""):
                break
            if ans in ("/skip", "/later"):
                interviewer.skip(v, me, q.id, defer=ans == "/later")
                continue
            date_text = input("מתי זה היה, בערך? (לא חובה) " if he else
                              "When was this, roughly? (optional) ").strip()
            mid, follow = interviewer.answer(v, me, q.id, ans, date_text=date_text)
            n += 1
            print(f"נשמר במילים שלך ({mid})." if he else f"Saved in your own words ({mid}).")
            if n >= limit and not follow:
                break
    finally:
        interviewer.end_session(v, sid)


def cmd_journal(a, v):
    me = _login(v, a.as_)
    text = sys.stdin.read() if a.text == "-" else a.text
    print(interviewer.journal(v, me, text, a.title, a.theme, a.visibility))


def cmd_voice(a, v):
    me = _login(v, a.as_)
    print(interviewer.voice_entry(v, me, a.file, a.title, a.transcript, themes=a.theme))


def cmd_coverage(a, v):
    me = _login(v, a.as_)
    auth.require_steward(v, me, "view coverage")
    cov = interviewer.coverage(v)
    print(json.dumps(cov, indent=2, ensure_ascii=False) if a.json else
          interviewer.render_dashboard(cov, v.config().get("language", "en")))


def cmd_media(a, v):
    me = _login(v, a.as_)
    if a.action == "add":
        print(media.ingest(v, me, a.file, description=a.description or "", recorded_at=a.recorded,
                           authenticity=a.authenticity, visibility=a.visibility, min_age=a.min_age,
                           likeness=a.likeness, transcript=a.transcript,
                           transcript_source="owner" if a.transcript else None))
    elif a.action == "verify":
        probs = media.verify_fixity(v)
        print("all media intact" if not probs else "\n".join(probs))
        return 1 if probs else 0
    elif a.action == "preserve":
        print(media.make_preservation_copy(v, me, a.id) or "no derivative needed / ffmpeg missing")
    else:
        for r in media.accessible(v, me):
            print(f"{r['id'][:16]}  {r['kind']:<8} {r['recorded_at'] or '':<10} {r['original_filename']}")


def cmd_snapshot(a, v):
    me = _login(v, a.as_)
    if a.action == "take":
        print(identity.take_snapshot(v, me, a.label))
    elif a.action == "show":
        r = identity.get_snapshot(v, a.ref)
        print(json.dumps(identity.content(r), indent=2, ensure_ascii=False))
    elif a.action == "verify":
        probs = identity.verify_chain(v)
        print("snapshot chain intact" if not probs else "\n".join(probs))
        return 1 if probs else 0
    else:
        for r in identity.snapshots(v):
            print(f"v{r['version']:<3} {r['label']:<10} {r['taken_at']}  {r['content_hash'][:16]}"
                  f"{'  FINAL' if r['is_final'] else ''}")


def cmd_persona(a, v):
    me = _login(v, a.as_)
    auth.require_steward(v, me, "export the persona")
    snap = identity.get_snapshot(v, a.snapshot) if a.snapshot else (identity.final(v) or identity.latest(v))
    if snap is None:
        raise IdoError("take a snapshot first: ido snapshot take")
    spec = identity.persona_spec(v, snap)
    print(identity.render_prompt(spec) if a.prompt else json.dumps(spec, indent=2, ensure_ascii=False))


def cmd_chronicle(a, v):
    me = _login(v, a.as_)
    md = chronicle.render_markdown(v, me)
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
    else:
        print(md)


def cmd_capsule(a, v):
    me = _login(v, a.as_)
    if a.action == "create":
        mid = media.ingest(v, me, a.recording, description=a.title) if a.recording else None
        body = _read_body(a) if (a.body or a.file) else ""
        cid = capsules.create(v, me, title=a.title, occasion=a.occasion,
                              recipient_id=v.principal(a.to).id, body_text=body, media_id=mid,
                              release_type=a.release, release_date=a.date, release_event=a.event,
                              min_age=a.min_age)
        print(cid)
        print("Draft saved. Seal it with `ido capsule seal` when it says what you want.")
    elif a.action == "seal":
        print(capsules.seal(v, me, a.id))
    elif a.action == "release":
        capsules.release(v, me, a.id, a.note)
        print("released — the recipient can open it whenever they choose")
    elif a.action == "release-due":
        print("\n".join(capsules.release_due(v)) or "nothing due")
    else:
        for r in capsules.list_all(v, me):
            print(f"{r['id']}  {r['occasion']:<16} {r['release_type']:<7} {r['status']}")


def cmd_estate(a, v):
    act = a.action
    if act == "designate":
        me = _login(v, a.as_)
        estate.designate_custodian(v, me, v.principal(a.name).id, a.backup)
        print(f"{a.name} is now a {'backup ' if a.backup else ''}custodian")
    elif act == "directive":
        me = _login(v, a.as_)
        print(estate.add_directive(v, me, a.kind, a.text))
    elif act == "waiting-period":
        me = _login(v, a.as_)
        estate.set_waiting_period(v, me, a.days)
    elif act == "request":
        me = _login(v, a.as_)
        h = sha256_file(Path(a.evidence_file))
        rid = estate.request_activation(v, me, a.death_date, a.evidence_desc, h)
        st = estate.activation_status(v, rid)
        print(f"Request {rid} filed. Earliest activation: {st['earliest_activation']}.")
        if st["confirmation_required"]:
            print("Another designated custodian must confirm with the same record.")
    elif act == "confirm":
        me = _login(v, a.as_)
        estate.confirm_activation(v, me, a.id, sha256_file(Path(a.evidence_file)))
        print("confirmed")
    elif act == "cancel":
        me = _login(v, a.as_)
        estate.cancel_activation(v, me, a.id, a.reason)
        print("cancelled")
    elif act == "status":
        rows = v.conn.execute("SELECT id FROM legacy_activation_requests ORDER BY requested_at").fetchall()
        print(f"mode: {v.mode}")
        for r in rows:
            print(r["id"], json.dumps(estate.activation_status(v, r["id"])))
    elif act == "activate":
        me = _login(v, a.as_)
        snap = estate.activate(v, me, a.id)
        print(f"Legacy mode is active. Final identity snapshot: {snap}.")
    elif act == "transfer":
        me = _login(v, a.as_)
        co = auth.authenticate(v, a.co_signer, _pass(f"Passphrase for {a.co_signer}: ")) \
            if a.co_signer else None
        estate.transfer_stewardship(v, me, v.principal(a.to).id, co)
        print("stewardship transferred")
    elif act == "retire":
        me = _login(v, a.as_)
        co = auth.authenticate(v, a.co_signer, _pass(f"Passphrase for {a.co_signer}: ")) \
            if a.co_signer else None
        estate.retire(v, me, a.reason, a.directive, co)
        print("the interactive representation is retired; the archive remains")


def cmd_export(a, v):
    me = _login(v, a.as_)
    out = portability.export(v, me, a.dest)
    print(f"archive written to {out}")


def cmd_backup(a, v):
    me = _login(v, a.as_)
    pw = None if a.shares_only else _pass("Backup passphrase: ")
    shares = portability.backup(v, me, a.file, pw, a.threshold, a.shares)
    print(f"encrypted backup written to {a.file}")
    if shares:
        print(f"\nRecovery shares — any {a.threshold} of {a.shares} restore the backup."
              " Give ONE to each custodian, on paper. They are shown only now:\n")
        for s in shares:
            print(s)


def cmd_restore(a):
    shares = a.share or None
    pw = None if shares else _pass("Backup passphrase: ")
    v = portability.restore(a.file, a.dest, pw, shares)
    print(f"restored and verified at {a.dest} (mode: {v.mode})")


def cmd_verify_archive(a):
    probs = portability.verify_archive(a.dir)
    print("archive intact" if not probs else "\n".join(probs))
    return 1 if probs else 0


def cmd_eval(a, v):
    me = _login(v, a.as_)
    if a.action == "generate":
        print(f"{evaluation.generate_cases(v, me)} new cases")
    elif a.action == "add":
        print(evaluation.add_case(v, me, a.category, a.prompt, expect_any=a.expect or [],
                                  must_not=a.must_not or [], expect_labels=a.label or [],
                                  snapshot_label=a.snapshot))
    elif a.action == "run":
        res = evaluation.run(v, viewer=me)
        for cat, s in sorted(res["summary"].items()):
            print(f"{cat:<28} {s['passed']}/{s['total']}")
        for r in res["results"]:
            if not r["passed"]:
                print(f"  FAIL [{r['category']}] {r['prompt'][:60]}: {'; '.join(r['failures'])}")
        print(f"run {res['run_id']}")
    elif a.action == "compare":
        print(json.dumps(evaluation.compare_runs(v, a.run_a, a.run_b), indent=2))
    elif a.action == "feedback":
        print(evaluation.submit_feedback(v, me, a.text, rating=a.rating, consent=True))


def cmd_config(a, v):
    me = _login(v, a.as_)
    auth.require_steward(v, me, "change configuration")
    cfg = v.config()
    inf = cfg.setdefault("inference", {})
    if a.backend:
        inf["backend"] = a.backend
    if a.model is not None:
        inf["model"] = a.model
    if a.language:
        cfg["language"] = a.language
    if a.host:
        inf["host"] = a.host
    v.save_config(cfg)
    b = llm.backend_from_config(v)
    print(json.dumps(cfg, indent=2))
    print(f"backend reachable: {b.available()}")


def cmd_audit(a, v):
    print("audit chain intact" if v.verify_audit_chain() else "AUDIT CHAIN BROKEN")


def cmd_import(a, v):
    from . import importers as im
    me = _login(v, a.as_)
    src = a.source
    if src == "status":
        rows = im.status(v)
        if not rows:
            print("nothing imported yet")
        for r in rows:
            print(f"{r['source_type'][7:]:<10} {r['visibility']:<15} {r['n']:>6}  "
                  f"{r['first'] or '?'} .. {r['last'] or '?'}")
        return
    if src == "conversations":
        for name, n in im.conversations(v, a.path):
            print(f"{n:>5}  {name}")
        return
    if src == "publish":
        n = im.publish(v, me, a.path, a.visibility, a.chat)
        print(f"{n} memories are now visible to: {a.visibility}")
        return
    if src == "suggest":
        s = im.suggest_traits(v, me)
        print("Things you say often (only you decide if any of them is really 'you'):\n")
        for p, n in s["signature_messages"]:
            print(f"  [{n} days] {p}")
        for p, n in s["repeated_phrases"]:
            print(f"  [{n} days] ...{p}...")
        if s["emoji"]:
            print("\n  emoji: " + " ".join(f"{e}x{n}" for e, n in s["emoji"]))
        print('\nTo keep one: ido trait add phrase "<the phrase>"')
        return
    if src in ("whatsapp", "messenger") and not a.me:
        raise IdoError("--me is required: your name exactly as it appears as the sender")
    fn = {"whatsapp": lambda: im.import_whatsapp(v, me, a.path, a.me, a.chat, a.date_order),
          "messenger": lambda: im.import_messenger(v, me, a.path, a.me),
          "facebook": lambda: im.import_facebook(v, me, a.path),
          "instagram": lambda: im.import_instagram(v, me, a.path),
          "twitter": lambda: im.import_twitter(v, me, a.path),
          "chatgpt": lambda: im.import_chatgpt(v, me, a.path),
          "claude": lambda: im.import_claude(v, me, a.path),
          "notes": lambda: im.import_notes(v, me, a.path)}[src]
    rep = fn()
    print(rep.summary())
    print("Everything imported is private (only you). Publish with: "
          f"ido import publish {src} [--chat NAME]")


def cmd_serve(a, v):
    from . import web
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    srv = web.make_server(v, host, a.port)
    print(f"IDO.OS is running. Open http://127.0.0.1:{a.port} on this device.")
    if a.lan:
        for ip in web.lan_addresses():
            print(f"On your phone (same Wi-Fi): http://{ip}:{a.port}")
        print("Only use --lan on a home network you trust. Press Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


def cmd_status(a, v):
    s = v.subject()
    print(f"{s['full_name']}  mode={v.mode}  born={s['birth_date']}  died={s['death_date'] or '-'}")
    for t in ("memories", "traits", "media", "identity_snapshots", "capsules", "people", "principals"):
        n = v.conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
        print(f"  {t:<20} {n}")


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ido", description="IDO.OS — human legacy and digital continuity")
    p.add_argument("--vault", default=str(default_vault()))
    p.add_argument("--as", dest="as_", help="act as this principal (default: the subject)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create a new identity vault")
    s.add_argument("--name", required=True)
    s.add_argument("--birth", help="YYYY-MM-DD")
    s.add_argument("--preferred")
    s.add_argument("--language", default="en", choices=["en", "he"],
                   help="language of interviews and the family experience (he = Hebrew)")

    sub.add_parser("status")

    s = sub.add_parser("person")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("add")
    x.add_argument("name"); x.add_argument("--relation", required=True)
    x.add_argument("--birth"); x.add_argument("--child", action="store_true")
    x.add_argument("--nickname", action="append")
    ss.add_parser("list")

    s = sub.add_parser("principal", help="family member / custodian accounts")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("add")
    x.add_argument("name"); x.add_argument("--role", default="family", choices=auth.ROLES[1:])
    x.add_argument("--person"); x.add_argument("--birth"); x.add_argument("--guardian")
    x.add_argument("--modality", action="append", choices=auth.MODALITIES)
    x.add_argument("--no-passphrase", action="store_true")
    ss.add_parser("list")

    s = sub.add_parser("memory")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("add")
    x.add_argument("--title", required=True); x.add_argument("--body", default="")
    x.add_argument("--file"); x.add_argument("--date-text"); x.add_argument("--date")
    x.add_argument("--date-end"); x.add_argument("--precision", default="unknown",
                                                  choices=chronicle.PRECISIONS)
    x.add_argument("--theme", action="append", choices=chronicle.THEMES)
    x.add_argument("--person", action="append", help="NAME or NAME:facet")
    x.add_argument("--authenticity", default="original_statement",
                   choices=["original_statement", "original_recording", "documented_memory",
                            "third_party_account"])
    x.add_argument("--source-type", default="owner")
    x.add_argument("--source-ref", default="typed by the subject")
    x.add_argument("--attributed-to"); x.add_argument("--media")
    x.add_argument("--confidence", type=float, default=1.0)
    x.add_argument("--visibility", default="family", choices=["private", "family", "specific",
                                                              "never_disclose"])
    x.add_argument("--min-age", type=int, default=0)
    ss.add_parser("list")
    x = ss.add_parser("show"); x.add_argument("id")
    x = ss.add_parser("correct"); x.add_argument("id"); x.add_argument("--body")
    x.add_argument("--date-text"); x.add_argument("--date"); x.add_argument("--visibility")
    x.add_argument("--reason", required=True)
    x = ss.add_parser("delete"); x.add_argument("id"); x.add_argument("--reason", required=True)

    s = sub.add_parser("trait", help="values, beliefs, humor, phrases, decision patterns...")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("add")
    x.add_argument("category", choices=chronicle.TRAIT_CATEGORIES); x.add_argument("statement")
    x.add_argument("--about"); x.add_argument("--evidence", action="append")
    x.add_argument("--authenticity", default="original_statement")
    x.add_argument("--visibility", default="family")
    x = ss.add_parser("revise"); x.add_argument("id"); x.add_argument("statement")
    x = ss.add_parser("retract"); x.add_argument("id"); x.add_argument("--reason", required=True)
    x = ss.add_parser("list"); x.add_argument("--all", action="store_true")

    s = sub.add_parser("interview", help="the lifelong biographical interviewer")
    s.add_argument("--kind", default="daily", choices=["daily", "extended"])

    s = sub.add_parser("journal"); s.add_argument("text"); s.add_argument("--title")
    s.add_argument("--theme", action="append", choices=chronicle.THEMES)
    s.add_argument("--visibility", default="family")

    s = sub.add_parser("voice", help="add a voice recording entry")
    s.add_argument("file"); s.add_argument("--title", required=True); s.add_argument("--transcript")
    s.add_argument("--theme", action="append", choices=chronicle.THEMES)

    s = sub.add_parser("coverage", help="what is documented, and what is not yet")
    s.add_argument("--json", action="store_true")

    s = sub.add_parser("media")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("add"); x.add_argument("file"); x.add_argument("--description")
    x.add_argument("--recorded"); x.add_argument("--authenticity", default="original_recording")
    x.add_argument("--visibility", default="family"); x.add_argument("--min-age", type=int, default=0)
    x.add_argument("--likeness", action="store_true"); x.add_argument("--transcript")
    ss.add_parser("list"); ss.add_parser("verify")
    x = ss.add_parser("preserve"); x.add_argument("id")

    s = sub.add_parser("snapshot")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("take"); x.add_argument("--label")
    ss.add_parser("list"); ss.add_parser("verify")
    x = ss.add_parser("show"); x.add_argument("ref")

    s = sub.add_parser("persona", help="portable persona definition")
    s.add_argument("--snapshot"); s.add_argument("--prompt", action="store_true")

    s = sub.add_parser("chronicle"); s.add_argument("--out")

    s = sub.add_parser("capsule", help="time capsules")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("create")
    x.add_argument("--title", required=True); x.add_argument("--to", required=True)
    x.add_argument("--occasion", required=True, choices=capsules.OCCASIONS)
    x.add_argument("--body", default=""); x.add_argument("--file"); x.add_argument("--recording")
    x.add_argument("--release", default="manual", choices=["date", "event", "manual"])
    x.add_argument("--date"); x.add_argument("--event"); x.add_argument("--min-age", type=int, default=0)
    x = ss.add_parser("seal"); x.add_argument("id")
    x = ss.add_parser("release"); x.add_argument("id"); x.add_argument("--note", required=True)
    ss.add_parser("release-due"); ss.add_parser("list")

    s = sub.add_parser("estate", help="custodians, directives, legacy activation")
    ss = s.add_subparsers(dest="action", required=True)
    x = ss.add_parser("designate"); x.add_argument("name"); x.add_argument("--backup", action="store_true")
    x = ss.add_parser("directive"); x.add_argument("kind"); x.add_argument("text")
    x = ss.add_parser("waiting-period"); x.add_argument("days", type=int)
    x = ss.add_parser("request"); x.add_argument("--death-date", required=True)
    x.add_argument("--evidence-file", required=True); x.add_argument("--evidence-desc", required=True)
    x = ss.add_parser("confirm"); x.add_argument("id"); x.add_argument("--evidence-file", required=True)
    x = ss.add_parser("cancel"); x.add_argument("id"); x.add_argument("--reason", required=True)
    ss.add_parser("status")
    x = ss.add_parser("activate"); x.add_argument("id")
    x = ss.add_parser("transfer"); x.add_argument("--to", required=True); x.add_argument("--co-signer")
    x = ss.add_parser("retire"); x.add_argument("--reason", required=True)
    x.add_argument("--directive"); x.add_argument("--co-signer")

    s = sub.add_parser("export", help="open-format archive"); s.add_argument("dest")
    s = sub.add_parser("backup", help="encrypted full backup"); s.add_argument("file")
    s.add_argument("--shares", type=int, default=0); s.add_argument("--threshold", type=int, default=0)
    s.add_argument("--shares-only", action="store_true")
    s = sub.add_parser("restore"); s.add_argument("file"); s.add_argument("dest")
    s.add_argument("--share", action="append")
    s = sub.add_parser("verify-archive"); s.add_argument("dir")

    s = sub.add_parser("eval", help="behavioural fidelity evaluation")
    ss = s.add_subparsers(dest="action", required=True)
    ss.add_parser("generate"); ss.add_parser("run")
    x = ss.add_parser("add"); x.add_argument("category", choices=evaluation.CATEGORIES)
    x.add_argument("prompt"); x.add_argument("--expect", action="append")
    x.add_argument("--must-not", action="append"); x.add_argument("--label", action="append")
    x.add_argument("--snapshot")
    x = ss.add_parser("compare"); x.add_argument("run_a"); x.add_argument("run_b")
    x = ss.add_parser("feedback"); x.add_argument("text"); x.add_argument("--rating", type=int)

    s = sub.add_parser("config", help="local inference backend")
    s.add_argument("--backend", choices=["none", "ollama", "openai-compatible"])
    s.add_argument("--model"); s.add_argument("--host")
    s.add_argument("--language", choices=["en", "he"])

    sub.add_parser("audit", help="verify the tamper-evident audit log")

    s = sub.add_parser("import", help="import your existing digital life (WhatsApp, social, AI chats...)")
    s.add_argument("source", choices=["whatsapp", "messenger", "facebook", "instagram", "twitter",
                                      "chatgpt", "claude", "notes", "status", "conversations",
                                      "publish", "suggest"])
    s.add_argument("path", nargs="?", help="export file/folder; for publish/conversations: the source name")
    s.add_argument("--me", help="your name as it appears as the sender")
    s.add_argument("--chat", help="chat/conversation name")
    s.add_argument("--date-order", choices=["dmy", "mdy"])
    s.add_argument("--visibility", default="family", choices=["family", "private", "never_disclose"])

    s = sub.add_parser("serve", help="phone-friendly web interface")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--lan", action="store_true", help="allow phones on the same Wi-Fi to connect")
    return p


HANDLERS = {"person": cmd_person, "principal": cmd_principal, "memory": cmd_memory,
            "trait": cmd_trait, "interview": cmd_interview, "journal": cmd_journal,
            "voice": cmd_voice, "coverage": cmd_coverage, "media": cmd_media,
            "snapshot": cmd_snapshot, "persona": cmd_persona, "chronicle": cmd_chronicle,
            "capsule": cmd_capsule, "estate": cmd_estate, "export": cmd_export,
            "backup": cmd_backup, "eval": cmd_eval, "config": cmd_config, "audit": cmd_audit, "serve": cmd_serve, "import": cmd_import,
            "status": cmd_status}


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "init":
            cmd_init(a)
            return 0
        if a.cmd == "restore":
            cmd_restore(a)
            return 0
        if a.cmd == "verify-archive":
            return cmd_verify_archive(a) or 0
        v = Vault(a.vault)
        try:
            return HANDLERS[a.cmd](a, v) or 0
        finally:
            v.close()
    except (IdoError, ValueError, crypto.CryptoUnavailable) as exc:
        print(f"ido: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
