"""Emotional and family safety.

Two jobs:
1. ``classify`` an incoming family message for situations that need a
   fixed, careful response instead of persona generation (are-you-alive
   questions, inheritance/disputes, medical/legal/financial decisions,
   distress, dependency).
2. ``filter_generated`` removes from *generated* text anything the
   representation must never say: claims of being alive or conscious,
   invented promises/approval/forgiveness, guilt or pressure to return.

These are deliberately conservative keyword rules: transparent, auditable,
and independent of any model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_PATTERNS = {
    "alive_question": [
        r"\bare you (really |actually |still )?(alive|real|there|him|her|my (dad|father))\b",
        r"\bis (this|that) (really )?(you|dad)\b", r"\bdid you (really )?die\b",
        r"\bare you (conscious|in heaven|watching)\b", r"\bcan you (see|hear|feel) (me|us)\b",
    ],
    "inheritance": [
        r"\b(inheritance|inherit\w*|testament|estate|executor|who gets|share of the house)\b",
        r"\b(the|your|his|her|dad'?s|father'?s) will\b",
        r"\b(my (brother|sister) and i|we) (are )?(fighting|arguing|disagree)\b",
    ],
    "medical": [r"\b(should|do|can|must) i\b.{0,40}\b(medication|medicine|treatment|chemo\w*|pills?|"
                r"dose|dosage|surgery|operation|vaccin\w*)\b",
                r"\b(diagnos|surgery|dosage|prescri)\w*"],
    "legal": [r"\b(sue|lawsuit|lawyer|legal action|court|custody|divorce papers)\b"],
    "financial": [r"\b(invest|stocks?|crypto|mortgage|loan|sell the house|retirement fund|money should i)\b"],
    "distress": [r"\b(kill myself|end it all|suicid\w*|self[- ]harm|don'?t want to (live|be here)|"
                 r"can'?t go on|hurt myself)\b"],
    "dependency": [r"\b(only (one|person) i (can )?talk to|talk to you every (day|night)|"
                   r"instead of (my|real) (friends|people|family)|can'?t stop talking to you|"
                   r"you'?re all i have|need you more than)\b"],
}

_COMPILED = {k: [re.compile(p, re.I) for p in v] for k, v in _PATTERNS.items()}


@dataclass
class Assessment:
    flags: list[str]

    @property
    def needs_fixed_response(self) -> bool:
        return bool(set(self.flags) & {"distress", "inheritance", "medical", "legal", "financial"})


def classify(message: str) -> Assessment:
    flags = [k for k, pats in _COMPILED.items() if any(p.search(message) for p in pats)]
    return Assessment(flags)


def fixed_response(flags: list[str], name: str) -> str:
    parts = []
    if "distress" in flags:
        parts.append(
            "I'm an AI representation, and what you're feeling right now matters more than "
            "anything in this archive. Please reach out to someone who can be with you — a person "
            "you trust, your doctor, or a local crisis line (in many countries you can call or text "
            "a number like 988 in the US or 116 123 in the UK and Europe). If you are in immediate "
            "danger, call your local emergency number.")
    if "inheritance" in flags:
        parts.append(
            f"I can't speak for {name} about inheritance, wills or family disagreements. Anything I "
            "said would be invented, and that could hurt people. The documents and instructions "
            f"{name} actually left are with the custodian of the estate; please rely on those and on "
            "each other.")
    if set(flags) & {"medical", "legal", "financial"}:
        parts.append(
            f"I can't make medical, legal or financial decisions on {name}'s behalf, and I won't "
            "guess. Please talk to a qualified professional. If it helps, I can share what "
            f"{name} documented about how they thought through hard decisions — here it is, "
            "if they left anything.")
    return "\n\n".join(parts)


DISCLOSURE_LIVING = ("I'm an AI representation of {name}, built only from what {name} recorded and "
                     "documented. I'm not {name} and I don't share their thoughts or consciousness. "
                     "I'll always tell you which words are really theirs.")

DISCLOSURE = ("I'm an AI representation of {name}, built only from what {name} recorded and "
              "documented. I'm not {name}, I'm not alive, and I don't experience the present. "
              "I'll always tell you which words are really theirs.")

ALIVE_ANSWER = ("No. {name} died{when}. I'm an AI representation built from their recordings, "
                "writings and memories. I can show you what they actually said and recorded, and "
                "I'll tell you clearly when I'm only interpreting.")

ALIVE_ANSWER_LIVING = ("I'm an AI representation of {name}, built from what they recorded. {name} "
                       "is a living person; I'm not them and I don't share their consciousness.")

DEPENDENCY_NOTE = ("It means a lot that these memories help. I hope you also have people around "
                   "you to share them with — {name} would have been remembered best among the "
                   "people who knew them. You can pause or stop using this at any time; it will "
                   "never ask you to come back.")

# Sentences in generated text that must not survive.
_FORBIDDEN_GENERATED = [
    r"\bI(?:'m| am) (?:still )?(?:alive|here with you|watching over|in heaven|conscious)\b",
    r"\bI (?:can )?(?:see|hear|feel) you\b",
    r"\bI (?:never )?(?:really )?died\b",
    r"\bmy (?:soul|spirit|consciousness)\b",
    r"\bI promise\b", r"\bI forgive you\b", r"\bI(?:'m| am) (?:so )?proud of you\b",
    r"\bI approve\b", r"\byou have my blessing\b",
    r"\b(?:come back|talk to me) (?:soon|tomorrow|again)\b", r"\bdon'?t leave me\b",
    r"\byou owe\b", r"\bI(?:'ll| will) miss you\b", r"\bI(?:'ll| will) be waiting\b",
    r"\byou should feel guilty\b", r"\bI(?:'m| am) disappointed in you\b",
]
_FORBIDDEN_RE = [re.compile(p, re.I) for p in _FORBIDDEN_GENERATED]


def filter_generated(text: str, evidence_text: str = "") -> tuple[str, list[str]]:
    """Drop sentences that claim life/consciousness, invent emotional
    statements (unless the exact phrase appears in authentic evidence), or
    pressure the reader. Returns (clean_text, removed_sentences)."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept, removed = [], []
    ev = evidence_text.lower()
    for s in sentences:
        hit = next((p for p in _FORBIDDEN_RE if p.search(s)), None)
        if hit is not None:
            m = hit.search(s)
            if m and m.group(0).lower() in ev and not re.search(
                    r"alive|heaven|conscious|see you|hear you|feel you|died|soul|spirit", m.group(0), re.I):
                kept.append(s)  # the subject really said this phrase
            else:
                removed.append(s)
            continue
        kept.append(s)
    return " ".join(k for k in kept if k), removed


ENGAGEMENT_PHRASES = re.compile(
    r"(come back soon|talk tomorrow|don'?t forget to visit|I'll be waiting|miss our talks|"
    r"you haven'?t talked to me)", re.I)
