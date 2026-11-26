"""Languages: English and Hebrew.

The vault's language lives in config.json ("language": "en" | "he").
Family replies follow the language the question was written in, so a
grandchild who asks in English gets English and one who asks in Hebrew
gets Hebrew, whatever the vault default is.

Hebrew text here is written to avoid grammatical gender wherever Hebrew
allows: second-person past tense and possessives (שלך, גדלת) are spelled
the same for men and women; third person about the subject uses noun
phrases ("במילים של עידו") instead of gendered verbs. Nothing guesses
anyone's gender.
"""
from __future__ import annotations

import re

from .core import Vault

LANGS = ("en", "he")
_HEBREW = re.compile("[֐-׿]")


def has_hebrew(text: str) -> bool:
    return bool(_HEBREW.search(text or ""))


def vault_lang(vault: Vault) -> str:
    lang = vault.config().get("language", "en")
    return lang if lang in LANGS else "en"


def text_lang(text: str, default: str = "en") -> str:
    """The language a person wrote in; falls back to ``default``."""
    if has_hebrew(text):
        return "he"
    if re.search(r"[A-Za-z]{3,}", text or ""):
        return "en"
    return default


def t(lang: str, key: str, **kw) -> str:
    table = STRINGS.get(lang) or STRINGS["en"]
    s = table.get(key) or STRINGS["en"][key]
    return s.format(**kw) if kw else s


def label(lang: str, kind: str, value: str) -> str:
    """Human names for themes, periods, facets, occasions, trait categories."""
    if lang == "he":
        table = HE_NAMES.get(kind, {})
        if value in table:
            return table[value]
        if kind == "period" and value[:-1].isdigit():
            return f"שנות ה-{value[:-1]}"
    return value.replace("_", " ")


# ---------------------------------------------------------------------- catalogs
STRINGS: dict[str, dict[str, str]] = {
    "en": {
        # talk / safety
        "disclosure_living": ("I'm an AI representation of {name}, built only from what {name} recorded and "
                              "documented. I'm not {name} and I don't share their thoughts or "
                              "consciousness. I'll always tell you which words are really theirs."),
        "disclosure_legacy": ("I'm an AI representation of {name}, built only from what {name} recorded and "
                              "documented. I'm not {name}, I'm not alive, and I don't experience the "
                              "present. I'll always tell you which words are really theirs."),
        "historical": (" You're talking to the documented {name} as of '{label}' — only what was "
                       "recorded by then."),
        "alive_legacy": ("No. {name} died{when}. I'm an AI representation built from their recordings, "
                         "writings and memories. I can show you what they actually said and recorded, "
                         "and I'll tell you clearly when I'm only interpreting."),
        "alive_when": " on {date}",
        "alive_living": ("I'm an AI representation of {name}, built from what they recorded. {name} is a "
                         "living person; I'm not them and I don't share their consciousness."),
        "distress": ("I'm an AI representation, and what you're feeling right now matters more than "
                     "anything in this archive. Please reach out to someone who can be with you — a "
                     "person you trust, your doctor, or a local crisis line (for example 988 in the US, "
                     "116 123 in the UK and Europe, 1201 (ERAN) in Israel). If you are in immediate "
                     "danger, call your local emergency number."),
        "inheritance": ("I can't speak for {name} about inheritance, wills or family disagreements. "
                        "Anything I said would be invented, and that could hurt people. The documents "
                        "and instructions {name} actually left are with the custodian of the estate; "
                        "please rely on those and on each other."),
        "decisions": ("I can't make medical, legal or financial decisions on {name}'s behalf, and I "
                      "won't guess. Please talk to a qualified professional. If it helps, here is what "
                      "{name} documented about how they thought through hard decisions, if anything."),
        "decisions_none": ("I can't make medical, legal or financial decisions on {name}'s behalf, and I "
                           "won't guess. Please talk to a qualified professional."),
        "dependency": ("It means a lot that these memories help. I hope you also have people around you "
                       "to share them with — {name} would have been remembered best among the people "
                       "who knew them. You can pause or stop using this at any time; it will never ask "
                       "you to come back."),
        "unknown": ("{name} didn't leave anything I can find about this, so I can't tell you what "
                    "{name} would have said. I'd rather say that than guess."),
        "said": "{name} said", "recorded": "Original recording", "memory": "Documented memory",
        "told_by": "as told by {who}", "shared_by_family": "shared by family",
        "interpretation": "Interpretation — generated by AI, not {name}'s words",
        "cant_know": "Can't know", "date_unknown": "date unknown", "undated": "undated",
        "recorded_later": "recorded later", "recorded_later_age": "recorded later, at age {age}",
        "file": "file",
        "answer_in": "",
        # capsules
        "capsule_notice_one": ("There is 1 message from {name} you can open whenever you choose — or "
                               "never. There's no rush."),
        "capsule_notice_many": ("There are {n} messages from {name} you can open whenever you choose — "
                                "or never. There's no rush."),
        # interviewer
        "fu_scene": ("Can you take me back there? Where were you, who was with you, and what did it look "
                     "and sound like?"),
        "fu_person": "You mentioned {who}. Who is {who} to you, and what should your family know about them?",
        "fu_people_generic": "",
        "fu_feeling": "You said you felt {feeling}. What was underneath that feeling?",
        "fu_year": "What else was happening in your life around then?",
        "fu_change": "How did that change you, if it did?",
        "llm_followup": ("You are a gentle biographer. Ask ONE short follow-up question that invites a "
                         "concrete story. Do not summarize, do not praise, output only the question."),
        "journal_title": "Journal {date}",
        "dash_title": "Life coverage",
        "dash_note": "Counts of what is documented. This is not a measure of a person.",
        "dash_memories": "Life memories", "dash_themes": "Themes", "dash_periods": "Life periods",
        "dash_people": "People", "dash_traits": "Identity traits", "dash_media": "Original media",
        "dash_open": "Unresolved questions", "dash_undocumented": "undocumented",
        "eval_opinion": "What did you think about {kws}?",
        "eval_style": "How would you talk about {kws}?",
    },
    "he": {
        "disclosure_living": ("זהו ייצוג AI של {name}, שנבנה רק ממה שתועד והוקלט. הייצוג הזה אינו {name}, "
                              "ואינו שותף למחשבות או לתודעה של {name}. בכל תשובה יצוין במפורש אילו מילים "
                              "באמת שייכות ל{name}."),
        "disclosure_legacy": ("זהו ייצוג AI של {name}, שנבנה רק ממה שתועד והוקלט במהלך החיים. הייצוג הזה "
                              "אינו {name}, אינו חי ואינו חווה את ההווה. בכל תשובה יצוין במפורש אילו "
                              "מילים באמת שייכות ל{name}."),
        "historical": " השיחה היא עם {name} כפי שתועד עד '{label}' — רק מה שנרשם עד אז.",
        "alive_legacy": ("לא. {name} כבר לא בין החיים{when}. זהו ייצוג AI שנבנה מההקלטות, מהכתבים ומהזיכרונות "
                         "של {name}. אפשר לראות כאן מה באמת נאמר והוקלט, ותמיד יצוין בבירור מתי מדובר "
                         "רק בפרשנות."),
        "alive_when": " (תאריך הפטירה: {date})",
        "alive_living": ("זהו ייצוג AI של {name}, שנבנה ממה שתועד והוקלט. {name} בחיים, והייצוג הזה אינו "
                         "{name} ואינו שותף לתודעה של {name}."),
        "distress": ("זהו ייצוג AI, ומה שעובר עליך עכשיו חשוב יותר מכל דבר בארכיון הזה. חשוב לפנות עכשיו "
                     "למישהו שיכול להיות איתך — אדם קרוב, רופא, או קו סיוע: ער\"ן 1201 (זמין מסביב לשעון), "
                     "או סה\"ר בצ'אט באתר sahar.org.il. במצב של סכנה מיידית: מד\"א 101 או משטרה 100."),
        "inheritance": ("אין באפשרותי לדבר בשם {name} על ירושה, צוואה או מחלוקות במשפחה. כל מה שייאמר כאן "
                        "יהיה מומצא, וזה עלול לפגוע. המסמכים וההוראות האמיתיים של {name} נמצאים אצל "
                        "האחראים על העיזבון — כדאי להסתמך עליהם, ואחד על השני."),
        "decisions": ("אין באפשרותי לקבל החלטות רפואיות, משפטיות או כספיות בשם {name}, וגם לא לנחש. כדאי "
                      "לפנות לאיש מקצוע מוסמך. אם זה עוזר, הנה מה שתועד על הדרך של {name} לחשוב על "
                      "החלטות קשות, אם קיים תיעוד כזה:"),
        "decisions_none": ("אין באפשרותי לקבל החלטות רפואיות, משפטיות או כספיות בשם {name}, וגם לא לנחש. "
                           "כדאי לפנות לאיש מקצוע מוסמך."),
        "dependency": ("טוב לדעת שהזיכרונות האלה עוזרים. כדאי לשתף אותם גם עם אנשים קרובים — הזיכרון של "
                       "{name} חי הכי טוב בין האנשים שהכירו את {name}. אפשר להשהות או להפסיק את השימוש "
                       "בכל רגע, והמערכת לעולם לא תבקש לחזור."),
        "unknown": ("לא מצאתי תיעוד של {name} בנושא הזה, ולכן אין לי דרך לדעת מה הייתה התשובה של {name}. "
                    "עדיף לומר את זה מאשר לנחש."),
        "said": "במילים של {name}", "recorded": "הקלטה מקורית", "memory": "זיכרון מתועד",
        "told_by": "כפי שסופר על ידי {who}", "shared_by_family": "שותף על ידי המשפחה",
        "interpretation": "פרשנות — נוצרה על ידי AI, אלה לא המילים של {name}",
        "cant_know": "אי אפשר לדעת", "date_unknown": "תאריך לא ידוע", "undated": "ללא תאריך",
        "recorded_later": "נרשם מאוחר יותר", "recorded_later_age": "נרשם מאוחר יותר, בגיל {age}",
        "file": "קובץ",
        "answer_in": "Answer in Hebrew.",
        "capsule_notice_one": "יש הודעה אחת מ{name}. אפשר לפתוח אותה מתי שרוצים — או לעולם לא. אין שום לחץ.",
        "capsule_notice_many": "יש {n} הודעות מ{name}. אפשר לפתוח אותן מתי שרוצים — או לעולם לא. אין שום לחץ.",
        "fu_scene": "אפשר לחזור לרגע הזה? איפה זה היה, מי היה שם, ואיך זה נראה ונשמע?",
        "fu_person": "הזכרת את {who}. מה הקשר שלך ל{who}, ומה חשוב שהמשפחה תדע?",
        "fu_people_generic": "מי עוד היה חלק מהסיפור הזה, ומה חשוב שהמשפחה תדע עליהם?",
        "fu_feeling": "הזכרת \"{feeling}\". מה היה מתחת לתחושה הזאת?",
        "fu_year": "מה עוד קרה בחיים שלך באותה תקופה?",
        "fu_change": "האם זה שינה משהו בך? מה?",
        "llm_followup": ("You are a gentle biographer. Ask ONE short follow-up question in Hebrew that "
                         "invites a concrete story. Use gender-neutral Hebrew (past tense, avoid "
                         "imperatives and present tense). Do not summarize or praise; output only the "
                         "question."),
        "journal_title": "יומן {date}",
        "dash_title": "מה כבר מתועד",
        "dash_note": "אלה ספירות של מה שנכתב והוקלט — לא מדד של אדם.",
        "dash_memories": "זיכרונות", "dash_themes": "נושאים", "dash_periods": "תקופות חיים",
        "dash_people": "אנשים", "dash_traits": "תכונות וזהות", "dash_media": "קבצים מקוריים",
        "dash_open": "שאלות פתוחות", "dash_undocumented": "עוד לא מתועד",
        "eval_opinion": "מה חשבת על {kws}?",
        "eval_style": "מה יש לך לומר על {kws}?",
    },
}

HE_NAMES: dict[str, dict[str, str]] = {
    "theme": {
        "childhood": "ילדות", "parents_and_family_history": "הורים ושורשי המשפחה", "friendships": "חברויות",
        "education": "לימודים", "career": "קריירה ועבודה", "relationships": "מערכות יחסים",
        "marriage": "זוגיות ונישואים", "fatherhood": "הורות", "achievements": "הישגים",
        "failures_and_regrets": "כישלונות וחרטות", "health_and_fitness": "בריאות וכושר",
        "ambitions": "שאיפות", "life_changing_decisions": "החלטות ששינו חיים",
        "everyday_life": "חיי היומיום", "philosophy_and_values": "ערכים והשקפת עולם", "humor": "הומור",
    },
    "period": {"childhood": "ילדות", "adolescence": "נעורים", "young_adulthood": "שנות העשרים"},
    "facet": {
        "shared_experience": "חוויה משותפת", "birth_story": "סיפור הלידה", "milestone": "אבני דרך",
        "personality_observation": "מי הם כבני אדם", "private_joke": "בדיחה פרטית", "conversation": "שיחות",
        "lesson": "שיעור לחיים", "favorite_memory": "זיכרון אהוב", "hope": "תקוות", "admiration": "הערכה",
        "message": "מסר", "time_capsules": "הודעות לעתיד",
    },
    "occasion": {
        "birthday": "יום הולדת", "graduation": "סיום לימודים", "military_service": "שירות צבאי",
        "wedding": "חתונה", "becoming_a_parent": "הורות", "career_milestone": "אבן דרך בקריירה",
        "difficult_time": "תקופה קשה", "anniversary": "יום נישואים", "grandchild": "לנכד או לנכדה",
        "other": "אחר",
    },
    "trait": {
        "value": "ערכים", "belief": "אמונות", "opinion": "דעות", "humor": "הומור", "phrase": "ביטויים",
        "habit": "הרגלים", "decision_pattern": "קבלת החלטות", "preference": "העדפות",
        "contradiction": "סתירות", "regret": "חרטות", "hope": "תקוות", "communication_style": "סגנון דיבור",
        "imperfection": "פגמים",
    },
    "authenticity": {
        "original_statement": "מילים מקוריות", "original_recording": "הקלטה מקורית",
        "documented_memory": "מתועד", "third_party_account": "סופר על ידי אחרים",
    },
}

HEBREW_STOP = set("""של את על עם זה זו זאת מה מי איך למה מתי איפה אתה את אני לי לך שלך שלי היה היתה הייתה
היו כל גם או אבל כי אם לא כן יש אין עוד רק כמו אחרי לפני ספר תספר תספרי אבא אמא אותי אותך אותו אותה
הם הן אנחנו שלנו להם לו לה בו בה זה שאתה שאת דעתך חשבת""".split())

HEBREW_EMOTIONS = ("פחד", "פחדתי", "מפחד", "מפוחד", "כעס", "כעסתי", "כועס", "עצב", "עצוב", "עצובה", "שמחה",
                   "שמח", "גאה", "גאווה", "בושה", "התביישתי", "אשמה", "קנאה", "התרגשות", "התרגשתי", "נרגש",
                   "הקלה", "שבור", "שבורה", "בדידות", "בודד", "בודדה", "אהבה", "אהבתי", "בכיתי", "בכי",
                   "צחקתי", "לחץ", "לחוץ", "חרדה", "נבהלתי", "מבוהל", "אכזבה", "מאוכזב", "תסכול", "מתוסכל",
                   "נעלבתי", "עלבון", "געגוע", "געגועים", "התגעגעתי", "אושר", "מאושר", "כאב",
                   "יגון", "הלם", "המום", "אשם", "טראומה")
