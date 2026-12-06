"""Key facts the assistant may ask for (rules in CODE, not in a prompt).

Per collection, `required_facts` in collections.yaml: parenting -> child_age, school -> grade.
After `analyze`, the graph asks for ONE missing required fact when the answer depends on it
(analysis.age_dependent) and that fact was not asked for earlier in this conversation. Otherwise it answers.

"Asked earlier" comes from the history: the chat router adds `asked_fact` to assistant turns that asked
(the graph itself never touches the database).

A reply that is only the requested fact ("1–3", "3", "5-րդ դասարան") right after the question is not
routed as a new message: the graph answers the previous user question, with the fact added to the analysis
(see resolve_fact_reply, used by the `route` node, and apply_fact_reply, used by `analyze`).
"""

import re

Fact = str  # "child_age" | "grade" (RequiredFact in app/knowledge/collections.py)

QUESTIONS: dict[str, dict[str, str]] = {
    "child_age": {
        "hy": "Որպեսզի խորհուրդը համապատասխանի երեխայի տարիքին, ասեք, խնդրում եմ՝ քանի՞ տարեկան է նա։",
        "en": "So that the advice fits your child's age: how old is your child?",
    },
    "grade": {
        "hy": "Որպեսզի խորհուրդը համապատասխանի, ասեք, խնդրում եմ՝ ո՞ր դասարանում է երեխան։",
        "en": "So that the advice fits: which grade is your child in?",
    },
}
# chip texts (the frontend shows the unit: years / grade). En dash on purpose.
QUICK_REPLIES: dict[str, list[str]] = {
    "child_age": ["0–1", "1–3", "3–6", "6–12", "12–18"],
    "grade": ["1–4", "5–9", "10–12"],
}
AGE_RANGE_GROUP = {"0–1": "baby", "1–3": "toddler", "3–6": "preschool", "6–12": "school", "12–18": "teen"}
MAX_REPLY_WORDS = 4

# ---------- finding an age / grade in text (also used by the fake analysis) ----------

_NUM = r"(\d{1,2}(?:[.,]\d)?)"
AGE_PATTERNS = (
    # 3 տարեկան, 3-տարեկան, 3 տարեկանս
    (re.compile(_NUM + r"\s*-?\s*տարեկան"), 1.0),
    # 3-year-old, 3 year old, 3 years, 3 yrs, 3 y.o.
    (re.compile(_NUM + r"\s*-?\s*(?:years?|yrs?|y\.?\s?o\b)", re.IGNORECASE), 1.0),
    # 8 ամսական, 8 months, 8-month-old
    (re.compile(_NUM + r"\s*-?\s*(?:ամսական|months?\b|month-old)", re.IGNORECASE), 1 / 12),
)
GRADE_PATTERNS = (
    re.compile(r"(\d{1,2})\s*-?\s*(?:րդ|ին)\s*դասարան"),  # 3-րդ դասարան, 1-ին դասարան
    re.compile(r"\bgrade\s*(\d{1,2})\b", re.IGNORECASE),  # grade 3
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s*grade\b", re.IGNORECASE),  # 3rd grade
)
_BARE_NUMBER = re.compile(r"^\s*" + _NUM + r"\s*[.!։]?\s*$")


def age_group_for(age: float | None) -> str | None:
    """baby 0–1, toddler 1–3, preschool 3–6, school 6–12, teen 12+."""
    if age is None or age < 0:
        return None
    if age < 1:
        return "baby"
    if age < 3:
        return "toddler"
    if age < 6:
        return "preschool"
    if age < 12:
        return "school"
    return "teen"


def find_age(text: str) -> float | None:
    for pattern, factor in AGE_PATTERNS:
        match = pattern.search(text)
        if match:
            return round(float(match.group(1).replace(",", ".")) * factor, 2)
    return None


def find_grade(text: str) -> int | None:
    for pattern in GRADE_PATTERNS:
        match = pattern.search(text)
        if match:
            return int(match.group(1))
    return None


# ---------- what is missing, what was asked ----------


def fact_given(fact: Fact, analysis: dict | None) -> bool:
    """child_age: an age or an age group counts. grade: a grade or an age counts."""
    a = analysis or {}
    if fact == "child_age":
        return a.get("child_age") is not None or a.get("age_group") is not None
    if fact == "grade":
        return a.get("grade") is not None or a.get("child_age") is not None
    return True


def missing_fact(required: list[str], analysis: dict | None, answered: Fact | None = None) -> Fact | None:
    """The first required fact that is not given (`answered` = the fact the user just replied with)."""
    return next((f for f in required if f != answered and not fact_given(f, analysis)), None)


def asked_facts(history: list[dict]) -> set[Fact]:
    return {m["asked_fact"] for m in history if m.get("role") == "assistant" and m.get("asked_fact")}


# ---------- a reply that is only the requested fact ----------


def _dashes(text: str) -> str:
    """ "1-3", "1 - 3", "1—3" -> "1–3" (en dash, like the quick replies)."""
    return re.sub(r"\s*[-‐‑‒–—−]\s*", "–", text.strip())


def parse_fact_reply(fact: Fact, text: str, language: str = "hy") -> dict | None:
    """Analysis fields for a reply that is ONLY the fact, else None.

    "1–3" -> {"age_group": "toddler", "context": [...]}; "3" / "3 տարեկան" -> {"child_age": 3.0};
    "5–9" -> {"context": ["grade 5–9"]}; "5" / "5-րդ դասարան" -> {"grade": 5}.
    """
    if len(text.split()) > MAX_REPLY_WORDS:
        return None
    reply = _dashes(text).rstrip(".!։ ")
    years, grade_word = ("years", "grade") if language == "en" else ("տարեկան", "դասարան")
    bare = _BARE_NUMBER.match(text)
    if fact == "child_age":
        if reply in AGE_RANGE_GROUP:
            return {"age_group": AGE_RANGE_GROUP[reply], "context": [f"{reply} {years}"]}
        age = find_age(text)
        if age is None and bare:
            age = float(bare.group(1).replace(",", "."))
        return {"child_age": age} if age is not None and age <= 18 else None
    if fact == "grade":
        if reply in QUICK_REPLIES["grade"]:
            return {"context": [f"{grade_word} {reply}"]}
        grade = find_grade(text)
        if grade is None and bare and "." not in bare.group(1) and "," not in bare.group(1):
            grade = int(bare.group(1))
        return {"grade": grade} if grade is not None and 1 <= grade <= 12 else None
    return None


def resolve_fact_reply(question: str, history: list[dict], language: str = "hy") -> dict | None:
    """If the last assistant turn asked for a fact and `question` is only that fact:
    {"question": <the previous user question>, "fact": ..., "text": <the reply>, "fields": {...}}."""
    if not history or history[-1].get("role") != "assistant" or not history[-1].get("asked_fact"):
        return None
    fact = history[-1]["asked_fact"]
    fields = parse_fact_reply(fact, question, language)
    if fields is None:
        return None
    previous = next((m.get("content", "") for m in reversed(history[:-1]) if m.get("role") == "user"), "")
    if not previous.strip():
        return None
    return {"question": previous, "fact": fact, "text": question.strip(), "fields": fields}


def apply_fact_reply(analysis: dict, fact_reply: dict | None) -> dict:
    """Fill the analysis with the fact the user replied with (never overwrites a value that is set)."""
    if not fact_reply:
        return analysis
    out = dict(analysis)
    for key, value in fact_reply["fields"].items():
        if key == "context":
            out["context"] = [*value, *[c for c in out.get("context") or [] if c not in value]][:5]
        elif out.get(key) is None:
            out[key] = value
    if out.get("child_age") is not None and out.get("age_group") is None:
        out["age_group"] = age_group_for(out["child_age"])
    for_fact = {"child_age": ("child_age",), "grade": ("grade",)}.get(fact_reply["fact"], ())
    out["missing_info"] = [m for m in out.get("missing_info") or [] if m not in for_fact]
    return out


# ---------- the child's age remembered across conversations (app/memory) ----------

_RANGE_FOR_GROUP = {group: label for label, group in AGE_RANGE_GROUP.items()}


def memory_facts(fact_reply: dict | None) -> dict | None:
    """What to remember after the parent answered the age question: {"child_age": 4.0} or
    {"age_group": "preschool", "age_range": "3–6"}. None for anything else (ages mentioned in passing,
    grades). The chat router saves it; the graph never touches the database."""
    if not fact_reply or fact_reply.get("fact") != "child_age":
        return None
    fields = fact_reply.get("fields") or {}
    if fields.get("child_age") is not None:
        return {"child_age": float(fields["child_age"])}
    group = fields.get("age_group")
    if group in _RANGE_FOR_GROUP:
        return {"age_group": group, "age_range": _RANGE_FOR_GROUP[group]}
    return None


def apply_saved_facts(analysis: dict, saved: dict | None, language: str = "hy") -> dict:
    """Fill a missing child age from memory (`saved_facts`, set by the chat router).

    Anything the parent says in THIS conversation wins: when the analysis already has an age or age group
    (e.g. "my 8-year-old", maybe another child), the saved age is not used. Marks `age_remembered`.
    """
    if not saved or fact_given("child_age", analysis):
        return analysis
    out = dict(analysis)
    if saved.get("child_age") is not None:
        out["child_age"] = saved["child_age"]
        out["age_group"] = age_group_for(saved["child_age"])
    elif saved.get("age_group"):
        out["age_group"] = saved["age_group"]
        if saved.get("age_range"):
            years = "years" if language == "en" else "տարեկան"
            label = f"{saved['age_range']} {years}"
            out["context"] = [label, *[c for c in out.get("context") or [] if c != label]][:5]
    else:
        return analysis
    out["age_remembered"] = True
    out["missing_info"] = [m for m in out.get("missing_info") or [] if m != "child_age"]
    return out
