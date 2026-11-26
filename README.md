# IDO.OS — Human Legacy and Digital Continuity

IDO.OS is a lifelong, local-first, evidence-grounded digital representation
of one human being. It preserves personality, voice, memories, values,
humor, relationships, imperfections and the way they made decisions, so
their children and future generations can talk with an authentic
representation of them after they are gone.

It preserves **who someone was, not merely what they knew**. It is not
digital immortality: it always says it is an AI representation, never the
person, and always shows which words are really theirs.

- **Zero cost, local, private.** Pure Python standard library core. No cloud,
  no accounts, no telemetry. Optional extras are free and open source.
- **Built for 100 years.** SQLite, JSON Lines, Markdown, original media,
  a documented schema and backup format, and a persona definition that any
  future model can use.
- **Two lifecycles.** *Living mode* learns from you, interviews you, and
  keeps versioned snapshots of who you are. *Legacy mode* is activated only
  by custodians you designate, with evidence, confirmation and a waiting
  period. It freezes your identity and opens a gentle family experience.

## Quick start

```bash
pip install -e ".[backup]"          # or run with python3 -m ido.cli
ido init --name "Your Name" --birth 1980-03-14 --preferred "Your Name" --language he   # or en
ido person add Noa --relation child --birth 2005-09-10 --child
ido interview                       # the lifelong biographer asks; you tell stories
ido journal "Today Noa beat me at chess, fair and square."
ido trait add phrase "Yalla, let's not make a drama out of it."
ido coverage                        # what is documented, and what isn't yet
ido snapshot take                   # freeze who you are today
ido principal add Noa --person Noa --birth 2005-09-10
ido capsule create --to Noa --occasion wedding --release event \
    --event "Noa's wedding" --title "For your wedding day" --body "..."
ido principal add Maya --birth 1982-06-01
ido estate designate Maya           # your custodian
ido backup ~/ido.idobak --shares 3 --threshold 2
```

Family members use a separate, simple interface:

```bash
ido-family --as Noa talk
ido-family --as Noa talk --then "age 40"   # the documented you at 40
```

**Already documented online?** Import WhatsApp chats, Facebook, Instagram,
X, ChatGPT/Claude conversations and notes: see [docs/IMPORTING.md](docs/IMPORTING.md).

**On an iPhone or any phone:** run `ido serve --lan` on a home computer and
open the printed address in Safari. See [docs/IPHONE.md](docs/IPHONE.md).

Optional local model for interpretations (works fully without one):

```bash
ido config --backend ollama --model llama3.1
```

## Documentation

- [CLAUDE.md](CLAUDE.md) — non-negotiable requirements and conventions
- [ARCHITECTURE.md](ARCHITECTURE.md) — how it works
- [ROADMAP.md](ROADMAP.md) — milestones and status
- [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) — requirement → test map
- [docs/STEWARDSHIP.md](docs/STEWARDSHIP.md) — custodians, activation, backups
- [docs/BACKUP_FORMAT.md](docs/BACKUP_FORMAT.md) — IDOBAK1 byte format
- [docs/PERSONA_SPEC.md](docs/PERSONA_SPEC.md) — portable persona definition
- [docs/IMPORTING.md](docs/IMPORTING.md) — import WhatsApp, social media, AI chats
- [docs/IPHONE.md](docs/IPHONE.md) — use it from an iPhone
- [docs/OFFLINE_INSTALL.md](docs/OFFLINE_INSTALL.md) — install with no internet

## Tests

```bash
python3 -m pytest -q
```

The suite is the acceptance specification. It runs offline with no model.
