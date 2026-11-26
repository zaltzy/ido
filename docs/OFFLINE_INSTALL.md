# Offline installation

IDO.OS's core needs only **Python 3.11 or newer**. It uses no third-party
packages.

## Run without installing

```bash
cd software            # inside an archive, or a source checkout
python3 -m ido.cli --vault ./vault status
python3 -m ido.family_cli --vault ./vault --as Noa talk
```

## Install

```bash
pip install --no-index --no-build-isolation -e .
```

## Optional components (all free, open source, local)

| Feature | Package | Offline install |
|---|---|---|
| Encrypted backup/restore | `cryptography` | `pip download cryptography -d wheels/` on a connected machine, then `pip install --no-index --find-links wheels/ cryptography` |
| Speech-to-text | `faster-whisper` | same method; the model files must be copied too |
| Interpretations | Ollama or llama.cpp server | install the runtime, copy a GGUF model, `ido config --backend ollama --model <name>` |
| Preservation copies | `ffmpeg` | system package |

Without `cryptography`, an encrypted backup can still be decrypted with
another AES-GCM implementation, following `docs/BACKUP_FORMAT.md`.

Without a language model, everything works in extractive mode: original
words, recordings and documented memories, with no generated
interpretation.

## Verify the installation

```bash
python3 -m pytest -q        # requires pytest
```
