"""Long questions: the Knowledge Base search query is trimmed (end kept, word boundary), with one shorter
retry on a ValidationException. The answer model still gets the full question.
No AWS: Retrieve is monkeypatched."""

import pytest

from app.ai.nodes import answer as answer_node
from app.ai.state import needs_review
from app.core.settings import get_settings
from app.knowledge import kb
from app.knowledge.kb import RETRY_QUERY_CHARS, search_kb, search_query
from tests.conftest import FakeLLM, run_graph

STORY = "Մեր տանը երեկոները շատ լարված են անցնում, որովհետև երեխան չի ուզում պառկել։ "
QUESTION = "Ինչպե՞ս սովորեցնել 3 տարեկանին ինքնուրույն քնել"


def long_question(total: int = 1990) -> str:
    prefix = (STORY * 40)[: total - len(QUESTION) - 1]
    return f"{prefix} {QUESTION}"


class ValidationException(Exception):  # the name botocore gives Retrieve's input errors
    pass


@pytest.fixture
def bedrock_kb(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """KNOWLEDGE_PROVIDER=bedrock with Retrieve replaced; returns the list of queries sent."""
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")
    sent: list[str] = []

    def fake_retrieve(query: str, collection: str, k: int):
        sent.append(query)
        return [dict(p) for p in kb._FAKE_PARENTING]

    monkeypatch.setattr(kb, "_bedrock_search", fake_retrieve)
    return sent


# ---------- search_query ----------


def test_short_question_is_unchanged() -> None:
    assert search_query("  Ինչպե՞ս օգնել երեխային քնել  ", 1000) == "Ինչպե՞ս օգնել երեխային քնել"


def test_long_question_keeps_the_end_at_a_word_boundary() -> None:
    text = long_question()
    query = search_query(text, 1000)
    assert len(query) <= 1000
    assert query.endswith(QUESTION)
    assert text.endswith(query)
    start = len(text) - len(query)
    assert text[start - 1].isspace()  # the first word is complete


def test_word_boundary_also_on_newlines() -> None:
    text = "ա" * 50 + "\nբբբ գգգ"
    assert search_query(text, 9) == "բբբ գգգ"


def test_one_huge_word_is_cut_hard() -> None:
    assert search_query("ա" * 3000, 1000) == "ա" * 1000


# ---------- in the graph ----------


async def test_long_question_is_searched_trimmed_but_answered_in_full(
    bedrock_kb: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = FakeLLM("Պառկեցրեք քնկոտ վիճակում [1]։")
    seen: list = []

    async def spy(messages):
        seen.extend(messages)
        return await FakeLLM.ainvoke(llm, messages)

    llm.ainvoke = spy  # type: ignore[method-assign]
    monkeypatch.setattr(answer_node, "get_llm", lambda: llm)
    question = long_question()

    _, final = await run_graph({"question": question, "language": "hy"})
    assert len(bedrock_kb) == 1 and len(bedrock_kb[0]) <= 1000
    assert bedrock_kb[0].endswith(QUESTION)
    assert question in seen[-1].text  # the answer model got the full question
    assert final["status"] == "answered"
    assert final["review_flags"] == ["retrieval_query_truncated"]
    assert not needs_review(final["review_flags"])  # informational


async def test_short_question_has_no_truncation_flag(bedrock_kb: list[str]) -> None:
    _, final = await run_graph({"question": QUESTION, "language": "hy"})
    assert bedrock_kb == [QUESTION]
    assert final["review_flags"] == []


async def test_max_query_chars_setting_is_used(
    bedrock_kb: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "retrieve_max_query_chars", 200)
    result = await search_kb(long_question(), "parenting", 5)
    assert result.query_truncated and len(bedrock_kb[0]) <= 200


async def test_fake_provider_also_reports_truncation() -> None:
    result = await search_kb(long_question(), "parenting", 5)
    assert result.passages and result.query_truncated and not result.failed


# ---------- ValidationException retry ----------


async def test_validation_error_is_retried_once_with_a_shorter_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")
    sent: list[str] = []

    def retrieve(query: str, collection: str, k: int):
        sent.append(query)
        if len(query) > RETRY_QUERY_CHARS:
            raise ValidationException("query too long")
        return [dict(p) for p in kb._FAKE_PARENTING]

    monkeypatch.setattr(kb, "_bedrock_search", retrieve)
    result = await search_kb(long_question(), "parenting", 5)
    assert [len(q) <= 1000 for q in sent] == [True, True]
    assert len(sent) == 2 and len(sent[1]) <= RETRY_QUERY_CHARS and sent[1].endswith(QUESTION)
    assert result.passages and not result.failed and result.query_truncated


async def test_validation_error_on_a_short_query_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")
    sent: list[str] = []

    def retrieve(query: str, collection: str, k: int):
        sent.append(query)
        raise ValidationException("bad filter")

    monkeypatch.setattr(kb, "_bedrock_search", retrieve)
    result = await search_kb(QUESTION, "parenting", 5)
    assert sent == [QUESTION]
    assert result.failed and not result.query_truncated


async def test_other_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")
    sent: list[str] = []

    def retrieve(query: str, collection: str, k: int):
        sent.append(query)
        raise RuntimeError("ThrottlingException")

    monkeypatch.setattr(kb, "_bedrock_search", retrieve)
    result = await search_kb(long_question(), "parenting", 5)
    assert len(sent) == 1
    assert result.failed and result.query_truncated


async def test_retry_that_also_fails_gives_retrieval_error_in_the_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "knowledge_provider", "bedrock")

    def retrieve(query: str, collection: str, k: int):
        raise ValidationException("still too long")

    monkeypatch.setattr(kb, "_bedrock_search", retrieve)
    visited, final = await run_graph({"question": long_question(), "language": "hy"})
    assert visited[-1] == "not_covered"
    assert final["review_flags"] == ["retrieval_query_truncated", "retrieval_error", "not_covered"]
