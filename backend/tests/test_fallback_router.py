"""The keyword router (ROUTER_PROVIDER=fake, and the fallback when the LLM router fails) matches keywords at
the start of a word: Armenian endings still match, words that merely contain a keyword don't."""

import pytest

from app.ai.nodes.route import _fake_route, _has_word


@pytest.mark.parametrize(
    "question",
    [
        "Որքա՞ն էկրանային ժամանակ է նորմալ նախադպրոցական երեխայի համար",
        "Ինչպե՞ս սահմանափակել հեռախոսի և մուլտֆիլմերի ժամանակը նախադպրոցականի մոտ",
        "Երեխաս մանկապարտեզ չի ուզում գնալ",
        "Մանկապարտեզում երեխաս լաց է լինում",
        "How much screen time is OK for a preschooler?",
        "Ինչպե՞ս վարվել զայրույթի պոռթկումների ժամանակ",
    ],
)
def test_preschool_and_kindergarten_go_to_parenting(question: str) -> None:
    result = _fake_route(question)
    assert result.intent == "question"
    assert result.collection == "parenting"


@pytest.mark.parametrize(
    "question",
    ["Երեխաս չի ուզում դպրոց գնալ", "Դպրոցում երեխաս ծաղրի է ենթարկվում", "Որդիս դպրոցից հոգնած է գալիս"],
)
def test_school_words_with_endings_still_go_to_school(question: str) -> None:
    assert _fake_route(question).collection == "school"


def test_word_start_matching() -> None:
    assert _has_word("դպրոցում", "դպրոց")  # ending
    assert not _has_word("նախադպրոցական", "դպրոց")  # prefix
    assert _has_word("նախադպրոցական", "նախադպրոց")
    assert not _has_word("i will call", "ill")
    assert _has_word("my child is ill", "ill")
    assert not _has_word("what is the reason", "son")


def test_will_is_not_a_medical_word() -> None:
    result = _fake_route("I will ask about my son's homework tomorrow")
    assert result.collection == "school"
    assert result.medical is False
