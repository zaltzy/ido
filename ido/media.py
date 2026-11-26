"""Authentic media preservation.

Originals are stored byte-for-byte, content-addressed by SHA-256 and never
modified or re-encoded. Optional *preservation derivatives* (FLAC for
audio, FFV1/Matroska for video) are made with ffmpeg when available and
stored as separate rows linked to the original via ``derived_from``.
"""
from __future__ import annotations

import mimetypes
import shutil
import sqlite3
import subprocess
from pathlib import Path

from . import auth
from .core import IdoError, IntegrityError, Principal, Vault, sha256_file, utcnow

KIND_BY_PREFIX = {"audio/": "audio", "video/": "video", "image/": "photo", "text/": "text"}
DOC_EXT = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".md", ".txt", ".eml"}


def _kind(mime: str, ext: str) -> str:
    for prefix, kind in KIND_BY_PREFIX.items():
        if mime.startswith(prefix):
            return "document" if kind == "text" and ext in DOC_EXT else kind
    return "document" if ext in DOC_EXT else "other"


def ingest(vault: Vault, actor: Principal, src: Path | str, *, description: str = "",
           recorded_at: str | None = None, authenticity: str = "original_recording",
           visibility: str = "family", min_age: int = 0, likeness: bool = False,
           transcript: str | None = None, transcript_source: str | None = None) -> str:
    """Copy an original file into the vault. Returns its sha256 id."""
    if vault.mode == "legacy":
        auth.require_steward(vault, actor, "add media")
    else:
        auth.require_owner(vault, actor, "add original media")
    src = Path(src)
    if not src.is_file():
        raise IdoError(f"not a file: {src}")
    digest = sha256_file(src)
    existing = vault.conn.execute("SELECT id FROM media WHERE id = ?", (digest,)).fetchone()
    if existing:
        return digest
    ext = src.suffix.lower()
    mime = mimetypes.guess_type(src.name)[0] or "application/octet-stream"
    rel = Path(digest[:2]) / f"{digest}{ext}"
    dest = vault.media_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    if sha256_file(dest) != digest:
        dest.unlink(missing_ok=True)
        raise IntegrityError("copy verification failed")
    dest.chmod(0o444)
    with vault.tx() as c:
        c.execute("INSERT INTO media(id, kind, original_filename, mime, bytes, rel_path, recorded_at,"
                  " description, authenticity, transcript, transcript_source, visibility, min_age,"
                  " is_subject_likeness, added_by, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (digest, _kind(mime, ext), src.name, mime, dest.stat().st_size, rel.as_posix(),
                   recorded_at, description, authenticity, transcript, transcript_source,
                   visibility, min_age, int(likeness), actor.id, utcnow()))
        vault.audit(actor.id, "media.ingest", digest, {"file": src.name})
    return digest


def get(vault: Vault, media_id: str) -> sqlite3.Row:
    row = vault.conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        raise IdoError(f"unknown media: {media_id}")
    return row


def path_of(vault: Vault, row: sqlite3.Row) -> Path:
    return vault.media_dir / row["rel_path"]


def accessible(vault: Vault, viewer: Principal, kind: str | None = None) -> list[sqlite3.Row]:
    q, args = "SELECT * FROM media WHERE derived_from IS NULL", []
    if kind:
        q += " AND kind = ?"
        args.append(kind)
    out = []
    for r in vault.conn.execute(q + " ORDER BY recorded_at", args):
        if not auth.can_view(vault, viewer, "media", r):
            continue
        if viewer.role != "owner" and auth.media_modality(r["kind"]) not in viewer.modalities:
            continue
        out.append(r)
    return out


def verify_fixity(vault: Vault) -> list[str]:
    """Recompute every file's hash. Returns a list of problems (empty = ok)."""
    problems = []
    for r in vault.conn.execute("SELECT id, rel_path, derived_from FROM media"):
        p = vault.media_dir / r["rel_path"]
        if not p.exists():
            problems.append(f"missing: {r['rel_path']}")
        elif r["derived_from"] is None and sha256_file(p) != r["id"]:
            problems.append(f"corrupted: {r['rel_path']}")
    return problems


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def make_preservation_copy(vault: Vault, actor: Principal, media_id: str) -> str | None:
    """Create an open, lossless archival derivative (FLAC / FFV1-in-MKV).
    The original is untouched. Returns the derivative id or None."""
    auth.require_steward(vault, actor, "create preservation copies")
    row = get(vault, media_id)
    if row["kind"] not in ("audio", "video") or not ffmpeg_available():
        return None
    src = path_of(vault, row)
    target_ext = ".flac" if row["kind"] == "audio" else ".mkv"
    if src.suffix.lower() == target_ext:
        return None
    tmp = vault.path / f".tmp-{media_id}{target_ext}"
    args = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src)]
    args += ["-c:a", "flac"] if row["kind"] == "audio" else ["-c:v", "ffv1", "-level", "3", "-c:a", "flac"]
    subprocess.run(args + [str(tmp)], check=True)
    digest = sha256_file(tmp)
    rel = Path(digest[:2]) / f"{digest}{target_ext}"
    dest = vault.media_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(tmp, dest)
    with vault.tx() as c:
        c.execute("INSERT OR IGNORE INTO media(id, kind, original_filename, mime, bytes, rel_path,"
                  " recorded_at, description, authenticity, derived_from, visibility, min_age,"
                  " is_subject_likeness, added_by, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (digest, row["kind"], Path(row["original_filename"]).stem + target_ext,
                   "audio/flac" if row["kind"] == "audio" else "video/x-matroska",
                   dest.stat().st_size, rel.as_posix(), row["recorded_at"],
                   f"preservation copy of {row['original_filename']}", row["authenticity"],
                   media_id, row["visibility"], row["min_age"], row["is_subject_likeness"],
                   actor.id, utcnow()))
        vault.audit(actor.id, "media.preservation_copy", digest, {"of": media_id})
    return digest


def transcribe(vault: Vault, actor: Principal, media_id: str) -> str | None:
    """Machine transcription with a local Whisper install, if present.
    Stored as transcript_source='machine:<engine>' — never as the subject's
    own verified words."""
    auth.require_steward(vault, actor, "transcribe media")
    row = get(vault, media_id)
    if row["kind"] not in ("audio", "video"):
        return None
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        return None
    model = WhisperModel("small", device="cpu")
    segments, _ = model.transcribe(str(path_of(vault, row)))
    text = " ".join(s.text.strip() for s in segments)
    with vault.tx() as c:
        c.execute("UPDATE media SET transcript = ?, transcript_source = ? WHERE id = ?",
                  (text, "machine:faster-whisper-small", media_id))
        vault.audit(actor.id, "media.transcribe", media_id)
    return text
