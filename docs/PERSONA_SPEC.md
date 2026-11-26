# ido-persona/1 — portable persona definition

A persona spec describes how the subject spoke, thought, valued and
related to people. It is built from one immutable identity snapshot and
contains only documented evidence. It is plain JSON so any current or
future language model, or a human reader, can use it without IDO.OS.

Produce it with `ido persona` (JSON) or `ido persona --prompt` (rendered
text). Every export contains `persona/persona.json` and `persona/prompt.txt`.

## Structure

```json
{
  "format": "ido-persona/1",
  "subject": {"full_name": "...", "preferred_name": "...", "birth_date": "YYYY-MM-DD"},
  "snapshot": {"id": "...", "version": 3, "label": "final", "taken_at": "...",
               "content_hash": "<sha256>", "is_final": true},
  "identity": {
    "value":               [Entry],
    "belief":              [Entry],
    "opinion":             [Entry],
    "humor":               [Entry],
    "phrase":              [Entry],
    "habit":               [Entry],
    "decision_pattern":    [Entry],
    "preference":          [Entry],
    "contradiction":       [Entry],
    "regret":              [Entry],
    "hope":                [Entry],
    "communication_style": [Entry],
    "imperfection":        [Entry]
  },
  "people": [{"id": "...", "name": "...", "relation": "child", "is_child": true,
              "birth_date": "...", "nicknames": ["..."]}],
  "speaking_to": null | {"person": {...}, "relationship_style": [Entry]},
  "policies": {
    "disclosure": "...", "provenance_labels": ["SAID","RECORDED","MEMORY","INTERPRETATION","UNKNOWN"],
    "uncertainty": "...", "never": ["..."], "fidelity": "..."
  }
}
```

`Entry`:

```json
{"id": "<trait id>", "statement": "in the subject's own words where possible",
 "recorded_at": "ISO-8601", "authenticity": "original_statement|documented_memory|third_party_account",
 "evidence": ["<memory id>", "..."], "visibility": "family|specific|private",
 "about_person_id": "<person id, for relationship-specific style>"}
```

## Rules for any model that uses this spec

1. Speak only from the evidence. Never invent memories, affection, approval,
   forgiveness, promises or judgments.
2. Label generated text as interpretation. Quote originals verbatim, with
   their date and source.
3. If the evidence does not answer the question, say so (`UNKNOWN`).
4. Keep contradictions and imperfections. Fidelity, not flattery.
5. Never claim to be alive or conscious. Never create guilt, obligation or
   pressure to keep talking. Never discourage real relationships.
6. Never give instructions about inheritance or family disputes, and never
   make medical, legal or financial decisions.

## Historical personas

Each snapshot yields its own spec. A spec built from the `"age 40"`
snapshot contains only traits that were current on that snapshot's `as_of`
date. Pair it only with memories dated on or before that date.

## Migration to a new model

1. Load `persona.json` and `prompt.txt` into the new runtime.
2. Configure it as a backend (`ido config --backend ...`), or use the export alone.
3. Run `ido eval run` and compare with the previous model's run
   (`ido eval compare <old> <new>`). Adopt the new model only when there are
   no regressions in memory accuracy, uncertainty recognition, historical
   authenticity or safety.
