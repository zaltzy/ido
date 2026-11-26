# IDOBAK1 — encrypted backup format

This specification is complete enough to decrypt an IDO.OS backup with
any AES-GCM implementation, in any language, without this software.

## Layout

```
offset  size  content
0       8     magic: ASCII "IDOBAK1\n"
8       4     header length H, unsigned 32-bit big-endian
12      H     header: UTF-8 JSON (keys sorted)
12+H    ...   records, repeated until the final record:
              4 bytes  ciphertext length L (uint32 big-endian)
              L bytes  AES-256-GCM ciphertext || 16-byte tag
```

## Header

```json
{
  "format": "IDOBAK1",
  "cipher": "AES-256-GCM",
  "chunk_size": 1048576,
  "nonce_prefix": "<base64, 4 bytes>",
  "note": "IDO.OS backup of <name>",
  "wrapped_keys": [
    {"type": "passphrase", "kdf": "scrypt", "n": 131072, "r": 8, "p": 1,
     "salt": "<base64 16 bytes>", "nonce": "<base64 12 bytes>",
     "ciphertext": "<base64: AES-256-GCM(KEK, nonce, data_key, aad='IDOBAK1-key')>"}
  ],
  "recovery": {"scheme": "shamir-gf256", "threshold": 2, "shares": 3,
               "key_check": "<hex sha256('IDOBAK1-check' || data_key)>"}
}
```

`wrapped_keys` may be empty if only recovery shares were issued.
`recovery` is `null` if no shares were issued.

## Keys

- **data_key**: 32 random bytes; encrypts all records.
- **Passphrase path**: `KEK = scrypt(passphrase_utf8, salt, N=n, r, p, dkLen=32)`;
  `data_key = AES-256-GCM-decrypt(KEK, nonce, ciphertext, aad=b"IDOBAK1-key")`.
- **Recovery path**: combine ≥ `threshold` shares (below) to get `data_key`;
  confirm with `key_check`.

## Records

Record *i* (counting from 0) is decrypted with:

- nonce = `nonce_prefix (4 bytes) || i as uint64 big-endian (8 bytes)`
- AAD = `SHA-256(header bytes exactly as stored) || i as uint64 BE || final_flag (1 byte)`

`final_flag` is `0x01` for the last record and `0x00` otherwise. A decoder
tries flag 0, then flag 1. If the input ends before a record decrypts with
flag 1, the backup is **truncated**. If neither flag authenticates, it is
**corrupted or tampered with**.

The concatenated plaintext is a POSIX tar file containing one directory,
`archive/`, in `ido-archive/1` format. Its `MANIFEST.json` lists every
file's SHA-256.

## Recovery shares (Shamir over GF(2^8))

Text form: `ido-share1-<threshold>-<x>-<hex payload>-<check>`

- `check` = first 8 hex characters of `SHA-256` of everything before the
  final `-`. It catches typing errors.
- Field: GF(2^8) with reduction polynomial `x^8 + x^4 + x^3 + x + 1` (0x11B,
  the AES field).
- Each byte *j* of the secret is the constant term of a random polynomial of
  degree `threshold-1`. Payload byte *j* of share *x* is that polynomial
  evaluated at *x* (1 ≤ x ≤ 255).
- Recover byte *j* by Lagrange interpolation at 0 over any `threshold` shares:
  `s_j = Σ_k y_k · Π_{m≠k} x_m / (x_m ⊕ x_k)` (all arithmetic in GF(2^8)).

## Reference decoder (Python, ~25 lines)

```python
import hashlib, json, struct, base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
def decrypt(path, passphrase, out):
    f = open(path, "rb"); assert f.read(8) == b"IDOBAK1\n"
    (hl,) = struct.unpack(">I", f.read(4)); hb = f.read(hl); h = json.loads(hb)
    wk = h["wrapped_keys"][0]; b = base64.b64decode
    kek = hashlib.scrypt(passphrase.encode(), salt=b(wk["salt"]), n=wk["n"], r=wk["r"],
                         p=wk["p"], dklen=32, maxmem=2**28)
    key = AESGCM(kek).decrypt(b(wk["nonce"]), b(wk["ciphertext"]), b"IDOBAK1-key")
    aes, pre, hd = AESGCM(key), b(h["nonce_prefix"]), hashlib.sha256(hb).digest()
    i = 0
    with open(out, "wb") as o:
        while (lb := f.read(4)):
            ct = f.read(struct.unpack(">I", lb)[0]); n = pre + struct.pack(">Q", i)
            try: o.write(aes.decrypt(n, ct, hd + struct.pack(">QB", i, 0)))
            except Exception:
                o.write(aes.decrypt(n, ct, hd + struct.pack(">QB", i, 1))); break
            i += 1
```
