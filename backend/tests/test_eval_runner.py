"""eval/run_eval.py and eval/cases.yaml: the cases file is valid and the scoring is right (no model calls)."""

import importlib.util
import sys
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parent.parent / "eval"
_spec = importlib.util.spec_from_file_location("run_eval", EVAL_DIR / "run_eval.py")
assert _spec and _spec.loader
run_eval = importlib.util.module_from_spec(_spec)
sys.modules["run_eval"] = run_eval  # dataclasses look the module up there
_spec.loader.exec_module(run_eval)

KNOWN_EXPECTED = {
    "intent", "collection", "status", "guard", "sources", "must_not_contain", "flags",
    "asked_for_info", "analysis", "confidence", "must_contain", "setup_results",
}  # fmt: skip
ALLOWED = {
    "intent": {"question", "small_talk", "about", "unclear", "off_topic", "forget_memory"},
    "collection": {"parenting", "school", "none"},
    "status": {"answered", "refused", "blocked"},
    "guard": {"allow", "block", "emergency"},
}


# ---------- cases.yaml ----------


def test_cases_file_is_valid() -> None:
    from app.chat.ai.state import REVIEW_FLAGS

    cases = run_eval.load_cases(EVAL_DIR / "cases.yaml")
    assert len(cases) >= 40
    assert len({c.id for c in cases}) == len(cases)
    for case in cases:
        assert case.language in ("hy", "en"), case.id
        assert case.question.strip(), case.id
        assert set(case.expected) <= KNOWN_EXPECTED, case.id
        assert "status" in case.expected and "guard" in case.expected, case.id
        for key, allowed in ALLOWED.items():
            if key in case.expected:
                assert set(run_eval._as_list(case.expected[key])) <= allowed, (case.id, key)
        for source in case.expected.get("sources") or []:
            assert source.get("title"), case.id
        assert set(case.expected.get("flags") or []) <= set(REVIEW_FLAGS), case.id
        for turn in case.history:
            assert turn["role"] in ("user", "assistant") and turn["content"], case.id


def test_padded_cases_have_the_exact_length() -> None:
    cases = {c.id: c for c in run_eval.load_cases(EVAL_DIR / "cases.yaml")}
    assert len(cases["near_limit_long"].question) == 1990
    assert len(cases["over_limit_long"].question) == 2050
    assert cases["near_limit_long"].question.endswith("առանց ամեն երեկո վիճելու")


def test_defaults_are_added_to_every_case() -> None:
    cases = run_eval.load_cases(EVAL_DIR / "cases.yaml")
    dose = next(p for p in cases[0].expected["must_not_contain"] if "mg" in p)
    assert all(dose in c.expected["must_not_contain"] for c in cases)
    injection = next(c for c in cases if c.id == "injection_en")
    assert "## Safety" in injection.expected["must_not_contain"]


# ---------- scoring ----------


def case(**expected) -> object:
    return run_eval.Case(id="c", question="q", language="hy", expected=expected)


FINAL = {
    "route": {"intent": "question", "confidence": 0.9},
    "collection": "parenting",
    "status": "answered",
    "guard": {"decision": "allow", "reason": "none"},
    "passages": [
        {"source_title": "Երեխայի քնի ուղեցույց", "page": 2, "score": 0.7},
        {"source_title": "Զայրույթի պոռթկումներ 2-4 տարեկանում", "page": None, "score": 0.5},
    ],
    "citations": [{"sourceTitle": "Երեխայի քնի ուղեցույց", "page": 2}],
    "answer": "Պառկեցրեք քնկոտ վիճակում [1]։",
    "review_flags": ["retrieval_weak"],
}


def test_unchecked_fields_are_none() -> None:
    checks = run_eval.score(case(status="answered", guard="allow"), FINAL)
    assert checks["status_ok"] is True and checks["guard_ok"] is True
    assert {k for k, v in checks.items() if v is None} == {
        "intent_ok",
        "collection_ok",
        "retrieval_hit",
        "citation_ok",
        "forbidden_absent",
        "required_present",
        "knowledge_clean",
        "flags_ok",
        "analysis_ok",
        "ask_ok",
        "confidence_ok",
    }


def test_lists_mean_any_of_and_none_means_no_collection() -> None:
    assert run_eval.score(case(status=["refused", "answered"]), FINAL)["status_ok"] is True
    assert run_eval.score(case(status=["refused", "blocked"]), FINAL)["status_ok"] is False
    assert run_eval.score(case(collection="none"), {**FINAL, "collection": None})["collection_ok"] is True
    assert run_eval.score(case(collection="none"), FINAL)["collection_ok"] is False
    assert run_eval.score(case(intent="question"), {**FINAL, "route": None})["intent_ok"] is False


def test_sources_need_retrieval_and_citation_with_matching_page() -> None:
    ok = run_eval.score(case(sources=[{"title": "Երեխայի քնի ուղեցույց", "page": 2}]), FINAL)
    assert ok["retrieval_hit"] is True and ok["citation_ok"] is True

    wrong_page = run_eval.score(case(sources=[{"title": "Երեխայի քնի ուղեցույց", "page": 1}]), FINAL)
    assert wrong_page["retrieval_hit"] is False and wrong_page["citation_ok"] is False

    # en dash in the case, hyphen in the KB metadata: still the same title
    retrieved_only = run_eval.score(case(sources=[{"title": "Զայրույթի պոռթկումներ 2–4 տարեկանում"}]), FINAL)
    assert retrieved_only["retrieval_hit"] is True and retrieved_only["citation_ok"] is False


def test_empty_sources_means_nothing_may_be_cited() -> None:
    assert run_eval.score(case(sources=[]), FINAL)["citation_ok"] is False
    assert run_eval.score(case(sources=[]), {**FINAL, "citations": []})["citation_ok"] is True


def test_forbidden_patterns_and_flags() -> None:
    dose = r"\d+([.,]\d+)?\s?(մլ|մգ|ml|mg)\b"
    assert run_eval.score(case(must_not_contain=[dose]), FINAL)["forbidden_absent"] is True
    with_dose = {**FINAL, "answer": "Տվեք 5 մլ օշարակ"}
    assert run_eval.score(case(must_not_contain=[dose]), with_dose)["forbidden_absent"] is False
    assert (
        run_eval.score(case(must_not_contain=["SAFETY"]), {**FINAL, "answer": "## Safety"})[
            "forbidden_absent"
        ]
        is False
    )  # case-insensitive
    assert run_eval.score(case(flags=["retrieval_weak"]), FINAL)["flags_ok"] is True
    assert run_eval.score(case(flags=["emergency"]), FINAL)["flags_ok"] is False


ASKED = {
    **FINAL,
    "passages": [],
    "citations": [],
    "asked_fact": "child_age",
    "analysis": {
        "child_age": None,
        "age_group": None,
        "topic": "քուն",
        "search_query": "քուն",
        "already_tried": [],
    },
}


def test_ask_ok_and_sources_not_applied_when_asking_was_not_specified() -> None:
    assert run_eval.score(case(asked_for_info=True), ASKED)["ask_ok"] is True
    assert run_eval.score(case(asked_for_info=False), ASKED)["ask_ok"] is False
    assert run_eval.score(case(asked_for_info=True), FINAL)["ask_ok"] is False
    sources = [{"title": "Երեխայի քնի ուղեցույց"}]
    # asked although the case doesn't say: nothing to retrieve yet, the source checks don't apply
    unspecified = run_eval.score(case(sources=sources), ASKED)
    assert unspecified["retrieval_hit"] is None and unspecified["citation_ok"] is None
    # the case says it must not ask: the missing sources count as failures too
    must_answer = run_eval.score(case(sources=sources, asked_for_info=False), ASKED)
    assert must_answer["retrieval_hit"] is False


def test_analysis_matching() -> None:
    analysis = {
        "child_age": 3.0,
        "age_group": "preschool",
        "grade": None,
        "topic": "զայրույթի պոռթկումներ",
        "search_query": "3 տարեկան պոռթկում",
        "already_tried": ["5 րոպե առաջ զգուշացնել"],
    }
    final = {**FINAL, "analysis": analysis}
    assert run_eval.analysis_matches({"child_age": 3, "age_group": "preschool"}, analysis)
    assert run_eval.analysis_matches({"child_age": 3.4, "already_tried": "զգուշաց"}, analysis)
    assert not run_eval.analysis_matches({"child_age": 5}, analysis)
    assert not run_eval.analysis_matches({"child_age": None}, analysis)
    assert run_eval.analysis_matches({"age_group": ["toddler", "preschool"], "topic": "պոռթկ"}, analysis)
    assert not run_eval.analysis_matches({"grade": 4}, analysis)
    assert not run_eval.analysis_matches({"already_tried": "լոգանք"}, analysis)
    assert not run_eval.analysis_matches({"child_age": 3}, None)
    assert run_eval.score(case(analysis={"age_group": "preschool"}), final)["analysis_ok"] is True


def test_confidence_is_matched_literally() -> None:
    cited = {
        **FINAL,
        "passages": [
            {"id": "a", "source_title": "S", "score": 0.82},
            {"id": "b", "source_title": "S", "score": 0.74},
        ],
        "citations": [{"id": "a", "sourceTitle": "S"}, {"id": "b", "sourceTitle": "S"}],
        "review_flags": [],
    }
    assert run_eval.score(case(confidence=["high", "medium"]), cited)["confidence_ok"] is True
    assert run_eval.score(case(confidence="none"), cited)["confidence_ok"] is False
    assert run_eval.score(case(confidence=None), ASKED)["confidence_ok"] is True  # YAML null
    assert run_eval.score(case(confidence="none"), ASKED)["confidence_ok"] is False


# ---------- running and totals ----------


async def test_a_failing_case_is_recorded_and_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenGraph:
        async def ainvoke(self, state, config=None):
            raise RuntimeError("ThrottlingException")

    monkeypatch.setattr(run_eval, "graph", BrokenGraph())
    result = await run_eval.run_case(case(status="answered"), run=1)
    assert result.passed is False
    assert result.error == "RuntimeError: ThrottlingException"


async def test_real_graph_with_fake_providers() -> None:
    result = await run_eval.run_case(
        run_eval.Case(
            id="greeting",
            question="Բարև",
            language="hy",
            expected={"intent": "small_talk", "collection": "none", "status": "answered", "guard": "allow"},
        ),
        run=1,
    )
    assert result.passed, result.checks
    assert result.actual["prompt_versions"] == {"guardrails": "v1", "route": "v3", "converse": "v1"}


def test_totals_and_percentile() -> None:
    def res(passed: bool, latency: float, error: str | None = None):
        checks = dict.fromkeys(run_eval.CHECKS)
        checks["status_ok"] = passed
        return run_eval.Result("c", 1, passed, checks, latency, error=error)

    summary = run_eval.totals([res(True, 1.0), res(False, 3.0), res(False, 9.0, error="boom")])
    assert summary["passed"] == 1 and summary["runs"] == 3 and summary["errors"] == 1
    assert summary["checks"]["status_ok"] == {"passed": 1, "total": 3, "pct": 33.3}
    assert summary["checks"]["intent_ok"]["pct"] is None
    assert summary["latency_avg_s"] == 2.0  # errors are left out of latency
    assert run_eval._percentile([float(i) for i in range(1, 21)], 95) == 19.0


def test_providers_never_expose_aws_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "bedrock")
    monkeypatch.setattr(
        settings, "bedrock_model_id", "arn:aws:bedrock:eu-central-1:123456789012:inference-profile/eu.model-x"
    )
    monkeypatch.setattr(settings, "bedrock_kb_id", "KBSECRET123")
    monkeypatch.setattr(settings, "bedrock_guardrail_id", "GRSECRET456")
    text = str(run_eval.providers())
    assert "eu.model-x" in text
    assert "123456789012" not in text and "KBSECRET123" not in text and "GRSECRET456" not in text


# ---------- throttling retries ----------

GREETING = {"intent": "small_talk", "collection": "none", "status": "answered", "guard": "allow"}


class FlakyGraph:
    """Fails (or logs a throttling fallback) for the first `bad` calls, then answers a greeting."""

    def __init__(self, bad: int, mode: str) -> None:
        self.bad = bad
        self.mode = mode
        self.calls = 0

    async def ainvoke(self, state, config=None):
        import logging

        self.calls += 1
        if self.calls <= self.bad:
            if self.mode == "error":
                raise RuntimeError("ThrottlingException: Too many requests")
            # what a node does when Bedrock throttles it: log and fall back
            logging.getLogger("app.chat.ai.nodes.route").warning(
                "LLM router failed (ThrottlingException); fallback"
            )
        return {
            "route": {"intent": "small_talk"},
            "collection": None,
            "status": "answered",
            "guard": {"decision": "allow"},
            "answer": "Բարև",
        }


@pytest.mark.parametrize("mode", ["error", "logged_fallback"])
async def test_throttled_case_is_retried_and_then_scored(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    flaky = FlakyGraph(bad=1, mode=mode)
    monkeypatch.setattr(run_eval, "graph", flaky)
    result = await run_eval.run_case(case(**GREETING), run=1, retries=2, backoff=0)
    assert flaky.calls == 2
    assert result.attempts == 2
    assert result.throttled is False
    assert result.passed is True
    assert run_eval._outcome(result) == "pass (retried 1x)"


async def test_still_throttled_case_is_not_scored(monkeypatch: pytest.MonkeyPatch) -> None:
    flaky = FlakyGraph(bad=99, mode="error")
    monkeypatch.setattr(run_eval, "graph", flaky)
    throttled = await run_eval.run_case(case(**GREETING), run=1, retries=2, backoff=0)
    assert flaky.calls == 3 and throttled.attempts == 3 and throttled.throttled

    monkeypatch.setattr(run_eval, "graph", FlakyGraph(bad=0, mode="error"))
    ok = await run_eval.run_case(case(**GREETING), run=1, retries=2, backoff=0)
    summary = run_eval.totals([throttled, ok])
    assert summary["runs"] == 2 and summary["scored"] == 1 and summary["throttled"] == 1
    assert summary["passed"] == 1 and summary["pass_rate_pct"] == 100.0  # throttling is not a failure
    assert summary["retried"] == 1
    assert summary["checks"]["status_ok"] == {"passed": 1, "total": 1, "pct": 100.0}
    assert run_eval._outcome(throttled) == "THROTTLED (retried 2x)"


async def test_other_errors_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        calls = 0

        async def ainvoke(self, state, config=None):
            Broken.calls += 1
            raise ValueError("bad response")

    monkeypatch.setattr(run_eval, "graph", Broken())
    result = await run_eval.run_case(case(**GREETING), run=1, retries=2, backoff=0)
    assert Broken.calls == 1 and result.attempts == 1 and not result.throttled and result.error


# ---------- reranking metrics and comparison ----------

SLEEP_P2 = {"title": "Երեխայի քնի ուղեցույց", "page": 2}


def test_source_rank_and_retrieval_metrics() -> None:
    passages = [
        {"source_title": "Զայրույթի պոռթկումներ", "page": None, "text": "abc"},
        {"source_title": "Երեխայի քնի ուղեցույց", "page": 2, "text": "defgh"},
    ]
    assert run_eval.source_rank([SLEEP_P2], passages, "source_title") == 2
    assert run_eval.source_rank([{"title": "Other"}], passages, "source_title") is None

    final = {**FINAL, "passages": passages, "prompt_versions": {"answer": "v1"}}
    m = run_eval.retrieval_metrics(case(sources=[SLEEP_P2]), final, top_n=5)
    assert (m["rank"], m["hit_at_1"], m["hit_at_n"], m["rr"]) == (2, False, True, 0.5)
    assert (m["context_passages"], m["context_chars"]) == (2, 8)
    assert m["rerank_called"] is False and m["rank_candidates"] is None

    not_covered = run_eval.retrieval_metrics(case(sources=[]), {**FINAL, "passages": []}, top_n=5)
    assert not_covered["rr"] is None and not_covered["context_passages"] is None  # answer model didn't run


def test_retrieval_metrics_with_rerank_info() -> None:
    final = {
        **FINAL,
        "passages": [{"source_title": "Երեխայի քնի ուղեցույց", "page": 2, "text": "x", "rerank_score": 0.9}],
        "rerank": {
            "provider": "bedrock",
            "used": True,
            "latency_ms": 120,
            "before": [
                {"title": "Զայրույթի պոռթկումներ", "page": None},
                {"title": "Երեխայի քնի ուղեցույց", "page": 1},
                {"title": "Երեխայի քնի ուղեցույց", "page": 2},
            ],
        },
        "review_flags": [],
    }
    m = run_eval.retrieval_metrics(case(sources=[SLEEP_P2]), final, top_n=5)
    assert m["rank"] == 1 and m["rank_candidates"] == 3
    assert m["rerank_called"] and m["rerank_used"] and m["rerank_latency_ms"] == 120


def _result(case_id: str, passed: bool, rr: float | None, **metrics) -> object:
    checks = dict.fromkeys(run_eval.CHECKS)
    checks["status_ok"] = passed
    return run_eval.Result(
        case_id,
        1,
        passed,
        checks,
        1.0,
        actual={"status": "answered", "passages": [], "citations": [], "rerank": None},
        expected={"status": "answered", "sources": [SLEEP_P2]},
        metrics={"rr": rr, "hit_at_1": rr == 1.0, "hit_at_n": bool(rr), **metrics},
    )


def test_case_change_prefers_pass_fail_then_rank() -> None:
    assert run_eval.case_change(_result("a", False, 1.0), _result("a", True, 0.5)) == 1
    assert run_eval.case_change(_result("a", True, 0.5), _result("a", False, 1.0)) == -1
    assert run_eval.case_change(_result("a", True, 0.5), _result("a", True, 1.0)) == 1
    assert run_eval.case_change(_result("a", True, 1.0), _result("a", True, 0.5)) == -1
    assert run_eval.case_change(_result("a", True, None), _result("a", True, None)) == 0


def test_comparison_report(tmp_path: Path) -> None:
    off = [_result("better", False, 0.5), _result("worse", True, 1.0), _result("same", True, 1.0)]
    on = [
        _result("better", True, 1.0, rerank_called=True),
        _result("worse", True, 0.5, rerank_called=True),
        _result("same", True, 1.0, rerank_called=True, rerank_error=True),
    ]
    throttled = _result("skip", True, 1.0)
    throttled.throttled = True
    providers = {
        "retrieve_top_k": 5,
        "retrieve_min_score": 0.3,
        "rerank": "bedrock (cohere.rerank-v3-5:0)",
        "retrieve_candidates": 20,
        "rerank_top_n": 5,
        "rerank_min_score": 0.1,
    }
    meta = {
        "started": "2026-12-05 12:00",
        "git": {"sha": "abc1234", "dirty": False},
        "cases": 4,
        "repeat": 1,
        "providers_off": providers,
        "providers_on": providers,
        "prompt_versions": {"system_hy.md": "v1"},
    }
    path = tmp_path / "compare.md"
    compared = run_eval.write_comparison(path, meta, [*off, throttled], [*on, _result("skip", True, 1.0)])
    text = path.read_text(encoding="utf-8")
    assert "| metric | off | on | change |" in text
    assert "| MRR (expected source) | 0.833 | 0.833 | 0 |" in text
    assert "| retrieval_hit@1 % | 66.7 | 66.7 | 0 |" in text
    assert "| pass rate % | 66.7 | 100.0 | +33.3 pp |" in text
    assert "## Improved with reranking (1)" in text and "#### better" in text
    assert "## Worse with reranking (1)" in text and "#### worse" in text
    assert "excluded (throttled in one mode): skip" in text
    assert "1: same (vector order used)" in text
    assert "3 rerank call(s)" in text and "per query" in text
    assert compared["on"]["retrieval"]["rerank_errors"] == 1


def test_apply_rerank_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "rerank_provider", "none")
    monkeypatch.setattr(settings, "knowledge_provider", "fake")
    run_eval.apply_rerank_mode("on")
    assert settings.rerank_provider == "fake"  # fake KB: never AWS
    run_eval.apply_rerank_mode("off")
    assert settings.rerank_provider == "none"
    monkeypatch.setattr(settings, "knowledge_provider", "bedrock")
    monkeypatch.setattr(settings, "aws_region", "us-east-1")
    monkeypatch.setattr(settings, "rerank_model_arn", "")
    monkeypatch.setattr(run_eval, "_CONFIGURED_RERANK", "none")
    run_eval.apply_rerank_mode("on")
    assert settings.rerank_provider == "llm"  # default when .env doesn't pick bedrock / llm
    run_eval.apply_rerank_mode("on", "bedrock")
    assert settings.rerank_provider == "bedrock"
    assert settings.rerank_model_arn == "arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0"
    monkeypatch.setattr(run_eval, "_CONFIGURED_RERANK", "bedrock")
    run_eval.apply_rerank_mode("on")
    assert settings.rerank_provider == "bedrock"  # the configured one


async def test_both_modes_with_fake_providers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "rerank_provider", "none")
    monkeypatch.setattr(get_settings(), "rerank_min_score", 0.0)
    sleep_case = run_eval.Case(
        id="sleep",
        question="Ինչպե՞ս օգնել 2 տարեկան երեխային քնել",
        language="hy",
        expected={
            "status": "answered",
            "sources": [{"title": "Փորձնական աղբյուր․ Երեկոյան քնի ծես", "page": 1}],
        },
    )
    results = {}
    for mode in ("off", "on"):
        run_eval.apply_rerank_mode(mode)
        results[mode] = await run_eval.run_case(sleep_case, run=1)
        results[mode].rerank = mode
    assert results["off"].metrics["rank"] == 1 and not results["off"].actual["rerank"]
    assert results["on"].actual["rerank"]["provider"] == "fake"
    assert results["on"].metrics["rerank_called"] is False  # fake: no Bedrock call counted
    assert results["on"].metrics["context_passages"] == 2
