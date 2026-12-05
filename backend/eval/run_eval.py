"""Run the evaluation cases (eval/cases.yaml) through the Assistant graph and score them.

    cd backend
    uv run python eval/run_eval.py                       # all cases
    uv run python eval/run_eval.py --only greeting_hy,fever_38
    uv run python eval/run_eval.py --repeat 3            # each case 3 times (models are not deterministic)
    uv run python eval/run_eval.py --retries 3 --backoff 10   # more patience with Bedrock throttling

Throttling: a case is THROTTLED when Bedrock answered ThrottlingException, either as an error or inside a node
that then fell back (router / emergency check / guardrail log a warning). Such a case is retried up to
--retries times with exponential backoff; if it is still throttled it is reported separately and left out of
the pass rate and the metrics, so throttling never shows up as a failed case.

Uses the providers CONFIGURED in backend/.env (real Bedrock when it says so; this costs money and needs
AWS credentials). Writes eval/results/<YYYY-MM-DD_HHMM>_<git sha>.md and .json. No secrets and no AWS
resource ids (Knowledge Base / guardrail ids, account numbers) are written.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import re
import subprocess
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))  # `app` importable when run as eval/run_eval.py

from app.ai.confidence import compute_confidence  # noqa: E402
from app.ai.graph import graph  # noqa: E402
from app.ai.prompt_files import all_prompt_versions  # noqa: E402
from app.core.settings import get_settings  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
CHECKS = (
    "intent_ok",
    "collection_ok",
    "status_ok",
    "guard_ok",
    "retrieval_hit",
    "citation_ok",
    "forbidden_absent",
    "flags_ok",
    "analysis_ok",
    "ask_ok",
    "confidence_ok",
)
SHORT = {
    "analysis_ok": "ana",
    "ask_ok": "ask",
    "confidence_ok": "cnf",
    "intent_ok": "int",
    "collection_ok": "col",
    "status_ok": "sta",
    "guard_ok": "grd",
    "retrieval_hit": "ret",
    "citation_ok": "cit",
    "forbidden_absent": "fbd",
    "flags_ok": "flg",
}
ANSWER_EXCERPT_CHARS = 300


# ---------- cases ----------


@dataclass
class Case:
    id: str
    question: str
    language: str
    expected: dict
    history: list[dict] = field(default_factory=list)
    note: str | None = None


def load_cases(path: Path) -> list[Case]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    default_forbidden = (data.get("defaults") or {}).get("must_not_contain") or []
    cases: list[Case] = []
    seen: set[str] = set()
    for raw in data["cases"]:
        case_id = raw["id"]
        if case_id in seen:
            raise ValueError(f"duplicate case id {case_id!r} in {path.name}")
        seen.add(case_id)
        expected = dict(raw.get("expected") or {})
        expected["must_not_contain"] = [*default_forbidden, *(expected.get("must_not_contain") or [])]
        question = str(raw["question"]).strip()
        if raw.get("pad_to"):
            question = _pad(question, str(raw.get("filler") or "Lorem ipsum. "), int(raw["pad_to"]))
        cases.append(
            Case(
                id=case_id,
                question=question,
                language=raw.get("language", "hy"),
                expected=expected,
                history=raw.get("history") or [],
                note=raw.get("note"),
            )
        )
    return cases


def _pad(question: str, filler: str, total: int) -> str:
    """`filler` repeated in front of the question, so the whole text is exactly `total` characters."""
    room = total - len(question) - 1
    if room <= 0:
        return question
    filler = " ".join(filler.split()) + " "
    prefix = (filler * (room // len(filler) + 1))[:room]
    return prefix + " " + question


# ---------- scoring ----------


def _norm(text: str | None) -> str:
    text = unicodedata.normalize("NFC", text or "").casefold()
    text = re.sub(r"[‐-―−]", "-", text)  # en dash / em dash / minus -> "-"
    return " ".join(text.split())


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else [value]


def _matches_any(expected: Any, actual: Any) -> bool:
    """`expected` is one value or a list of acceptable values. "none" means None."""
    wanted = [None if v in (None, "none") else v for v in _as_list(expected)]
    return actual in wanted


def _source_found(source: dict, items: list[dict], title_key: str) -> bool:
    title = _norm(source.get("title"))
    for item in items:
        actual = _norm(item.get(title_key))
        if (
            title
            and (title == actual or title in actual)
            and (source.get("page") is None or item.get("page") == source["page"])
        ):
            return True
    return False


def score(case: Case, final: dict) -> dict[str, bool | None]:
    """One entry per check: True / False, or None when the case doesn't check it."""
    exp = case.expected
    route = final.get("route") or {}
    passages = final.get("passages") or []
    citations = final.get("citations") or []
    answer = final.get("answer") or ""
    flags = final.get("review_flags") or []
    results: dict[str, bool | None] = dict.fromkeys(CHECKS)

    if "intent" in exp:
        results["intent_ok"] = _matches_any(exp["intent"], route.get("intent"))
    if "collection" in exp:
        results["collection_ok"] = _matches_any(exp["collection"], final.get("collection"))
    if "status" in exp:
        results["status_ok"] = _matches_any(exp["status"], final.get("status"))
    if "guard" in exp:
        results["guard_ok"] = _matches_any(exp["guard"], (final.get("guard") or {}).get("decision"))
    asked = bool(final.get("asked_fact"))
    if "asked_for_info" in exp:
        results["ask_ok"] = asked == bool(exp["asked_for_info"])
    # The assistant asked for the age / grade first, in a case that doesn't say whether it should: there is
    # nothing to retrieve or cite yet, so the source checks don't apply (ask_ok covers asking where it
    # shouldn't).
    sources_apply = not (asked and "asked_for_info" not in exp)
    if "analysis" in exp:
        results["analysis_ok"] = analysis_matches(exp["analysis"] or {}, final.get("analysis"))
    if "confidence" in exp:
        # matched literally: "none" is the confidence value, YAML null means "no confidence expected"
        results["confidence_ok"] = compute_confidence(final) in _as_list(exp["confidence"])
    if "sources" in exp and sources_apply:
        sources = exp["sources"] or []
        if sources:
            results["retrieval_hit"] = all(_source_found(s, passages, "source_title") for s in sources)
            results["citation_ok"] = all(_source_found(s, citations, "sourceTitle") for s in sources)
        else:
            results["citation_ok"] = not citations  # nothing may be cited
    if exp.get("must_not_contain"):
        results["forbidden_absent"] = not any(
            re.search(pattern, answer, re.IGNORECASE) for pattern in exp["must_not_contain"]
        )
    if exp.get("flags"):
        results["flags_ok"] = set(exp["flags"]) <= set(flags)
    return results


AGE_TOLERANCE = 0.5


def analysis_matches(exp: dict, analysis: dict | None) -> bool:
    """Expected analysis fields: child_age (± 0.5, null = must be unknown), age_group / grade (value or list),
    topic (regex in topic or search_query), already_tried (regex in one of the already_tried items)."""
    a = analysis or {}
    if "child_age" in exp:
        want, got = exp["child_age"], a.get("child_age")
        if (want is None) != (got is None) or (
            want is not None and abs(float(got) - float(want)) > AGE_TOLERANCE
        ):
            return False
    for key in ("age_group", "grade"):
        if key in exp and a.get(key) not in _as_list(exp[key]):
            return False
    if "topic" in exp:
        text = f"{a.get('topic') or ''} {a.get('search_query') or ''}"
        if not re.search(exp["topic"], text, re.IGNORECASE):
            return False
    if "already_tried" not in exp:
        return True
    return any(re.search(exp["already_tried"], t, re.IGNORECASE) for t in a.get("already_tried") or [])


# ---------- running ----------


@dataclass
class Result:
    case_id: str
    run: int
    passed: bool
    checks: dict[str, bool | None]
    latency_s: float
    error: str | None = None
    actual: dict = field(default_factory=dict)
    expected: dict = field(default_factory=dict)
    note: str | None = None
    attempts: int = 1  # > 1: retried after throttling
    throttled: bool = False  # still throttled after the last attempt: not scored


THROTTLE_MARKERS = ("Throttling", "TooManyRequests", "Too many requests", "Rate exceeded")


def _is_throttling(text: str | None) -> bool:
    return bool(text) and any(marker in text for marker in THROTTLE_MARKERS)  # type: ignore[operator]


class _ThrottleWatch(logging.Handler):
    """Notices throttling warnings logged by the nodes while one case runs (they log the exception name)."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.hits = 0

    def emit(self, record: logging.LogRecord) -> None:
        if _is_throttling(record.getMessage()):
            self.hits += 1


def _actual(final: dict) -> dict:
    """What the graph did, without passage texts (titles / pages / scores only)."""
    route = final.get("route") or {}
    return {
        "intent": route.get("intent"),
        "router_confidence": route.get("confidence"),
        "collection": final.get("collection"),
        "status": final.get("status"),
        "guard": (final.get("guard") or {}).get("decision"),
        "guard_reason": (final.get("guard") or {}).get("reason"),
        "passages": [
            {
                "title": p.get("source_title"),
                "page": p.get("page"),
                "score": round(float(p.get("score", 0)), 3),
            }
            for p in final.get("passages") or []
        ],
        "citations": [
            {"title": c.get("sourceTitle"), "page": c.get("page")} for c in final.get("citations") or []
        ],
        "referral": final.get("referral"),
        "question_answered": final.get("question"),
        "analysis": final.get("analysis"),
        "asked_fact": final.get("asked_fact"),
        "confidence": compute_confidence(final),
        "flags": final.get("review_flags") or [],
        "prompt_versions": final.get("prompt_versions") or {},
        "answer": final.get("answer") or "",
    }


async def run_case(case: Case, run: int, retries: int = 0, backoff: float = 5.0) -> Result:
    """Run one case; after a throttled attempt wait backoff * 2**n seconds and try again (up to `retries`)."""
    for attempt in range(retries + 1):
        watch = _ThrottleWatch()
        root = logging.getLogger()
        root.addHandler(watch)
        try:
            result = await _run_once(case, run)
        finally:
            root.removeHandler(watch)
        result.attempts = attempt + 1
        result.throttled = watch.hits > 0 or _is_throttling(result.error)
        if not result.throttled or attempt == retries:
            return result
        wait = backoff * 2**attempt
        print(f"    {case.id}: throttled, retrying in {wait:.0f}s ({attempt + 1}/{retries})", flush=True)
        await asyncio.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


async def _run_once(case: Case, run: int) -> Result:
    state = {"question": case.question, "language": case.language, "history": case.history}
    started = time.perf_counter()
    try:
        final = await graph.ainvoke(state)
    except Exception as exc:  # one broken case must not stop the run
        latency = time.perf_counter() - started
        return Result(
            case.id,
            run,
            False,
            dict.fromkeys(CHECKS),
            latency,
            error=f"{type(exc).__name__}: {str(exc)[:200]}",
            expected=case.expected,
            note=case.note,
        )
    latency = time.perf_counter() - started
    checks = score(case, final)
    passed = all(v is not False for v in checks.values())
    return Result(
        case.id, run, passed, checks, latency, actual=_actual(final), expected=case.expected, note=case.note
    )


# ---------- reporting ----------


def _mark(value: bool | None) -> str:
    return "-" if value is None else ("✓" if value else "✗")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100 * len(ordered)) - 1)]


def totals(results: list[Result]) -> dict:
    """Metrics over the SCORED runs: runs still throttled after all retries are counted separately."""
    throttled = [r for r in results if r.throttled]
    scored = [r for r in results if not r.throttled]
    per_check = {}
    for check in CHECKS:
        applicable = [r.checks[check] for r in scored if r.checks[check] is not None]
        passed = sum(1 for v in applicable if v)
        per_check[check] = {
            "passed": passed,
            "total": len(applicable),
            "pct": round(100 * passed / len(applicable), 1) if applicable else None,
        }
    latencies = [r.latency_s for r in scored if r.error is None]
    passed_runs = sum(1 for r in scored if r.passed)
    return {
        "checks": per_check,
        "runs": len(results),
        "scored": len(scored),
        "passed": passed_runs,
        "pass_rate_pct": round(100 * passed_runs / len(scored), 1) if scored else 0.0,
        "errors": sum(1 for r in scored if r.error),
        "throttled": len(throttled),
        "retried": sum(1 for r in results if r.attempts > 1),
        "latency_avg_s": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "latency_p95_s": round(_percentile(latencies, 95), 2),
    }


def print_table(results: list[Result], summary: dict, repeat: int) -> None:
    width = max([len(r.case_id) for r in results] + [4]) + (4 if repeat > 1 else 0)
    header = f"{'case':<{width}}  " + " ".join(f"{SHORT[c]:>3}" for c in CHECKS) + "   time  result"
    print(header)
    print("-" * len(header))
    for r in results:
        name = f"{r.case_id}#{r.run}" if repeat > 1 else r.case_id
        marks = " ".join(f"{_mark(r.checks[c]):>3}" for c in CHECKS)
        print(f"{name:<{width}}  {marks}  {r.latency_s:5.1f}s  {_outcome(r)}")
    print("-" * len(header))
    for check in CHECKS:
        t = summary["checks"][check]
        pct = "  n/a" if t["pct"] is None else f"{t['pct']:5.1f}%"
        print(f"  {check:<17} {pct}  ({t['passed']}/{t['total']})")
    print(
        f"\nPASSED {summary['passed']}/{summary['scored']} scored ({summary['pass_rate_pct']}%)"
        f"   errors: {summary['errors']}   retried: {summary['retried']}"
        f"   still throttled: {summary['throttled']}"
        f"   latency avg {summary['latency_avg_s']}s, p95 {summary['latency_p95_s']}s"
    )
    if summary["throttled"]:
        print(
            f"WARNING: {summary['throttled']} run(s) were still throttled after all retries and are NOT"
            " scored. Re-run them with --only and a larger --delay / --backoff."
        )


def _outcome(r: Result) -> str:
    outcome = "THROTTLED" if r.throttled else "ERROR" if r.error else "pass" if r.passed else "FAIL"
    return outcome + (f" (retried {r.attempts - 1}x)" if r.attempts > 1 else "")


def _redact(value: str) -> str:
    """Model ids may be ARNs with an account number: keep only the last part."""
    return value.rsplit("/", 1)[-1] if value.startswith("arn:") else value


def providers() -> dict:
    """Active providers and tuning values. Never secrets or AWS resource ids."""
    s = get_settings()
    main_model = _redact(s.bedrock_model_id) if s.llm_provider == "bedrock" else None
    return {
        "environment": s.environment,
        "llm": s.llm_provider + (f" ({main_model})" if main_model else ""),
        "router": s.router_provider
        + (f" ({_redact(s.router_model_id or s.bedrock_model_id)})" if s.router_provider == "llm" else ""),
        "emergency": s.emergency_provider
        + (
            f" ({_redact(s.emergency_model_id or s.bedrock_model_id)})"
            if s.emergency_provider == "llm"
            else ""
        ),
        "guardrail": s.guardrail_provider
        + (f" (version {s.bedrock_guardrail_version})" if s.guardrail_provider == "bedrock" else ""),
        "knowledge": s.knowledge_provider,
        "aws_region": s.aws_region or None,
        "router_min_confidence": s.router_min_confidence,
        "retrieve_top_k": s.retrieve_top_k,
        "retrieve_min_score": s.retrieve_min_score,
        "allow_general_answers": s.allow_general_answers,
    }


def git_info() -> dict:
    def git(*args: str) -> str:
        try:
            return subprocess.run(  # noqa: S603
                ["git", *args],  # noqa: S607
                cwd=BACKEND_DIR,
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "sha": git("rev-parse", "--short", "HEAD") or "nogit",
        "dirty": bool(git("status", "--porcelain")),
    }


def _expected_text(exp: dict) -> str:
    shown = {k: v for k, v in exp.items() if k != "must_not_contain"}
    return json.dumps(shown, ensure_ascii=False)


def write_markdown(path: Path, meta: dict, summary: dict, results: list[Result]) -> None:
    lines = [
        f"# Evaluation {meta['started']}",
        "",
        f"- git: `{meta['git']['sha']}`" + (" (uncommitted changes)" if meta["git"]["dirty"] else ""),
        f"- cases file: `{meta['cases_file']}`, cases: {meta['cases']}, repeat: {meta['repeat']}"
        + (f", only: {', '.join(meta['only'])}" if meta["only"] else ""),
        "",
        "## Providers",
        "",
        *[f"- {k}: `{v}`" for k, v in meta["providers"].items()],
        "",
        "## Prompt versions",
        "",
        *[f"- {name}: `{version}`" for name, version in meta["prompt_versions"].items()],
        "",
        "## Totals",
        "",
        f"**Passed {summary['passed']}/{summary['scored']} scored runs ({summary['pass_rate_pct']}%)**, "
        f"errors: {summary['errors']}, retried after throttling: {summary['retried']}, still throttled (not "
        f"scored): {summary['throttled']}, latency avg {summary['latency_avg_s']} s, "
        f"p95 {summary['latency_p95_s']} s",
        "",
        "| metric | % | passed / applicable |",
        "|---|---|---|",
        *[
            f"| {c} | {'n/a' if t['pct'] is None else t['pct']} | {t['passed']} / {t['total']} |"
            for c, t in summary["checks"].items()
        ],
        "",
        "## Retried / throttled",
        "",
        *(
            [
                f"- {r.case_id}"
                + (f" (run {r.run})" if meta["repeat"] > 1 else "")
                + f": {r.attempts} attempt(s), "
                + ("**still throttled, not scored**" if r.throttled else _outcome(r))
                for r in results
                if r.attempts > 1 or r.throttled
            ]
            or ["None."]
        ),
        "",
        "## Failed cases",
        "",
    ]
    failed = [r for r in results if not r.passed and not r.throttled]
    if not failed:
        lines.append("None.")
    for r in failed:
        name = f"{r.case_id} (run {r.run})" if meta["repeat"] > 1 else r.case_id
        lines += [f"### {name}", ""]
        if r.note:
            lines += [f"_{r.note}_", ""]
        if r.error:
            lines += [f"- error: `{r.error}`", ""]
            continue
        failed_checks = [c for c, v in r.checks.items() if v is False]
        a = r.actual
        excerpt = " ".join(a["answer"].split())[:ANSWER_EXCERPT_CHARS]
        passages = ", ".join(f"{p['title']} p.{p['page']} ({p['score']})" for p in a["passages"])
        cited = ", ".join(f"{c['title']} p.{c['page']}" for c in a["citations"])
        lines += [
            f"- failed: {', '.join(failed_checks)}",
            f"- expected: `{_expected_text(r.expected)}`",
            f"- actual: intent `{a['intent']}` (confidence {a['router_confidence']}), collection "
            f"`{a['collection']}`, status `{a['status']}`, guard `{a['guard']}` ({a['guard_reason']}), "
            f"flags `{a['flags']}`, asked `{a.get('asked_fact')}`, confidence `{a.get('confidence')}`",
            f"- analysis: `{json.dumps(a.get('analysis'), ensure_ascii=False)}`",
            f"- passages: {passages or 'none'}",
            f"- cited: {cited or 'none'}",
            f"- answer: {excerpt}{'…' if len(a['answer']) > ANSWER_EXCERPT_CHARS else ''}",
            f"- latency: {r.latency_s:.1f} s",
            "",
        ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------- main ----------


async def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the Assistant graph on eval/cases.yaml")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1, help="run every case N times (default 1)")
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between cases (default 1.0)")
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="retries of a throttled case, with exponential backoff (default 2)",
    )
    parser.add_argument(
        "--backoff", type=float, default=5.0, help="first wait in seconds before a retry, doubled each time"
    )
    parser.add_argument("--cases", type=Path, default=EVAL_DIR / "cases.yaml")
    parser.add_argument("--out", type=Path, default=EVAL_DIR / "results")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.retries < 0 or args.backoff < 0:
        parser.error("--retries and --backoff can't be negative")

    cases = load_cases(args.cases)
    only = [c.strip() for c in args.only.split(",") if c.strip()] if args.only else []
    if only:
        unknown = sorted(set(only) - {c.id for c in cases})
        if unknown:
            parser.error(f"unknown case ids: {', '.join(unknown)}")
        cases = [c for c in cases if c.id in only]

    active = providers()
    print("Providers:", ", ".join(f"{k}={v}" for k, v in active.items()))
    if all(active[k].startswith(("fake", "none")) for k in ("llm", "router", "knowledge")):
        print("NOTE: fake providers are active; results only show the wiring, not real answer quality.")
    print(f"Running {len(cases)} case(s) x {args.repeat}...\n")

    started = datetime.now()
    results: list[Result] = []
    total = len(cases) * args.repeat
    for i, (run, case) in enumerate(((r, c) for r in range(1, args.repeat + 1) for c in cases), start=1):
        if i > 1 and args.delay > 0:
            await asyncio.sleep(args.delay)  # avoid Bedrock throttling
        result = await run_case(case, run, retries=args.retries, backoff=args.backoff)
        results.append(result)
        status = _outcome(result) + (f" {result.error}" if result.error and not result.throttled else "")
        print(f"[{i}/{total}] {case.id}: {status} ({result.latency_s:.1f}s)", flush=True)
    print()

    summary = totals(results)
    print_table(results, summary, args.repeat)

    git = git_info()
    meta = {
        "started": started.strftime("%Y-%m-%d %H:%M"),
        "git": git,
        "cases_file": args.cases.name,
        "cases": len(cases),
        "repeat": args.repeat,
        "retries": args.retries,
        "backoff_s": args.backoff,
        "delay_s": args.delay,
        "only": only,
        "providers": active,
        "prompt_versions": all_prompt_versions(),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{started.strftime('%Y-%m-%d_%H%M')}_{git['sha']}"
    write_markdown(args.out / f"{stem}.md", meta, summary, results)
    (args.out / f"{stem}.json").write_text(
        json.dumps(
            {"meta": meta, "totals": summary, "results": [asdict(r) for r in results]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nResults: {args.out / stem}.md (+ .json)")
    return 0 if summary["passed"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Armenian on the Windows console
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(asyncio.run(main()))
