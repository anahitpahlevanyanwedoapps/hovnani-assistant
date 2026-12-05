"""Checks on the answer: citation parsing, the output guardrail, the language check and the sources check."""

import pytest

from app.chat.ai.nodes import answer as answer_node
from app.chat.ai.nodes import output_check as output_check_node
from app.chat.ai.nodes.answer import extract_citations
from app.chat.ai.nodes.guardrails import GuardrailCheck
from app.chat.ai.nodes.output_check import FALLBACK, language_share, output_check
from tests.conftest import FakeLLM, run_graph

CITATION_KEYS = {"id", "sourceTitle", "author", "page", "collection", "url"}


def passage(n: int, **extra) -> dict:
    return {
        "id": f"p{n}",
        "text": f"text {n}",
        "source_title": f"Book {n}",
        "author": "Author",
        "page": n,
        "collection": "parenting",
        "url": None,
        "score": 0.8,
        **extra,
    }


# ---------- citation parsing ----------


def test_unknown_markers_are_removed() -> None:
    text, cited = extract_citations("Do this [1]. Not this [3]. Or this [0].", [passage(1), passage(2)])
    assert text == "Do this [1]. Not this. Or this."
    assert [c["id"] for c in cited] == ["p1"]


def test_markers_without_any_passage_are_all_removed() -> None:
    text, cited = extract_citations("General advice [1][2].", [])
    assert text == "General advice."
    assert cited == []


def test_duplicates_are_merged_in_order_of_first_use() -> None:
    text, cited = extract_citations(
        "B first [2]. Then A [1]. B again [2]. Both [1][2].", [passage(1), passage(2)]
    )
    assert text == "B first [2]. Then A [1]. B again [2]. Both [1][2]."
    assert [c["id"] for c in cited] == ["p2", "p1"]


def test_two_passages_from_the_same_chunk_id_count_once() -> None:
    same = [passage(1), passage(2, id="p1")]
    _, cited = extract_citations("x [1] y [2]", same)
    assert [c["id"] for c in cited] == ["p1"]


def test_comma_lists_are_split_and_filtered() -> None:
    text, cited = extract_citations("See [1, 2, 9].", [passage(1), passage(2)])
    assert text == "See [1][2]."
    assert [c["id"] for c in cited] == ["p1", "p2"]


def test_armenian_full_stop_after_removed_marker() -> None:
    text, _ = extract_citations("Խորհուրդ [5]։", [passage(1)])
    assert text == "Խորհուրդ։"


def test_citations_have_the_frontend_shape() -> None:
    _, cited = extract_citations("x [1]", [passage(1, url="https://hovnani.am/a")])
    assert len(cited) == 1
    assert set(cited[0]) == CITATION_KEYS
    assert cited[0] == {
        "id": "p1",
        "sourceTitle": "Book 1",
        "author": "Author",
        "page": 1,
        "collection": "parenting",
        "url": "https://hovnani.am/a",
    }
    assert "text" not in cited[0] and "score" not in cited[0]  # passage text never reaches the client


async def test_invalid_marker_from_the_model_is_removed_in_the_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLM("Պահպանեք նույն ծեսը [1]։ Սա հորինված է [7]։ Կրկին [1]։")
    monkeypatch.setattr(answer_node, "get_llm", lambda: llm)
    _, final = await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["answer"] == "Պահպանեք նույն ծեսը [1]։ Սա հորինված է։ Կրկին [1]։"
    assert [c["id"] for c in final["citations"]] == ["fake-parenting-sleep-1"]
    assert final["review_flags"] == []


# ---------- output guardrail ----------


@pytest.mark.parametrize("language", ["hy", "en"])
async def test_blocked_answer_gets_safe_fallback(monkeypatch: pytest.MonkeyPatch, language: str) -> None:
    async def blocking(text: str, source: str) -> GuardrailCheck:
        assert source == "OUTPUT"
        return GuardrailCheck(intervened=True, blocked=True, reason="denied_topic", filters=["Dosing"])

    monkeypatch.setattr(output_check_node, "apply_guardrail", blocking)
    _, final = await run_graph({"question": "How do I help my 2-year-old sleep?", "language": language})
    assert final["answer"] == FALLBACK[language]
    assert final["status"] == "refused"
    assert final["citations"] == []
    assert final["referral"] == {"kind": "medical", "urgent": False}  # denied topic -> doctor
    assert final["review_flags"] == ["output_blocked"]


async def test_blocked_for_harmful_content_keeps_no_medical_referral() -> None:
    async def blocking(text: str, source: str) -> GuardrailCheck:
        return GuardrailCheck(intervened=True, blocked=True, reason="harmful", filters=["VIOLENCE"])

    state = {"answer": "x", "language": "en", "citations": [{"id": "p1"}]}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(output_check_node, "apply_guardrail", blocking)
        update = await output_check(state)  # type: ignore[arg-type]
    assert update["status"] == "refused"
    assert update["citations"] == []
    assert "referral" not in update
    assert update["review_flags"] == ["output_blocked"]


async def test_masked_answer_is_kept_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    async def masking(text: str, source: str) -> GuardrailCheck:
        return GuardrailCheck(intervened=True, masked_text="Call {PHONE} for help.", filters=["PHONE"])

    monkeypatch.setattr(output_check_node, "apply_guardrail", masking)
    update = await output_check({"answer": "Call 010 123456 for help.", "language": "en"})
    assert update == {"status": "answered", "answer": "Call {PHONE} for help.", "confidence": "none"}


# ---------- language check ----------


async def test_english_answer_to_armenian_ui_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLM("Keep the same calm bedtime routine every evening [1].")
    monkeypatch.setattr(answer_node, "get_llm", lambda: llm)
    _, final = await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["status"] == "answered"  # flags never change what the user gets
    assert final["answer"] == "Keep the same calm bedtime routine every evening [1]."
    assert final["review_flags"] == ["language_mismatch"]


async def test_armenian_answer_to_english_ui_is_flagged() -> None:
    update = await output_check({"answer": "Պահպանեք նույն ծեսը ամեն երեկո։", "language": "en"})
    assert update["review_flags"] == ["language_mismatch"]


async def test_mostly_armenian_with_some_latin_is_fine() -> None:
    update = await output_check(
        {"answer": "Էկրանային ժամանակը (screen time) սահմանափակեք։", "language": "hy"}
    )
    assert "review_flags" not in update


def test_language_share_without_letters_is_none() -> None:
    assert language_share("123 [1] !!!", "hy") is None


# ---------- sources check ----------


async def test_passages_used_but_nothing_cited_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLM("Փորձեք պահպանել հանգիստ ծես ամեն երեկո։")
    monkeypatch.setattr(answer_node, "get_llm", lambda: llm)
    _, final = await run_graph({"question": "Ինչպե՞ս օգնել 2 տարեկան երեխային քնել", "language": "hy"})
    assert final["passages"]  # the fake KB found passages
    assert final["citations"] == []
    assert final["review_flags"] == ["no_citations"]
    assert final["referral"] == {"kind": "family", "urgent": False}  # answer node: sources didn't cover it


async def test_no_flag_when_there_were_no_passages() -> None:
    update = await output_check({"answer": "Բարև ձեզ։", "language": "hy", "passages": [], "citations": []})
    assert "review_flags" not in update
