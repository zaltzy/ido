"""Encryption and custodian key recovery.

Backup encryption: AES-256-GCM in independently authenticated chunks
(format IDOBAK1, specified byte-for-byte in docs/BACKUP_FORMAT.md so it can
be decrypted with any AES-GCM implementation in any language).

Key recovery: Shamir secret sharing over GF(2^8) (the same field as AES,
reduction polynomial x^8+x^4+x^3+x+1). The 32-byte backup data key is
split into N shares; any K of them recover it. Pure Python, documented,
no dependencies.

Requires the free, open-source ``cryptography`` package for AES-GCM.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import struct
from pathlib import Path
from typing import BinaryIO

MAGIC = b"IDOBAK1\n"
CHUNK = 1 << 20  # 1 MiB plaintext chunks


class CryptoUnavailable(RuntimeError):
    pass


def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise CryptoUnavailable("install the 'cryptography' package for encrypted backups") from exc
    return AESGCM(key)


# ---------------------------------------------------------------------- GF(256) Shamir
def _gf_mul(a: int, b: int) -> int:
    p = 0
    while b:
        if b & 1:
            p ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11B
        b >>= 1
    return p


def _gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError
    # a^254 = a^-1 in GF(256)
    r, e = 1, 254
    while e:
        if e & 1:
            r = _gf_mul(r, a)
        a = _gf_mul(a, a)
        e >>= 1
    return r


def split_secret(secret: bytes, threshold: int, shares: int) -> list[str]:
    """Split ``secret`` into ``shares`` text shares; any ``threshold`` recover it.
    Share text: ido-share1-<threshold>-<x>-<hex payload>-<checksum8>"""
    if not 2 <= threshold <= shares <= 255:
        raise ValueError("need 2 <= threshold <= shares <= 255")
    coeffs = [[b] + [secrets.randbelow(256) for _ in range(threshold - 1)] for b in secret]
    out = []
    for x in range(1, shares + 1):
        ys = bytearray()
        for poly in coeffs:
            y, xp = 0, 1
            for c in poly:
                y ^= _gf_mul(c, xp)
                xp = _gf_mul(xp, x)
            ys.append(y)
        body = f"ido-share1-{threshold}-{x}-{ys.hex()}"
        out.append(f"{body}-{hashlib.sha256(body.encode()).hexdigest()[:8]}")
    return out


def combine_shares(share_texts: list[str]) -> bytes:
    pts: dict[int, bytes] = {}
    threshold = None
    for s in share_texts:
        s = s.strip()
        body, _, check = s.rpartition("-")
        if hashlib.sha256(body.encode()).hexdigest()[:8] != check:
            raise ValueError("a recovery share is damaged or mistyped")
        parts = body.split("-")
        if parts[:2] != ["ido", "share1"]:
            raise ValueError("not an IDO recovery share")
        t, x, payload = int(parts[2]), int(parts[3]), bytes.fromhex(parts[4])
        threshold = threshold or t
        pts[x] = payload
    if threshold is None or len(pts) < threshold:
        raise ValueError(f"need at least {threshold} different shares")
    xs = list(pts)[:threshold]
    n = len(pts[xs[0]])
    secret = bytearray()
    for i in range(n):
        acc = 0
        for j, xj in enumerate(xs):
            num, den = 1, 1
            for m, xm in enumerate(xs):
                if m != j:
                    num = _gf_mul(num, xm)
                    den = _gf_mul(den, xm ^ xj)
            acc ^= _gf_mul(pts[xj][i], _gf_mul(num, _gf_inv(den)))
        secret.append(acc)
    return bytes(secret)


# ---------------------------------------------------------------------- key wrapping
def _kek(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(passphrase.encode(), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=2 ** 28)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s)


# ---------------------------------------------------------------------- stream format
def encrypt_file(src: Path, dest: Path, passphrase: str | None, threshold: int = 0,
                 n_shares: int = 0, note: str = "") -> list[str]:
    """Encrypt ``src`` to ``dest``. Returns recovery shares (possibly empty)."""
    if not passphrase and not n_shares:
        raise ValueError("a passphrase or recovery shares are required")
    data_key = secrets.token_bytes(32)
    header: dict = {"format": "IDOBAK1", "cipher": "AES-256-GCM", "chunk_size": CHUNK,
                    "nonce_prefix": _b64(secrets.token_bytes(4)), "wrapped_keys": [],
                    "note": note, "recovery": None}
    if passphrase:
        salt, n, r, p = secrets.token_bytes(16), 2 ** 17, 8, 1
        nonce = secrets.token_bytes(12)
        wrapped = _aesgcm(_kek(passphrase, salt, n, r, p)).encrypt(nonce, data_key, b"IDOBAK1-key")
        header["wrapped_keys"].append({"type": "passphrase", "kdf": "scrypt", "n": n, "r": r, "p": p,
                                       "salt": _b64(salt), "nonce": _b64(nonce),
                                       "ciphertext": _b64(wrapped)})
    shares: list[str] = []
    if n_shares:
        shares = split_secret(data_key, threshold, n_shares)
        header["recovery"] = {"scheme": "shamir-gf256", "threshold": threshold, "shares": n_shares,
                              "key_check": hashlib.sha256(b"IDOBAK1-check" + data_key).hexdigest()}
    hbytes = json.dumps(header, sort_keys=True).encode()
    hdigest = hashlib.sha256(hbytes).digest()
    aes = _aesgcm(data_key)
    prefix = _unb64(header["nonce_prefix"])
    size = src.stat().st_size
    with open(src, "rb") as fin, open(dest, "wb") as fout:
        fout.write(MAGIC)
        fout.write(struct.pack(">I", len(hbytes)))
        fout.write(hbytes)
        counter, done = 0, 0
        while True:
            chunk = fin.read(CHUNK)
            done += len(chunk)
            final = done >= size
            aad = hdigest + struct.pack(">QB", counter, int(final))
            ct = aes.encrypt(prefix + struct.pack(">Q", counter), chunk, aad)
            fout.write(struct.pack(">I", len(ct)))
            fout.write(ct)
            counter += 1
            if final:
                break
    return shares


def _read_header(f: BinaryIO) -> tuple[dict, bytes]:
    if f.read(len(MAGIC)) != MAGIC:
        raise ValueError("not an IDO backup (IDOBAK1)")
    (hl,) = struct.unpack(">I", f.read(4))
    hbytes = f.read(hl)
    return json.loads(hbytes), hbytes


def read_header(path: Path) -> dict:
    with open(path, "rb") as f:
        return _read_header(f)[0]


def decrypt_file(src: Path, dest: Path, passphrase: str | None = None,
                 shares: list[str] | None = None) -> None:
    with open(src, "rb") as fin:
        header, hbytes = _read_header(fin)
        data_key = None
        if passphrase:
            for wk in header["wrapped_keys"]:
                if wk["type"] == "passphrase":
                    kek = _kek(passphrase, _unb64(wk["salt"]), wk["n"], wk["r"], wk["p"])
                    try:
                        data_key = _aesgcm(kek).decrypt(_unb64(wk["nonce"]), _unb64(wk["ciphertext"]),
                                                        b"IDOBAK1-key")
                    except Exception:
                        raise ValueError("wrong passphrase") from None
        elif shares:
            data_key = combine_shares(shares)
            rec = header.get("recovery") or {}
            if hashlib.sha256(b"IDOBAK1-check" + data_key).hexdigest() != rec.get("key_check"):
                raise ValueError("these recovery shares do not belong to this backup")
        if data_key is None:
            raise ValueError("a passphrase or recovery shares are required")
        aes = _aesgcm(data_key)
        prefix = _unb64(header["nonce_prefix"])
        hdigest = hashlib.sha256(hbytes).digest()
        counter, saw_final = 0, False
        with open(dest, "wb") as fout:
            while True:
                lb = fin.read(4)
                if not lb:
                    break
                (cl,) = struct.unpack(">I", lb)
                ct = fin.read(cl)
                nonce = prefix + struct.pack(">Q", counter)
                try:
                    pt = aes.decrypt(nonce, ct, hdigest + struct.pack(">QB", counter, 0))
                except Exception:
                    try:
                        pt = aes.decrypt(nonce, ct, hdigest + struct.pack(">QB", counter, 1))
                        saw_final = True
                    except Exception:
                        raise ValueError("backup is corrupted or was tampered with") from None
                fout.write(pt)
                counter += 1
                if saw_final:
                    break
        if not saw_final:
            raise ValueError("backup is truncated")
