"""The document-update cases of eval/cases.yaml (`setup:`), run offline: the fake models, and the documents
ingested by the real service + worker into a local Knowledge Base (run_eval.local_documents)."""

import pytest

from app.chat.ai.knowledge import kb
from app.core.settings import get_settings
from tests.test_eval_runner import EVAL_DIR, run_eval

UPDATE_CASES = {c.id: c for c in run_eval.load_cases(EVAL_DIR / "cases.yaml") if c.setup}


def test_there_are_update_cases_and_they_are_well_formed() -> None:
    assert len(UPDATE_CASES) >= 5
    for case in UPDATE_CASES.values():
        steps = case.setup["documents"]
        assert len(case.expected["setup_results"]) == len(steps), case.id
        for step in steps:
            assert step.get("action", "add") in ("add", "replace", "patch", "delete"), case.id
            assert step["metadata"]["source_id"] and step["metadata"]["title"], case.id
            assert ("text" in step) == (step.get("action", "add") in ("add", "replace")), case.id


@pytest.mark.parametrize("case_id", sorted(UPDATE_CASES))
async def test_update_case_setup_is_clean_and_searched(case_id: str) -> None:
    case = UPDATE_CASES[case_id]
    settings = get_settings()
    before = (settings.knowledge_provider, kb._bedrock_search_async)
    result = await run_eval._run_once(case, 1)
    assert (settings.knowledge_provider, kb._bedrock_search_async) == before  # restored

    knowledge = result.actual["knowledge"]
    assert knowledge["results"] == case.expected["setup_results"]
    assert result.checks["knowledge_clean"] is True
    titles = [p["title"] for p in result.actual["passages"]]
    if case.expected["sources"]:
        assert titles and set(titles) == {case.expected["sources"][0]["title"]}, titles
        assert knowledge["chunk_rows"] == knowledge["kb_chunks"] >= 1
    else:  # deleted: nothing left to find
        assert titles == [] and knowledge["kb_chunks"] == 0


async def test_repeated_uploads_embed_each_version_once() -> None:
    result = await run_eval._run_once(UPDATE_CASES["update_repeated_uploads"], 1)
    knowledge = result.actual["knowledge"]
    # v1 (its chunks) + v2's changed chunk only; the repeats added nothing
    assert knowledge["embedded_total"] == knowledge["chunk_rows"] + 1


def test_required_and_knowledge_checks() -> None:
    case = run_eval.Case(
        "c", "q", "hy", {"must_contain": [r"\b30\b"], "setup_results": ["created"], "status": "answered"}
    )
    final = {"answer": "օրական 30 րոպե", "status": "answered"}
    ok = run_eval.score(case, final, {"clean": True, "results": ["created"]})
    assert (ok["required_present"], ok["knowledge_clean"]) == (True, True)
    bad = run_eval.score(case, {"answer": "20 րոպե"}, {"clean": True, "results": ["created", "unchanged"]})
    assert (bad["required_present"], bad["knowledge_clean"]) == (False, False)
    assert run_eval.score(case, final)["knowledge_clean"] is None  # not a setup case
