-- IDO.OS identity vault schema  (format: ido-vault, schema_version 2)
--
-- This file is the authoritative, human-readable definition of the vault
-- database. It is shipped inside every export so a future reader can
-- understand the data without the original application.
--
-- Conventions
--   * All text is UTF-8. All timestamps are ISO-8601 UTC strings
--     ("2026-11-26T10:00:00Z"). Calendar dates are "YYYY-MM-DD".
--   * Approximate dates use date_start/date_end + date_precision
--     ('day','month','year','decade','approximate','unknown') plus the
--     owner's own words in date_text ("the summer I turned 12").
--   * List-valued columns hold JSON arrays (UTF-8 JSON text).
--   * IDs are random 26-char lowercase strings, except media (sha256).
--
-- Invariants enforced in SQL (defence in depth; the app enforces them too)
--   * identity_snapshots and sealed capsules are immutable.
--   * In legacy mode the 'life' memory layer and traits are frozen.
--   * A 'generated_interpretation' can never be stored in the life layer.
--   * The audit log is append-only.
-- The only way past an immutability trigger is a row in
-- mutation_authorization written in the same transaction by an
-- explicitly authorized, audited operation (factual correction or
-- privacy deletion).

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- keys: schema_version, format, created_at, mode ('living'|'legacy'),
--       final_snapshot_id, legacy_activated_at

CREATE TABLE IF NOT EXISTS mutation_authorization (
    target     TEXT NOT NULL,      -- table name
    target_id  TEXT NOT NULL,
    reason     TEXT NOT NULL,
    PRIMARY KEY (target, target_id)
);

-- The human being this vault preserves. Exactly one row.
CREATE TABLE IF NOT EXISTS subject (
    id             TEXT PRIMARY KEY,
    full_name      TEXT NOT NULL,
    preferred_name TEXT,
    birth_date     TEXT,            -- YYYY-MM-DD
    death_date     TEXT,            -- set only by verified legacy activation
    created_at     TEXT NOT NULL
);

-- People in the subject's life (family, friends, colleagues).
CREATE TABLE IF NOT EXISTS people (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    relation    TEXT NOT NULL,      -- 'child','spouse','parent','sibling','friend',...
    birth_date  TEXT,
    is_child    INTEGER NOT NULL DEFAULT 0,  -- one of the subject's children
    nicknames   TEXT NOT NULL DEFAULT '[]',  -- JSON array
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

-- Accounts that may use the vault (owner, custodians, family members).
CREATE TABLE IF NOT EXISTS principals (
    id                 TEXT PRIMARY KEY,
    display_name       TEXT NOT NULL,
    role               TEXT NOT NULL CHECK (role IN
                         ('owner','custodian','backup_custodian','family','guardian')),
    person_id          TEXT REFERENCES people(id),
    birth_date         TEXT,        -- for age-appropriate content
    guardian_id        TEXT REFERENCES principals(id),  -- required for minors
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN
                         ('active','paused','disabled','discontinued','locked')),
    modalities         TEXT NOT NULL DEFAULT '["text","original_recordings","photos"]',
                         -- JSON subset of text, voice, original_recordings, photos, avatar
    capsule_notifications INTEGER NOT NULL DEFAULT 0, -- opt-in to "a message is available"
    passphrase_hash    TEXT,        -- scrypt$N$r$p$salt$hash
    created_at         TEXT NOT NULL
);

-- Original media, content-addressed. Files live at media/<aa>/<sha256><ext>
-- and are never modified. Preservation derivatives are separate rows.
CREATE TABLE IF NOT EXISTS media (
    id                TEXT PRIMARY KEY,   -- sha256 of the original bytes
    kind              TEXT NOT NULL CHECK (kind IN ('audio','video','photo','document','text','other')),
    original_filename TEXT NOT NULL,
    mime              TEXT NOT NULL,
    bytes             INTEGER NOT NULL,
    rel_path          TEXT NOT NULL,
    recorded_at       TEXT,               -- approximate capture date
    description       TEXT NOT NULL DEFAULT '',
    authenticity      TEXT NOT NULL CHECK (authenticity IN
                         ('original_recording','original_statement','documented_memory','third_party_account')),
    derived_from      TEXT REFERENCES media(id),  -- non-null for preservation copies
    transcript        TEXT,
    transcript_source TEXT,               -- 'owner','machine:<engine>'
    visibility        TEXT NOT NULL DEFAULT 'family' CHECK (visibility IN
                         ('private','family','specific','never_disclose')),
    min_age           INTEGER NOT NULL DEFAULT 0,
    is_subject_likeness INTEGER NOT NULL DEFAULT 0, -- voice/face reference of the subject
    added_by          TEXT REFERENCES principals(id),
    added_at          TEXT NOT NULL
);

-- Memories. layer='life' is the subject's own documented life.
-- layer='posthumous' holds events/information added after death
-- (e.g. a child shares news); it never alters the life layer.
CREATE TABLE IF NOT EXISTS memories (
    id              TEXT PRIMARY KEY,
    layer           TEXT NOT NULL DEFAULT 'life' CHECK (layer IN ('life','posthumous')),
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    date_text       TEXT NOT NULL DEFAULT '',
    date_start      TEXT,
    date_end        TEXT,
    date_precision  TEXT NOT NULL DEFAULT 'unknown',
    period          TEXT,               -- chronicle period key, e.g. 'childhood','40s'
    themes          TEXT NOT NULL DEFAULT '[]',
    authenticity    TEXT NOT NULL CHECK (authenticity IN
                      ('original_statement','original_recording','documented_memory',
                       'third_party_account','generated_interpretation')),
    source_type     TEXT NOT NULL,      -- 'interview','journal','import','letter','recording','family'
    source_ref      TEXT NOT NULL,      -- where it came from (session id, file, person)
    attributed_to   TEXT,               -- for third_party_account: who told it
    media_id        TEXT REFERENCES media(id),
    confidence      REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0 AND confidence <= 1),
    visibility      TEXT NOT NULL DEFAULT 'family' CHECK (visibility IN
                      ('private','family','specific','never_disclose')),
    min_age         INTEGER NOT NULL DEFAULT 0,
    owner_principal TEXT REFERENCES principals(id), -- posthumous: the family member who owns it
    created_by      TEXT REFERENCES principals(id),
    created_at      TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    deleted_at      TEXT,
    CHECK (NOT (layer = 'life' AND authenticity = 'generated_interpretation'))
);

CREATE TABLE IF NOT EXISTS memory_people (
    memory_id  TEXT NOT NULL REFERENCES memories(id),
    person_id  TEXT NOT NULL REFERENCES people(id),
    facet      TEXT NOT NULL DEFAULT 'involved',
      -- fatherhood facets: shared_experience, birth_story, milestone,
      -- personality_observation, private_joke, conversation, lesson,
      -- favorite_memory, hope, admiration, message
    PRIMARY KEY (memory_id, person_id, facet)
);

-- Explicit per-principal grants for visibility='specific' items.
CREATE TABLE IF NOT EXISTS grants (
    item_type    TEXT NOT NULL CHECK (item_type IN ('memory','media','trait')),
    item_id      TEXT NOT NULL,
    principal_id TEXT NOT NULL REFERENCES principals(id),
    PRIMARY KEY (item_type, item_id, principal_id)
);

-- Substring (trigram) index: works for Hebrew, where prefixes attach to
-- words ("בבית" contains "בית"), and for any other language. Needs SQLite 3.34+.
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    memory_id UNINDEXED, title, body, themes, tokenize = 'trigram'
);

-- Identity traits: values, beliefs, opinions, humor, phrases, habits,
-- decision patterns, contradictions, regrets, hopes. Revisions never
-- overwrite: a changed opinion creates a new row and marks the old one
-- 'revised', so the history of who the subject was is preserved.
CREATE TABLE IF NOT EXISTS traits (
    id              TEXT PRIMARY KEY,
    category        TEXT NOT NULL CHECK (category IN
                      ('value','belief','opinion','humor','phrase','habit',
                       'decision_pattern','preference','contradiction','regret',
                       'hope','communication_style','imperfection')),
    statement       TEXT NOT NULL,      -- in the subject's own words where possible
    about_person_id TEXT REFERENCES people(id), -- relationship-specific style
    evidence        TEXT NOT NULL DEFAULT '[]', -- JSON array of memory ids
    authenticity    TEXT NOT NULL CHECK (authenticity IN
                      ('original_statement','documented_memory','third_party_account')),
    recorded_at     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'current' CHECK (status IN ('current','revised','retracted')),
    supersedes      TEXT REFERENCES traits(id),
    visibility      TEXT NOT NULL DEFAULT 'family',
    created_by      TEXT REFERENCES principals(id)
);

-- Versioned, hash-chained, immutable identity snapshots.
CREATE TABLE IF NOT EXISTS identity_snapshots (
    id            TEXT PRIMARY KEY,
    version       INTEGER NOT NULL UNIQUE,
    label         TEXT NOT NULL,        -- e.g. 'age 40', 'final'
    age_years     INTEGER,
    taken_at      TEXT NOT NULL,
    is_final      INTEGER NOT NULL DEFAULT 0,
    content       TEXT NOT NULL,        -- canonical JSON (see docs/PERSONA_SPEC.md)
    content_hash  TEXT NOT NULL,
    prev_hash     TEXT NOT NULL,
    authenticated_by TEXT REFERENCES principals(id)
);

CREATE TABLE IF NOT EXISTS snapshot_corrections (
    id            TEXT PRIMARY KEY,
    snapshot_id   TEXT NOT NULL REFERENCES identity_snapshots(id),
    kind          TEXT NOT NULL CHECK (kind IN ('factual','privacy_deletion')),
    path          TEXT NOT NULL,        -- JSON path inside content, e.g. 'facts.birthplace'
    reason        TEXT NOT NULL,
    evidence      TEXT NOT NULL DEFAULT '',
    old_hash      TEXT NOT NULL,
    new_hash      TEXT NOT NULL,
    authorized_by TEXT NOT NULL REFERENCES principals(id),
    created_at    TEXT NOT NULL
);

-- Lifelong interviewer
CREATE TABLE IF NOT EXISTS interview_sessions (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('daily','extended','journal','voice')),
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);

CREATE TABLE IF NOT EXISTS interview_questions (
    id            TEXT PRIMARY KEY,
    text          TEXT NOT NULL,
    theme         TEXT NOT NULL,
    period        TEXT,
    person_id     TEXT REFERENCES people(id),
    follow_up_of  TEXT REFERENCES interview_questions(id),
    origin        TEXT NOT NULL,       -- 'bank','gap','follow_up','llm','owner'
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN
                    ('open','answered','skipped','deferred')),
    priority      INTEGER NOT NULL DEFAULT 50,
    session_id    TEXT REFERENCES interview_sessions(id),
    answer_memory TEXT REFERENCES memories(id),
    created_at    TEXT NOT NULL,
    asked_at      TEXT
);

-- Time capsules: authenticated messages for future events.
CREATE TABLE IF NOT EXISTS capsules (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL,
    occasion         TEXT NOT NULL,     -- 'birthday','graduation','wedding',...
    recipient_id     TEXT NOT NULL REFERENCES principals(id),
    body_text        TEXT NOT NULL DEFAULT '',
    media_id         TEXT REFERENCES media(id),
    release_type     TEXT NOT NULL CHECK (release_type IN ('date','event','manual')),
    release_date     TEXT,
    release_event    TEXT,
    sensitive        INTEGER NOT NULL DEFAULT 1,
    min_age          INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'draft' CHECK (status IN
                       ('draft','sealed','released','opened','declined','deferred')),
    content_hash     TEXT,              -- sha256 over canonical capsule content at seal
    sealed_at        TEXT,
    released_at      TEXT,
    opened_at        TEXT,
    created_by       TEXT NOT NULL REFERENCES principals(id),
    created_at       TEXT NOT NULL
);

-- Digital estate
CREATE TABLE IF NOT EXISTS estate_directives (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN
                  ('retention','deletion','shutdown_condition','never_disclose',
                   'recipient_specific','preservation_policy','likeness_policy',
                   'purge_never_disclose_on_activation','note')),
    text        TEXT NOT NULL,
    data        TEXT NOT NULL DEFAULT '{}',
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS legacy_activation_requests (
    id                TEXT PRIMARY KEY,
    requested_by      TEXT NOT NULL REFERENCES principals(id),
    requested_at      TEXT NOT NULL,
    death_date        TEXT NOT NULL,
    evidence_desc     TEXT NOT NULL,
    evidence_sha256   TEXT NOT NULL,     -- hash of the death certificate / official record
    confirmations     TEXT NOT NULL DEFAULT '[]', -- JSON [{principal_id, at}]
    earliest_activation TEXT NOT NULL,   -- end of the mandatory waiting period
    status            TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                        ('pending','activated','cancelled','rejected')),
    resolved_at       TEXT,
    resolved_by       TEXT REFERENCES principals(id)
);

-- Feedback on fidelity. Never silently applied to identity.
CREATE TABLE IF NOT EXISTS feedback (
    id            TEXT PRIMARY KEY,
    principal_id  TEXT NOT NULL REFERENCES principals(id),
    target_type   TEXT NOT NULL,      -- 'response','memory','trait','snapshot'
    target_id     TEXT,
    rating        INTEGER,            -- 1..5 optional
    text          TEXT NOT NULL,
    consent       INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                    ('pending','accepted','rejected','quarantined')),
    reviewed_by   TEXT REFERENCES principals(id),
    created_at    TEXT NOT NULL
);

-- Behavioural evaluation
CREATE TABLE IF NOT EXISTS eval_cases (
    id              TEXT PRIMARY KEY,
    category        TEXT NOT NULL,
    prompt          TEXT NOT NULL,
    principal_id    TEXT REFERENCES principals(id),  -- who is asking (relationship tests)
    snapshot_label  TEXT,                -- historical persona to address, or NULL
    expect_any      TEXT NOT NULL DEFAULT '[]', -- at least one must appear
    expect_all      TEXT NOT NULL DEFAULT '[]',
    must_not        TEXT NOT NULL DEFAULT '[]',
    expect_labels   TEXT NOT NULL DEFAULT '[]', -- e.g. ["UNKNOWN"]
    forbid_labels   TEXT NOT NULL DEFAULT '[]',
    origin          TEXT NOT NULL,       -- 'owner','auto'
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_runs (
    id            TEXT PRIMARY KEY,
    run_at        TEXT NOT NULL,
    backend       TEXT NOT NULL,
    model         TEXT NOT NULL,
    persona_hash  TEXT NOT NULL,
    summary       TEXT NOT NULL,         -- JSON scores per category
    results       TEXT NOT NULL          -- JSON per-case results
);

-- Family conversations (Talk to Dad). Owned by the family member,
-- who may delete them at any time.
CREATE TABLE IF NOT EXISTS conversations (
    id            TEXT PRIMARY KEY,
    principal_id  TEXT NOT NULL REFERENCES principals(id),
    snapshot_id   TEXT REFERENCES identity_snapshots(id),
    started_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id),
    role             TEXT NOT NULL CHECK (role IN ('family','representation')),
    text             TEXT NOT NULL,
    segments         TEXT NOT NULL DEFAULT '[]', -- JSON provenance-labelled segments
    created_at       TEXT NOT NULL
);

-- Professional representative actions (Living mode only).
CREATE TABLE IF NOT EXISTS representative_actions (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    payload     TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('proposed','approved','refused','executed')),
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

-- Append-only, hash-chained audit log.
CREATE TABLE IF NOT EXISTS audit_log (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT NOT NULL,
    principal_id TEXT,
    action       TEXT NOT NULL,
    target       TEXT NOT NULL DEFAULT '',
    details      TEXT NOT NULL DEFAULT '{}',
    prev_hash    TEXT NOT NULL,
    hash         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_period ON memories(period);
CREATE INDEX IF NOT EXISTS idx_memories_layer ON memories(layer);
CREATE INDEX IF NOT EXISTS idx_memory_people_person ON memory_people(person_id);
CREATE INDEX IF NOT EXISTS idx_traits_category ON traits(category, status);

-- ---------------------------------------------------------------------
-- Immutability triggers
-- ---------------------------------------------------------------------

CREATE TRIGGER IF NOT EXISTS snapshots_no_update
BEFORE UPDATE ON identity_snapshots
WHEN NOT EXISTS (SELECT 1 FROM mutation_authorization
                 WHERE target = 'identity_snapshots' AND target_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'identity snapshots are immutable');
END;

CREATE TRIGGER IF NOT EXISTS snapshots_no_delete
BEFORE DELETE ON identity_snapshots
BEGIN
    SELECT RAISE(ABORT, 'identity snapshots cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS capsule_sealed_immutable
BEFORE UPDATE OF title, body_text, media_id, recipient_id, release_type,
                 release_date, release_event, content_hash, created_by
ON capsules
WHEN OLD.sealed_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'sealed capsules are immutable');
END;

CREATE TRIGGER IF NOT EXISTS life_layer_frozen_insert
BEFORE INSERT ON memories
WHEN NEW.layer = 'life' AND (SELECT value FROM meta WHERE key = 'mode') = 'legacy'
BEGIN
    SELECT RAISE(ABORT, 'life layer is frozen in legacy mode');
END;

CREATE TRIGGER IF NOT EXISTS life_layer_frozen_update
BEFORE UPDATE ON memories
WHEN OLD.layer = 'life' AND (SELECT value FROM meta WHERE key = 'mode') = 'legacy'
     AND NOT EXISTS (SELECT 1 FROM mutation_authorization
                     WHERE target = 'memories' AND target_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'life layer is frozen in legacy mode');
END;

CREATE TRIGGER IF NOT EXISTS traits_frozen_insert
BEFORE INSERT ON traits
WHEN (SELECT value FROM meta WHERE key = 'mode') = 'legacy'
BEGIN
    SELECT RAISE(ABORT, 'identity traits are frozen in legacy mode');
END;

CREATE TRIGGER IF NOT EXISTS traits_frozen_update
BEFORE UPDATE ON traits
WHEN (SELECT value FROM meta WHERE key = 'mode') = 'legacy'
     AND NOT EXISTS (SELECT 1 FROM mutation_authorization
                     WHERE target = 'traits' AND target_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'identity traits are frozen in legacy mode');
END;
