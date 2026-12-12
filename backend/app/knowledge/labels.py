"""Labels the ingestion pipeline gives documents and chunks automatically, shared with the chat's search.

- age_group (per chunk): which children a passage is about. The same groups as the chat's situation
  analysis (app/chat/ai/nodes/analyze.py) plus "all" (no single age group). Search can be limited to
  [the child's group, "all"] (RETRIEVE_AGE_FILTER).
- topics (per document): up to MAX_TOPICS of TOPICS, for review and later filters.

Rules only (no model call): a number with "year(s) old" / "տարեկան", "months old" / "ամսական", and words such
as toddler / նորածին / դեռահաս. Conservative on purpose: a passage that names two age groups, or none, is
"all", so a filter only ever leaves out passages that are clearly about another age. A person corrects
labels with PATCH /api/ingest/documents/... {"labels": {...}} (docs/ingestion.md).
"""

import re
from collections import Counter
from functools import cache

AGE_GROUPS = ("baby", "toddler", "preschool", "school", "teen")
ALL_AGES = "all"
AGE_GROUP_VALUES = (*AGE_GROUPS, ALL_AGES)
MAX_TOPICS = 3
# a topic needs at least this many keyword hits in the document (title included)
MIN_TOPIC_HITS = 2

_NUM = r"(\d{1,2}(?:[.,]\d)?)"
# (pattern, factor to years)
_AGE_NUMBERS = (
    (re.compile(_NUM + r"[\s-]*(?:years?|yrs?)[\s-]*old", re.I), 1.0),
    (re.compile(_NUM + r"[\s-]*(?:months?)[\s-]*old", re.I), 1 / 12),
    (re.compile(_NUM + r"[\s-]*(?:տարեկան|տ\.)"), 1.0),
    (re.compile(_NUM + r"[\s-]*ամսական"), 1 / 12),
)
# words that name an age group; matched at the start of a word (Armenian endings allowed)
_AGE_WORDS: dict[str, tuple[str, ...]] = {
    "baby": ("newborn", "infant", "baby", "babies", "նորածին", "կրծքով կերակր"),
    "toddler": ("toddler",),
    "preschool": ("preschool", "kindergarten", "մանկապարտեզ", "նախադպրոց"),
    "school": (
        "schoolchild",
        "school-age",
        "primary school",
        "elementary school",
        "դպրոցական",
        "տարրական դաս",
    ),
    "teen": ("teen", "adolescen", "դեռահաս", "պատանի"),
}

TOPICS: dict[str, tuple[str, ...]] = {
    "sleep": ("sleep", "nap", "bedtime", "night waking", "քուն", "քնել", "քնի", "քնում", "ննջ"),
    "feeding": ("feeding", "breastfeed", "eat", "meal", "food", "կերակր", "կրծք", "սնունդ", "ուտել", "ճաշ"),
    "behavior": ("tantrum", "discipline", "behavio", "hitting", "biting", "պոռթկ", "քմահաճ", "պատիժ", "կծ"),
    "emotions": ("emotion", "feeling", "anger", "fear", "anxiety", "զգաց", "զայրույթ", "վախ", "անհանգստ"),
    "screens": ("screen", "tablet", "phone", "video", "cartoon", "էկրան", "հեռախոս", "պլանշետ", "մուլտ"),
    "health": ("fever", "doctor", "vaccin", "illness", "ջերմ", "բժիշկ", "պատվաստ", "հիվանդ"),
    "development": ("development", "speech", "milestone", "motor", "զարգաց", "խոսք", "շարժող"),
    "school": (
        "school", "homework", "teacher", "lesson", "exam",
        "դպրոց", "տնային", "ուսուցիչ", "դասարան", "քննությ",
    ),
    "family": (
        "sibling", "grandparent", "divorce", "father", "mother", "եղբայր", "քույր", "տատիկ", "ընտանիք",
    ),
}  # fmt: skip


@cache
def _word_start(keyword: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(keyword), re.I)


def _count(text: str, keyword: str) -> int:
    return len(_word_start(keyword).findall(text))


def age_group_of(age: float) -> str:
    """baby 0–1, toddler 1–3, preschool 3–6, school 6–12, teen 12+ (as the chat's analysis)."""
    if age < 1:
        return "baby"
    if age < 3:
        return "toddler"
    if age < 6:
        return "preschool"
    if age < 12:
        return "school"
    return "teen"


def age_groups_in(text: str) -> set[str]:
    """Every age group the text names (by an age or a word)."""
    found: set[str] = set()
    for pattern, factor in _AGE_NUMBERS:
        for match in pattern.finditer(text):
            found.add(age_group_of(float(match.group(1).replace(",", ".")) * factor))
    for group, words in _AGE_WORDS.items():
        if any(_count(text, w) for w in words):
            found.add(group)
    return found


def single_age_group(groups: set[str]) -> str:
    """One group if exactly one is named, else "all"."""
    return next(iter(groups)) if len(groups) == 1 else ALL_AGES


def chunk_age_group(chunk_text: str, document_group: str) -> str:
    """The chunk's own single age group; a chunk that names none takes the document's."""
    groups = age_groups_in(chunk_text)
    if not groups:
        return document_group
    return single_age_group(groups)


def topics_in(text: str) -> list[str]:
    """Up to MAX_TOPICS topics with at least MIN_TOPIC_HITS keyword hits, most hits first."""
    hits = Counter({topic: sum(_count(text, w) for w in words) for topic, words in TOPICS.items()})
    return [t for t, n in sorted(hits.items(), key=lambda x: (-x[1], x[0])) if n >= MIN_TOPIC_HITS][
        :MAX_TOPICS
    ]


def document_labels(title: str, text: str) -> dict:
    """{"age_group": one group or "all", "topics": [...]} for a whole document."""
    full = f"{title}\n{text}"
    return {"age_group": single_age_group(age_groups_in(full)), "topics": topics_in(full)}


def effective_labels(auto: dict | None, overrides: dict | None) -> dict:
    """The labels that count: a person's corrections over the automatic ones."""
    labels = {"age_group": ALL_AGES, "topics": [], **(auto or {})}
    labels.update({k: v for k, v in (overrides or {}).items() if v is not None})
    return labels
