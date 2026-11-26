# CLAUDE.md — working on IDO.OS

## What this project is

IDO.OS is a **lifelong, evidence-grounded digital representation of one
human being**: personality, voice, appearance, memories, values, humor,
relationships, imperfections and decision-making patterns. Its most
important purpose is to let the subject's children and later generations
interact with an authentic representation after the subject's death.

It preserves **who the person was, not just what they knew**. It is not
primarily a productivity agent. Design for a 50–100 year lifespan.

Read `ARCHITECTURE.md` before changing code and `ROADMAP.md` before
choosing what to build next.

## Non-negotiable requirements

These override convenience, features and deadlines. Each one is backed by
acceptance tests (`docs/ACCEPTANCE.md`); a change that breaks one of those
tests is wrong, even if the test looks inconvenient.

1. **Zero cost, local-first, open source, privacy-first.** No paid services,
   no cloud dependency, no telemetry. The core is pure Python standard library.
   Optional extras (`cryptography`, `faster-whisper`, Ollama/llama.cpp) must be
   free, open-source and local.
2. **Never invent a historical memory.** Nothing generated may enter the life
   record. `generated_interpretation` is rejected for the `life` layer in code
   *and* by a SQL `CHECK`.
3. **Provenance on everything.** Every memory has a source, approximate date,
   people, permissions, confidence and authenticity class. Every family-facing
   reply segment has exactly one label: `SAID`, `RECORDED`, `MEMORY`,
   `INTERPRETATION`, `UNKNOWN` (plus `NOTICE` for system speech).
4. **Fidelity over flattery.** Keep contradictions, mistakes, changing opinions
   and imperfections. Never invent affection, approval, forgiveness, promises
   or judgments and present them as the subject's words. When evidence is
   insufficient, say `UNKNOWN`.
5. **Legacy Mode activates only by a human process**: a custodian the subject
   designated, evidence (hash of an official death record), a second
   custodian's confirmation when one exists, and a waiting period the living
   subject can cancel. **Never** by inactivity, time alone or AI inference.
   `estate.activate` is the only code allowed to write `meta.mode`; a test
   enforces this.
6. **Legacy Mode never silently modifies identity.** The life layer and traits
   are frozen by SQL triggers. Post-death information goes to the separate
   `posthumous` layer. Snapshots are immutable except audited factual
   corrections (with evidence) and privacy deletions.
7. **No impersonation after death.** All representative/professional actions
   are refused in legacy mode. Legacy mode must not depend on the subject's
   email, phone, employer or subscriptions.
8. **Emotional safety.** Never claim to be alive or conscious; never create
   dependency, guilt or pressure to return; never discourage real
   relationships; never give inheritance/dispute instructions; never make
   medical, legal or financial decisions. Time-capsule delivery is always the
   recipient's choice; notices are opt-in and neutral.
9. **Family autonomy and privacy.** Deny by default. Per-person permissions,
   age limits, guardian controls for minors. Any family member can pause,
   disable or permanently discontinue (optionally erasing their data).
   Family feedback requires consent and never redefines the subject.
10. **Provider independence.** No dependency on Anthropic, OpenAI, Google,
    Microsoft, any cloud, any specific LLM or proprietary format. Generation
    is optional; with `backend = none` every feature works extractively.
    Never put vendor names in persona prompts.
11. **Open formats.** UTF-8, JSON/JSONL, Markdown, SQLite, original media
    byte-for-byte (FLAC/FFV1 preservation copies), documented schemas
    (`ido/schema.sql`), documented backup format (`docs/BACKUP_FORMAT.md`).
12. **No fake completeness metrics.** Coverage is counts only. Never compute a
    "percentage of the person captured".

## Implementation priorities (in order)

1. Persistent human identity and memory
2. Lifelong adaptive biographical interviews
3. Family relationship models
4. Personal life chronology
5. Authentic media preservation
6. Behavioral fidelity and evaluation
7. Long-term portability and backup
8. Voice and appearance
9. Family-facing conversational experience
10. Professional autonomy and meeting participation

The legacy foundation comes before workplace automation. Do not start
priority 10 work while earlier milestones in `ROADMAP.md` are open.

## Code map

| Module | Responsibility |
|---|---|
| `ido/schema.sql` | Authoritative, documented schema + immutability triggers |
| `ido/core.py` | Vault, transactions, audit hash chain, `authorized_mutation`, `scrub` |
| `ido/auth.py` | Principals, scrypt passphrases, roles, `can_view` access rules |
| `ido/chronicle.py` | People, memories (life/posthumous layers), traits, timeline |
| `ido/media.py` | Content-addressed originals, fixity, FLAC/FFV1 copies, transcription |
| `ido/identity.py` | Immutable hash-chained snapshots, corrections, persona spec |
| `ido/interviewer.py` | Coverage, gap-driven questions, follow-ups, journal, voice |
| `ido/capsules.py` | Time capsules: seal, verify, release, recipient choice |
| `ido/estate.py` | Custodians, directives, legacy activation, transfer, retirement |
| `ido/talk.py` | Talk to Dad engine: retrieval → labelled segments → optional generation |
| `ido/safety.py` | Message classification, fixed responses, generated-text filter |
| `ido/evaluation.py` | Fidelity cases, provenance integrity, drift, migration comparison |
| `ido/portability.py` | Open export, import, encrypted backup/restore |
| `ido/crypto.py` | IDOBAK1 AES-256-GCM stream format, Shamir key shares |
| `ido/llm.py` | Local backends: none / Ollama / OpenAI-compatible local server |
| `ido/representative.py` | Gate for (future) professional actions; refuses in legacy |
| `ido/cli.py` | `ido` — subject/steward command center |
| `ido/family_cli.py` | `ido-family` — the separate family-facing interface |
| `ido/i18n.py` | English/Hebrew strings, label names, Hebrew stop-words and emotion words |
| `ido/importers.py` | Import WhatsApp, social, AI-chat and notes exports: own words only, private by default |
| `ido/web.py` | `ido serve` — phone-friendly web UI (no JS); owner and family views |

## Conventions

- Every state-changing function takes the acting `Principal` and checks
  authority first (`auth.require_owner` / `auth.require_steward`).
- Every state change is written inside `vault.tx()` and recorded with
  `vault.audit(...)`.
- Never bypass an immutability trigger except through
  `vault.authorized_mutation(...)` inside an audited, authorized operation.
- After any privacy deletion call `vault.scrub()` so the text is gone from
  disk (FTS segments, WAL, free pages).
- Do not use gendered pronouns for the subject in system text; use the name.
- Every user-facing string goes through `i18n` (English and Hebrew). Hebrew text
  must not guess gender: use second-person past tense, `שלך`, infinitives and
  noun phrases ("במילים של עידו"), never `אתה`/imperatives toward the subject
  or family. Family replies follow the language the question was asked in.
- Safety rules (distress, inheritance, medical/legal/financial decisions,
  alive questions, generated-text filter) must exist in every supported
  language, with tests. Crisis resources must fit the language's region.
- Schema changes: bump `SCHEMA_VERSION`, add a migration step in
  `Vault._migrate`, update `docs/SCHEMA.md` notes and the export format.

## Commands

```bash
python3 -m pytest -q          # full acceptance suite (no network needed)
python3 -m ido.cli --help     # or `ido` after `pip install -e .`
python3 -m ido.family_cli --as <name> talk
```

Tests must pass offline with no model installed. Use `llm.ScriptedBackend`
to test generation paths deterministically.
