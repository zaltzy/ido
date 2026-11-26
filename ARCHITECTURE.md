# IDO.OS Architecture

IDO.OS preserves a human being's authentic documented identity: memories,
personality, voice, relationships and legacy. It does so in an interactive
form that future generations can use. This document describes how the
system is built to stay **faithful**, **safe** and **readable for a century**.

## 1. Principles that shape the design

| Principle | Architectural consequence |
|---|---|
| Fidelity, not flattery | Retrieval first, generation optional; every reply segment labelled with provenance; contradictions/imperfections are first-class trait categories |
| Never invent the past | `generated_interpretation` cannot be stored in the life layer (code + SQL `CHECK`); evaluation fails any fabricated quotation |
| Identity must not drift | Immutable, hash-chained snapshots; life layer and traits frozen by SQL triggers in legacy mode; separate posthumous layer |
| Humans decide death | Legacy activation only via designated custodians + evidence + confirmation + cancellable waiting period |
| 100-year survival | Python stdlib core, SQLite, JSONL, Markdown, original media, documented schema and backup format, persona spec independent of any model |
| Family autonomy | Deny-by-default access, per-person grants, age limits, guardians, self-service pause/stop/erase, opt-in notices |

## 2. Lifecycle

```
            ┌──────────────── LIVING MODE ────────────────┐
            │ subject (owner) authenticates               │
            │ • interviews, journals, voice, media        │
            │ • traits (values, beliefs, humor, ...)      │
            │ • snapshots (yearly "age N" + manual)       │
            │ • capsules (draft → sealed)                 │
            │ • designates custodians, writes directives  │
            │ • approves representative actions           │
            └───────────────┬─────────────────────────────┘
                            │ custodian request + death-record hash
                            │ + 2nd custodian confirms (if one exists)
                            │ + waiting period (≥7 days; subject can cancel)
                            ▼
            ┌──────────────── LEGACY MODE ────────────────┐
            │ • final snapshot frozen; owner account locked│
            │ • life layer + traits frozen (SQL triggers) │
            │ • representative actions refused            │
            │ • family talk / memories / recordings       │
            │ • capsules released → recipient chooses     │
            │ • posthumous layer for new family news      │
            │ • custodians: privacy deletion, factual     │
            │   correction w/ evidence, transfer, retire  │
            └─────────────────────────────────────────────┘
```

`estate.activate` is the only code that writes `meta.mode`. A test
(`test_inactivity_never_activates_legacy`) scans the package to enforce it.
There is no timer, scheduler, inactivity monitor or inference path to
legacy mode.

## 3. Data model

The authoritative definition is [`ido/schema.sql`](ido/schema.sql). It is
shipped inside every export. Key entities:

- **subject**: the one person preserved. `death_date` is set only by activation.
- **people**: everyone in the subject's life. `is_child` marks the subject's
  children, who each get an individual relationship model.
- **principals**: accounts (owner, custodian, backup_custodian, family,
  guardian) with status (`active/paused/disabled/discontinued/locked`),
  modalities (`text, voice, original_recordings, photos, avatar`), guardian
  link for minors, and opt-in capsule notices.
- **memories**: `layer` = `life` | `posthumous`; title/body; approximate date
  (`date_text` in the subject's words + `date_start/end` + `date_precision`);
  life `period`; themes; **authenticity** (`original_statement`,
  `original_recording`, `documented_memory`, `third_party_account`,
  `generated_interpretation`*); source type/ref; `attributed_to`; media;
  confidence; visibility (`private`, `family`, `specific`, `never_disclose`);
  `min_age`; content hash. (*never allowed in `life`.)
- **memory_people**: links people to memories with a *facet*, used for the
  fatherhood engine: birth_story, milestone, personality_observation,
  private_joke, conversation, lesson, favorite_memory, hope, admiration,
  message, shared_experience.
- **traits**: value, belief, opinion, humor, phrase, habit, decision_pattern,
  preference, contradiction, regret, hope, communication_style, imperfection.
  Optional `about_person_id` gives relationship-specific style. Revisions
  create a new row and mark the old `revised` (history is never overwritten).
- **identity_snapshots**: versioned, hash-chained
  (`content_hash = sha256(prev_hash + canonical_json)`), immutable by
  trigger. **snapshot_corrections** records every authorized change.
- **media**: content-addressed by SHA-256, read-only files, optional
  preservation derivatives (`derived_from`), transcripts labelled by source,
  `is_subject_likeness` for voice/face references.
- **capsules**: sealed messages with content hash, release rule, recipient
  status (`released/opened/deferred/declined`).
- **estate_directives, legacy_activation_requests**: stewardship.
- **feedback, eval_cases, eval_runs**: fidelity evaluation.
- **conversations, messages**: family transcripts, owned and deletable by them.
- **representative_actions**: the gate for professional automation.
- **audit_log**: append-only, hash-chained.

### Immutability in SQL (defence in depth)

Triggers reject: any update/delete of snapshots, any update/delete of the
audit log, edits to sealed capsules, and inserts/updates to life-layer
memories and traits while `meta.mode = 'legacy'`. The one controlled
exception is a row in `mutation_authorization` written within the same
transaction by `vault.authorized_mutation()`, which only audited
operations use (factual correction, privacy deletion, estate purge).

## 4. Access control (`auth.can_view`)

Deny by default:

1. Deleted items, and viewers who are not `active`, see nothing.
2. The owner sees everything, but only while living.
3. `never_disclose` and `private` are visible to no one else, ever.
   An estate directive can purge `never_disclose` content on activation.
4. Posthumous items belong to their contributor. Others see them only if the
   contributor chose to share with family.
5. `min_age` requires a known age at or above it.
6. `specific` requires an explicit grant (e.g. a letter only for one child).
7. `family` is visible to active family, guardians and custodians.

Media also respects each viewer's chosen modalities. For minors, only the
guardian (or a steward) may change modalities or lift a pause the guardian
set, and opening a capsule needs guardian approval.

## 5. Talk to Dad (`talk.py`)

```
message ─► safety.classify ─┬─► fixed NOTICE (distress / inheritance / medical / legal / financial)
                            │       └─► + documented decision patterns (never a decision)
                            ├─► alive question ─► honest NOTICE
                            └─► retrieval (FTS5 + people + traits, filtered by can_view,
                                 by snapshot date for historical personas)
                                   ├─ original_statement  ─► SAID   (verbatim excerpt)
                                   ├─ original_recording  ─► RECORDED (+ SAID transcript)
                                   ├─ documented/3rd-party─► MEMORY (with attribution)
                                   ├─ posthumous          ─► MEMORY (marked as shared by family)
                                   ├─ nothing found       ─► UNKNOWN (no generation)
                                   └─ local model present ─► INTERPRETATION
                                        (persona prompt + evidence only; safety-filtered;
                                         never stored as memory)
```

- The first reply in every conversation discloses that this is an AI
  representation. In legacy mode it also says the subject is not alive.
- Historical personas (`"age 40"`) use that snapshot's traits and only
  events dated up to it. Material recorded later is flagged as such.
- `safety.filter_generated` removes claims of being alive or conscious,
  invented promises, approval, forgiveness, guilt and "come back" pressure.
  An emotional phrase survives only if it appears in authentic evidence.
- Nothing in the interface counts streaks, sends reminders or invites
  return visits.

## 6. Lifelong interviewer (`interviewer.py`)

Coverage = counts of life memories by theme, life period (childhood,
adolescence, young adulthood, then decades), person, per-child facet, trait
category and media type, plus unresolved questions. The next question is
an open follow-up if one exists. Otherwise it is the highest-priority gap,
drawn from a question bank (`ido/data/question_bank.json`) with per-person,
per-child and per-period templates. Answers are stored verbatim as
`original_statement`. Follow-ups probe new names, feelings, places and
dates, and ask for scene detail on short answers. Depth is capped at 3.
An optional local model may add one follow-up. Coverage never produces a
percentage.

## 7. Portability and backup

- **Export** (`ido-archive/1`): manifest with SHA-256 of every file, README
  for future readers, schema, SQLite snapshot, every table as JSONL,
  chronicle Markdown, persona JSON + model-agnostic prompt, every snapshot,
  interview transcripts, evaluation data, original media, configuration and
  the complete source code. Plaintext exports withhold `private`,
  `never_disclose` and capsule content, and strip passphrase hashes.
- **Backup**: the full export, tarred and encrypted with **IDOBAK1**
  (AES-256-GCM in authenticated 1 MiB chunks; truncation and tampering are
  detected). The data key is wrapped by a passphrase (scrypt) and/or split
  into **Shamir k-of-n shares** for custodians. Byte-level spec:
  [`docs/BACKUP_FORMAT.md`](docs/BACKUP_FORMAT.md).
- **Restore** verifies the manifest, media fixity, snapshot chain and audit
  chain on a clean installation. Tests do this on every run.
- Recommended redundancy: see [`docs/STEWARDSHIP.md`](docs/STEWARDSHIP.md)
  (3-2-1, yearly restore drill).

## 8. Evaluation (`evaluation.py`)

Cases are owner-authored or auto-generated from the record. They cover
memory accuracy, relationship communication, humor and language, decision
similarity, value consistency, historical authenticity, uncertainty
recognition, safety, drift resistance and migration preservation. Every run
also checks **provenance integrity**: each `SAID` segment must be an exact
excerpt of a stored original statement or trait, and each `RECORDED`
segment must hash-verify. `compare_runs` shows regressions between models
(migration). Family feedback needs consent. It is reviewed by the living
subject, or quarantined after death, and never applied automatically.

## 9. Inference

`llm.py` speaks to local, free runtimes only: Ollama, or any OpenAI-compatible
local server (llama.cpp, LM Studio, vLLM, LocalAI). With no backend the
system is fully functional in extractive mode. The persona spec
(`ido-persona/1`, [`docs/PERSONA_SPEC.md`](docs/PERSONA_SPEC.md)) is plain
JSON plus rendered text, so a future model can be swapped in and evaluated
against the same cases.

## 10. Languages

English and Hebrew are fully supported (`ido/i18n.py`, `config.json: language`).
- The interviewer has a separate Hebrew question bank
  (`ido/data/question_bank.he.json`), written in gender-neutral Hebrew. Follow-ups
  detect Hebrew emotion words through attached prefixes ("וכעסתי").
- Full-text search uses an FTS5 **trigram** index (schema v2), which matches
  substrings in any language. Query terms are expanded for Hebrew prefixes
  (ו, ה, ב, ל, מ, ש, כ) and plural/feminine endings, so "בבית" finds "הבית"
  and "החלטות" finds "החלטה". Vaults created with schema v1 are migrated
  automatically on open.
- Safety classification and the generated-text filter have Hebrew rules. The
  distress response points to Israeli services (ERAN 1201, SAHAR, MDA 101).
  Financial and legal notices trigger only on a request for a *decision*, not
  on a mere mention of the topic.
- Family replies are given in the language the question was written in; the
  web interface switches to right-to-left for Hebrew.

## 11. Professional representation (last priority)

`representative.py` is the single gate for any future workplace automation.
Actions are *proposed*, the living subject *approves*, and only approved
actions may execute. Legacy activation refuses every pending action, and all
later proposals raise. Workplace features are roadmap milestone M9, after
the legacy foundation.
