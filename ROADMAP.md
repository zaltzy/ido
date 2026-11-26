# IDO.OS Roadmap

Ordered by the revised implementation priorities. The legacy foundation
(M0–M6) must be complete before workplace automation (M9). Each milestone
has acceptance tests; "done" means those tests pass offline.

Status key: ✅ done · 🟡 partial · ⬜ not started

## M0 — Vault foundation ✅
- SQLite vault, documented schema, transactions, hash-chained audit log
- Principals, scrypt passphrases, roles, deny-by-default access rules
- Immutability triggers; `authorized_mutation`; secure privacy deletion (`scrub`)
- *Tests:* `test_identity_and_memory.py` (audit, immutability, erasure)

## M1 — Persistent identity & memory (priority 1) ✅
- Memories with source, approximate date, people, permissions, confidence, authenticity
- Life vs posthumous layers; generated content barred from life layer (code + SQL)
- Traits incl. contradictions/imperfections; revisions preserve history
- Immutable, hash-chained snapshots; yearly "age N" snapshots; audited corrections
- *Tests:* `test_identity_and_memory.py`

## M2 — Lifelong interviewer (priority 2) 🟡
- ✅ Coverage across themes × periods × people × child facets (counts only)
- ✅ Gap-driven questions from bank; storytelling follow-ups; depth cap
- ✅ Daily/extended sessions, journaling, voice entries (original audio kept)
- ✅ Optional local-model follow-up generation
- ⬜ Spaced re-asking of deferred questions over months/years
- ⬜ Detect contradictions between answers and ask about them gently
- ⬜ Local speech-to-text in the interview loop by default (faster-whisper)
- *Tests:* `test_fatherhood_interviewer_capsules.py`

## M3 — Family relationship models (priority 3) ✅ / 🟡
- ✅ Per-child facets (birth story, milestones, jokes, lessons, hopes, admiration...)
- ✅ Per-person communication style surfaced only to that person
- ✅ Specific grants (letters for one child), age limits, guardian controls
- ⬜ Per-child "relationship view" export (their own book of memories)
- ⬜ Child-controlled sharing of their own posthumous contributions with siblings

## M4 — Life chronology (priority 4) ✅ / 🟡
- ✅ Timeline by life period; Markdown chronicle with provenance on every entry
- ✅ Importers (`ido/importers.py`, `docs/IMPORTING.md`): WhatsApp (txt/zip, iOS/Android,
  Hebrew/English, voice messages kept), Messenger/Instagram DMs, Facebook, Instagram (with photos),
  X/Twitter, ChatGPT and Claude (own prompts only), notes folders. Only the subject's words;
  private until published; idempotent re-import; style suggestions (`test_importers.py`)
- ⬜ Importers: Google Takeout (Gmail, Photos EXIF dates), Telegram, email mbox, calendar
- ✅ Hebrew throughout (`test_hebrew.py`): gender-neutral question bank, Hebrew follow-ups,
  RTL web UI, Hebrew talk/safety (ERAN 1201), Hebrew search (trigram index + prefixes/suffixes),
  Hebrew evaluation cases, schema v2 migration
- ⬜ Owner command-line output beyond the interview loop is still English
- ⬜ Error messages raised deep in the core are still English
- ⬜ Places (gazetteer-free, user-entered) and map-free location timeline

## M5 — Authentic media preservation (priority 5) ✅ / 🟡
- ✅ Content-addressed originals, read-only, fixity verification
- ✅ FLAC / FFV1-MKV preservation copies via ffmpeg (originals untouched)
- ✅ Machine transcripts labelled as such (faster-whisper if installed)
- ⬜ Photo face tagging done by the subject (no cloud recognition)
- ⬜ Scheduled fixity audits with a report for custodians

## M6 — Behavioral fidelity & evaluation (priority 6) ✅ / 🟡
- ✅ Case categories for all fidelity dimensions; auto-generation from the record
- ✅ Provenance integrity (fabricated quotes fail), drift check, migration compare
- ✅ Owner feedback; consented family feedback (pending / quarantined)
- ⬜ Owner blind-rating sessions: "would I have said this?" with corrections
- ⬜ Longitudinal dashboards across years of runs

## M7 — Portability & backup (priority 7) ✅
- ✅ `ido-archive/1` open export with manifest, README, schema, JSONL, Markdown, media, source
- ✅ IDOBAK1 encrypted backups; Shamir k-of-n custodian recovery shares
- ✅ Restore onto a clean installation with full integrity verification (tested)
- ✅ Offline installation guide; persona spec independent of any model
- ⬜ Vendored wheel bundle of optional dependencies in backups

## M8 — Voice & appearance (priority 8) ⬜
- Curate subject likeness references (`media.is_subject_likeness`) ✅ data model
- Likeness policy directive (subject decides: synthetic voice yes/no, avatar yes/no)
- Local open-source TTS voice (e.g. Piper / Coqui-style models) trained only
  with the subject's consent; every synthetic utterance labelled
  INTERPRETATION and never presented as a recording
- Optional local avatar; off by default; per-family-member opt-in (`avatar` modality)

## M9a — Family conversational experience (priority 9) 🟡
- ✅ `ido-family` CLI: talk, memories, recordings, photos, messages, historical personas,
  pause/stop/forget; disclosure; safety; no engagement mechanics
- ✅ Local web UI `ido serve` (stdlib HTTP, no JavaScript, no external assets), iPhone-first:
  interview, journal, voice/photo/video upload, capsules, talk, memories, recordings,
  messages, settings; byte-range media for Safari; CSRF + strict CSP (`test_web.py`)
- ⬜ HTTPS for LAN use without browser warnings
- ⬜ Verified on a real iPhone (a-Shell on-device mode is untested)
- ⬜ Voice conversation (local STT/TTS) honoring modality settings

## M9 — Professional autonomy (priority 10) ⬜ (gate only)
- ✅ `representative.py` gate: propose → subject approves → execute; refused in legacy
- ⬜ Email drafting, meeting notes, scheduling — only after M2–M8 are done,
  only in living mode, only with explicit per-action approval

## Ongoing — Stewardship
- ✅ Custodian designation, directives, verified activation, transfer, retirement
- ⬜ Printable custodian kit (instructions + share + restore steps) as PDF/Markdown
- ⬜ Annual "restore drill" command that restores the latest backup to a temp dir and reports
