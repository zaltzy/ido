"""Acceptance: phone-friendly web interface (`ido serve`)."""
import http.cookiejar
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from conftest import PW, activate_legacy
from ido import capsules, chronicle, web


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            r = self.op.open(req)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        body = r.read()
        text = body.decode("utf-8", "replace")
        m = re.search(r'name="csrf" value="([^"]+)"', text)
        if m:
            self.csrf = m.group(1)
        return r.status, (text if "text/html" in r.headers.get("Content-Type", "") else body)

    def post(self, path, fields, files=None, csrf=True):
        data = dict(fields)
        if csrf:
            data["csrf"] = self.csrf
        if files:
            boundary = "----idotest"
            parts = []
            for k, v in data.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (fn, blob) in files.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"'
                             f'\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + blob + b"\r\n")
            body = b"".join(parts) + f"--{boundary}--\r\n".encode()
            ctype = f"multipart/form-data; boundary={boundary}"
        else:
            body = urllib.parse.urlencode(data).encode()
            ctype = "application/x-www-form-urlencoded"
        req = urllib.request.Request(self.base + path, data=body, headers={"Content-Type": ctype})
        try:
            r = self.op.open(req)
            text = r.read().decode("utf-8", "replace")
            m = re.search(r'name="csrf" value="([^"]+)"', text)
            if m:
                self.csrf = m.group(1)
            return r.status, text
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def login(self, name, pw=PW):
        code, text = self.post("/login", {"name": name, "passphrase": pw}, csrf=False)
        return code, text


@pytest.fixture
def server(life):
    srv = web.make_server(life.vault, "127.0.0.1", 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_requires_login_and_rejects_bad_passphrase(server):
    c = Client(server)
    code, text = c.get("/talk")
    assert "Sign in" in text  # redirected to login
    code, text = c.login("Noa", "wrong passphrase")
    assert code == 401


def test_owner_interview_flow_saves_verbatim(life, server):
    c = Client(server)
    _, text = c.login("Ido Example")
    assert "Hello, Ido" in text and "not a measure of you" in text
    _, text = c.get("/interview")
    qid = re.search(r'name="qid" value="([^"]+)"', text).group(1)
    answer = "My grandmother Rivka baked bread every Friday and the whole street smelled of it."
    _, text = c.post("/interview", {"qid": qid, "answer": answer, "when": "around 1986",
                                    "visibility": "family"})
    assert "Saved in your own words" in text
    assert "Rivka" in text  # follow-up question about the new person
    row = life.vault.conn.execute("SELECT * FROM memories WHERE body = ?", (answer,)).fetchone()
    assert row["authenticity"] == "original_statement" and row["date_text"] == "around 1986"


def test_csrf_is_enforced(life, server):
    c = Client(server)
    c.login("Ido Example")
    c.csrf = "forged"
    code, _ = c.post("/journal", {"text": "x"})
    assert code == 403


def test_journal_and_photo_upload(life, server):
    c = Client(server)
    c.login("Ido Example")
    c.get("/add")
    _, text = c.post("/journal", {"title": "", "text": "Eli asked why the sea is salty.",
                                  "theme": "fatherhood"})
    assert "Journal entry saved" in text
    _, text = c.post("/upload", {"title": "Noa on the swing", "transcript": "Noa, age 4, on the swing",
                                 "theme": "fatherhood"},
                     files={"file": ("swing.jpg", b"\xff\xd8\xff fake jpeg")})
    assert "original file is kept" in text
    m = life.vault.conn.execute("SELECT * FROM media WHERE original_filename = 'swing.jpg'").fetchone()
    assert m["kind"] == "photo"


def test_capsule_draft_and_seal_from_phone(life, server):
    c = Client(server)
    c.login("Ido Example")
    c.get("/capsules")
    _, text = c.post("/capsules", {"title": "For your graduation", "to": life.ids["noa"],
                                   "occasion": "graduation", "body": "Proud? Ask me in person. — Dad",
                                   "release": "event", "date": "", "event": "Noa graduates"},
                     files={})
    assert "Draft saved" in text
    cid = life.vault.conn.execute("SELECT id FROM capsules WHERE title = 'For your graduation'").fetchone()[0]
    _, text = c.post(f"/capsules/{cid}/seal", {})
    assert capsules.verify(life.vault, cid)


def test_family_talk_shows_provenance_labels(life, server):
    c = Client(server)
    _, text = c.login("Noa")
    assert "Ask anything" in text
    _, text = c.post("/talk", {"message": "What did your childhood home feel like?"})
    assert "AI representation" in text
    assert "Ido said" in text and "cardamom coffee" in text
    _, text = c.post("/talk", {"message": "What did you think of the Zorblaxian federation?"})
    assert "Can&#x27;t know" in text or "Can't know" in text


def test_family_cannot_reach_owner_pages_or_restricted_content(life, server):
    c = Client(server)
    c.login("Noa")
    code, _ = c.get("/interview")
    assert code == 404
    _, text = c.get("/memories?q=bankruptcy")
    assert "secret regret" not in text and "Nothing found" in text
    _, text = c.get("/memories")
    assert "pancake rule" in text  # Noa's own private letter is visible to her
    c2 = Client(server)
    c2.login("Maya")
    _, text = c2.get("/memories")
    assert "pancake rule" not in text


def test_media_streams_with_byte_ranges_and_access_control(life, server):
    c = Client(server)
    c.login("Noa")
    mid = life.ids["media_laugh"]
    code, body = c.get(f"/media/{mid}", headers={"Range": "bytes=0-3"})
    assert code == 206 and body == b"RIFF"
    eli = Client(server)
    eli.login("Eli")
    from ido import auth
    auth.set_modalities(life.vault, life.p("maya"), life.ids["eli"], ["text"])
    code, _ = eli.get(f"/media/{mid}")
    assert code == 404


def test_messages_open_only_by_recipient_choice(life, server):
    v = life.vault
    cid = capsules.create(v, life.owner, title="For your wedding", occasion="wedding",
                          recipient_id=life.ids["noa"], body_text="Dance badly, on purpose.",
                          release_type="manual")
    capsules.seal(v, life.owner, cid)
    capsules.release(v, life.owner, cid, "now")
    c = Client(server)
    c.login("Noa")
    _, text = c.get("/messages")
    assert "wedding" in text and "Dance badly" not in text and "no rush" in text
    _, text = c.post(f"/messages/{cid}/open", {})
    assert "Dance badly, on purpose." in text


def test_family_can_pause_and_owner_is_locked_in_legacy(life, server):
    c = Client(server)
    c.login("Noa")
    c.get("/settings")
    _, text = c.post("/settings/pause", {})
    assert "paused" in text.lower()
    assert life.vault.principal(life.ids["noa"]).status == "paused"
    activate_legacy(life)
    o = Client(server)
    code, _ = o.login("Ido Example")
    assert code == 401


def test_no_engagement_mechanics_in_family_pages(life, server):
    c = Client(server)
    c.login("Maya")
    pages = "".join(c.get(p)[1] for p in ("/talk", "/memories", "/recordings", "/messages", "/settings"))
    for phrase in ("streak", "come back soon", "miss you", "don't forget", "days in a row"):
        assert phrase not in pages.lower()
    assert "<script" not in pages
