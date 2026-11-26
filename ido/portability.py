"""Hundred-year portability: open-format export, encrypted backup, restore.

An export (format ``ido-archive/1``) is a plain directory readable without
this software:

    MANIFEST.json            every file with its SHA-256; format versions
    README.md                how to read this archive with no special tools
    schema/schema.sql        the database schema, documented
    database/ido.sqlite      SQLite snapshot (SQLite is a Library of Congress
                             recommended preservation format)
    data/<table>.jsonl       every table as UTF-8 JSON Lines
    chronicle/CHRONICLE.md   the life story as Markdown
    persona/persona.json     portable persona definition (ido-persona/1)
    persona/prompt.txt       model-agnostic instructions for any future LLM
    snapshots/v<N>.json      every identity snapshot, verbatim
    interviews/transcripts.md
    evaluation/cases.jsonl, evaluation/runs.jsonl
    media/                   original media, byte-for-byte
    config/config.json       inference/model configuration
    software/                complete source code, docs, dependency manifest

A backup is that directory as a tar file encrypted with IDOBAK1.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

from . import auth, chronicle, crypto, identity, media
from .core import (FORMAT, SCHEMA_VERSION, IdoError, IntegrityError, Principal, Vault,
                   schema_sql, sha256_file, utcnow)

ARCHIVE_FORMAT = "ido-archive/1"
TABLES = ("meta", "subject", "people", "principals", "media", "memories", "memory_people",
          "grants", "traits", "identity_snapshots", "snapshot_corrections", "interview_sessions",
          "interview_questions", "capsules", "estate_directives", "legacy_activation_requests",
          "feedback", "eval_cases", "eval_runs", "conversations", "messages",
          "representative_actions", "audit_log")
_SECRET_COLUMNS = {"principals": ("passphrase_hash",)}


def export(vault: Vault, actor: Principal, dest: Path | str, *, include_restricted: bool = False) -> Path:
    """Write a full open-format archive. ``include_restricted`` keeps private
    and never-disclose content (used for encrypted backups only)."""
    auth.require_steward(vault, actor, "export the archive")
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise IdoError(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    for d in ("schema", "database", "data", "chronicle", "persona", "snapshots", "interviews",
              "evaluation", "media", "config", "software"):
        (dest / d).mkdir()

    (dest / "schema" / "schema.sql").write_text(schema_sql(), encoding="utf-8")
    db_copy = dest / "database" / "ido.sqlite"
    vault.conn.execute("VACUUM INTO ?", (str(db_copy),))
    redacted_ids: set[str] = set()
    if not include_restricted:
        redacted_ids = _redact_copy(db_copy)
    if not include_restricted:
        _strip_secrets(db_copy)

    src = sqlite3.connect(db_copy)
    src.row_factory = sqlite3.Row
    for t in TABLES:
        with open(dest / "data" / f"{t}.jsonl", "w", encoding="utf-8") as f:
            for r in src.execute(f"SELECT * FROM {t}"):
                f.write(json.dumps(dict(r), ensure_ascii=False, sort_keys=True) + "\n")
    src.close()

    # media originals (and preservation copies)
    for r in vault.conn.execute("SELECT id, rel_path, visibility FROM media"):
        if not include_restricted and r["visibility"] in ("private", "never_disclose"):
            continue
        p = vault.media_dir / r["rel_path"]
        if p.exists():
            out = dest / "media" / r["rel_path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, out)

    (dest / "chronicle" / "CHRONICLE.md").write_text(
        chronicle.render_markdown(vault, vault.owner() if include_restricted else _archivist(vault)),
        encoding="utf-8")
    snap = identity.final(vault) or identity.latest(vault)
    if snap is not None:
        spec = identity.persona_spec(vault, snap, None if include_restricted else _archivist(vault))
        (dest / "persona" / "persona.json").write_text(
            json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (dest / "persona" / "prompt.txt").write_text(identity.render_prompt(spec) + "\n", encoding="utf-8")
    for s in identity.snapshots(vault):
        (dest / "snapshots" / f"v{s['version']}.json").write_text(json.dumps({
            "id": s["id"], "version": s["version"], "label": s["label"], "taken_at": s["taken_at"],
            "is_final": bool(s["is_final"]), "content_hash": s["content_hash"],
            "prev_hash": s["prev_hash"], "content": json.loads(s["content"])},
            indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (dest / "interviews" / "transcripts.md").write_text(_transcripts(vault, redacted_ids,
                                                                     include_restricted),
                                                        encoding="utf-8")
    for name, table in (("cases", "eval_cases"), ("runs", "eval_runs")):
        with open(dest / "evaluation" / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in vault.conn.execute(f"SELECT * FROM {table}"):
                f.write(json.dumps(dict(r), ensure_ascii=False, sort_keys=True) + "\n")
    cfg = vault.config()
    (dest / "config" / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    _copy_software(dest / "software")
    (dest / "README.md").write_text(_ARCHIVE_README.format(
        name=vault.subject()["full_name"], date=utcnow()), encoding="utf-8")
    _write_manifest(vault, dest, include_restricted)
    vault.audit(actor.id, "archive.export", str(dest), {"restricted": include_restricted})
    return dest


def _archivist(vault: Vault) -> Principal:
    """A synthetic viewer that sees family-visible content only."""
    return Principal("archivist", "archivist", "custodian", None, None, None, "active",
                     ["text", "original_recordings", "photos"], False)


def _redact_copy(db_copy: Path) -> set[str]:
    c = sqlite3.connect(db_copy, isolation_level=None)
    c.execute("PRAGMA secure_delete = ON")
    ids = [r[0] for r in c.execute(
        "SELECT id FROM memories WHERE visibility IN ('private','never_disclose')")]
    c.execute("BEGIN")
    for mid in ids:
        c.execute("INSERT OR IGNORE INTO mutation_authorization VALUES ('memories', ?, 'export')", (mid,))
        c.execute("UPDATE memories SET title = '[restricted]', body = '[restricted]', media_id = NULL"
                  " WHERE id = ?", (mid,))
        c.execute("DELETE FROM memory_fts WHERE memory_id = ?", (mid,))
    c.execute("DELETE FROM mutation_authorization")
    c.execute("INSERT INTO memory_fts(memory_fts) VALUES ('optimize')")
    c.execute("DELETE FROM media WHERE visibility IN ('private','never_disclose')")
    # Capsules are personal messages to specific recipients: only in encrypted backups.
    c.execute("DROP TRIGGER IF EXISTS capsule_sealed_immutable")
    c.execute("UPDATE capsules SET body_text = '[capsule content is kept only in encrypted backups]'"
              " WHERE body_text != ''")
    c.execute("COMMIT")
    c.execute("VACUUM")
    c.close()
    return set(ids)


def _strip_secrets(db_copy: Path) -> None:
    c = sqlite3.connect(db_copy, isolation_level=None)
    c.execute("UPDATE principals SET passphrase_hash = NULL")
    c.execute("VACUUM")
    c.close()


def _transcripts(vault: Vault, redacted: set[str], include_restricted: bool) -> str:
    out = ["# Interview transcripts", "", "Questions and the subject's verbatim answers.", ""]
    rows = vault.conn.execute(
        "SELECT q.text AS q, q.asked_at, m.id AS mid, m.body, m.visibility, m.deleted_at"
        " FROM interview_questions q JOIN memories m ON m.id = q.answer_memory"
        " ORDER BY q.asked_at").fetchall()
    for r in rows:
        if r["deleted_at"]:
            continue
        hidden = not include_restricted and r["visibility"] in ("private", "never_disclose")
        out += [f"## {r['q']}", f"*{r['asked_at'] or ''}*", "",
                "[restricted]" if hidden else r["body"], ""]
    return "\n".join(out)


def _copy_software(dest: Path) -> None:
    pkg = Path(__file__).resolve().parent
    shutil.copytree(pkg, dest / "ido", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    root = pkg.parent
    for name in ("pyproject.toml", "README.md", "CLAUDE.md", "ARCHITECTURE.md", "ROADMAP.md",
                 "requirements.txt", "LICENSE"):
        if (root / name).exists():
            shutil.copyfile(root / name, dest / name)
    if (root / "docs").is_dir():
        shutil.copytree(root / "docs", dest / "docs")
    if (root / "tests").is_dir():
        shutil.copytree(root / "tests", dest / "tests",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _write_manifest(vault: Vault, dest: Path, restricted: bool) -> None:
    files = {}
    for p in sorted(dest.rglob("*")):
        if p.is_file() and p.name != "MANIFEST.json":
            files[p.relative_to(dest).as_posix()] = sha256_file(p)
    manifest = {"format": ARCHIVE_FORMAT, "vault_format": FORMAT, "schema_version": SCHEMA_VERSION,
                "created_at": utcnow(), "subject": vault.subject()["full_name"],
                "mode": vault.mode, "includes_restricted": restricted, "files": files}
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                        encoding="utf-8")


def verify_archive(archive: Path | str) -> list[str]:
    archive = Path(archive)
    m = json.loads((archive / "MANIFEST.json").read_text(encoding="utf-8"))
    problems = []
    for rel, digest in m["files"].items():
        p = archive / rel
        if not p.exists():
            problems.append(f"missing {rel}")
        elif sha256_file(p) != digest:
            problems.append(f"changed {rel}")
    return problems


def import_archive(archive: Path | str, dest: Path | str) -> Vault:
    """Rebuild a working vault from an archive on a clean installation."""
    archive, dest = Path(archive), Path(dest)
    problems = verify_archive(archive)
    if problems:
        raise IntegrityError("archive failed verification: " + "; ".join(problems[:5]))
    if (dest / "ido.sqlite").exists():
        raise IdoError(f"a vault already exists at {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(archive / "database" / "ido.sqlite", dest / "ido.sqlite")
    if (archive / "media").is_dir():
        shutil.copytree(archive / "media", dest / "media", dirs_exist_ok=True)
    else:
        (dest / "media").mkdir()
    cfg = archive / "config" / "config.json"
    if cfg.exists():
        shutil.copyfile(cfg, dest / "config.json")
    v = Vault(dest)
    issues = media.verify_fixity(v) + identity.verify_chain(v)
    if not v.verify_audit_chain():
        issues.append("audit chain broken")
    if issues:
        raise IntegrityError("restored vault failed checks: " + "; ".join(issues[:5]))
    v.audit(None, "archive.import", str(archive))
    return v


def backup(vault: Vault, actor: Principal, out_file: Path | str, passphrase: str | None,
           threshold: int = 0, shares: int = 0) -> list[str]:
    """Encrypted full backup (includes restricted content). Returns custodian
    recovery shares when ``shares`` > 0 — give one to each custodian."""
    auth.require_steward(vault, actor, "create backups")
    out_file = Path(out_file)
    with tempfile.TemporaryDirectory() as td:
        arch = export(vault, actor, Path(td) / "archive", include_restricted=True)
        tar_path = Path(td) / "archive.tar"
        with tarfile.open(tar_path, "w") as tar:
            tar.add(arch, arcname="archive")
        out = crypto.encrypt_file(tar_path, out_file, passphrase, threshold, shares,
                                  note=f"IDO.OS backup of {vault.subject()['full_name']}")
    vault.audit(actor.id, "archive.backup", str(out_file), {"shares": shares, "threshold": threshold})
    return out


def restore(backup_file: Path | str, dest: Path | str, passphrase: str | None = None,
            shares: list[str] | None = None) -> Vault:
    with tempfile.TemporaryDirectory() as td:
        tar_path = Path(td) / "archive.tar"
        crypto.decrypt_file(Path(backup_file), tar_path, passphrase, shares)
        with tarfile.open(tar_path) as tar:
            tar.extractall(td, filter="data")
        return import_archive(Path(td) / "archive", dest)


_ARCHIVE_README = """# IDO.OS archive — {name}

Created {date}.

This folder preserves the documented life, memories, voice, values and
relationships of {name}. It was designed to be readable for a hundred
years without the software that made it.

## Start here
* `chronicle/CHRONICLE.md` — the life story, in plain text.
* `media/` — original photographs, audio and video, exactly as recorded.
  File names are the SHA-256 of their content; `data/media.jsonl` says
  what each file is, when it was made and who appears in it.
* `persona/persona.json` and `persona/prompt.txt` — a model-independent
  description of how {name} spoke, thought and what they valued, with
  evidence. Any future language model can be given `prompt.txt` plus
  memories from `data/memories.jsonl`.
* `snapshots/` — how {name}'s documented identity changed over time.

## Authenticity
Every memory has an `authenticity` field:
`original_statement` (their own words), `original_recording`,
`documented_memory`, `third_party_account` (someone else's story,
attributed). Nothing in the life record was generated by AI.

## Integrity
`MANIFEST.json` lists every file with its SHA-256. Check any file with
`sha256sum <file>` (Linux/macOS) or `certutil -hashfile <file> SHA256`
(Windows).

## Rebuilding the software
`software/` contains the complete source code and documentation. See
`software/docs/OFFLINE_INSTALL.md`. It needs only Python 3.11+.

## Data formats
UTF-8 JSON Lines (`data/*.jsonl`), Markdown, SQLite 3
(`database/ido.sqlite`, schema in `schema/schema.sql`), and the original
media formats.
"""
