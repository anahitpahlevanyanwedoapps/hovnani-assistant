"""Search the Amazon Bedrock Knowledge Base (READ-ONLY). See docs/knowledge-contract.md for the metadata.

KNOWLEDGE_PROVIDER:
  "fake"    = canned Armenian passages for the parenting collection (no AWS)
  "bedrock" = bedrock-agent-runtime Retrieve, ALWAYS filtered by metadata `collection`; with
              RETRIEVE_AGE_FILTER and a known age group also by `age_group` in [that group, "all"] (labels
              from app/knowledge/labels.py), searched again without it when nothing is found
Errors / timeout -> a warning in the log and no passages (the graph then answers "not covered").
Reranking (RERANK_PROVIDER != "none"): the KB is asked for RETRIEVE_CANDIDATES results and the
RETRIEVE_MIN_SCORE filter is skipped, because the reranker (knowledge/rerank.py) decides what to keep.
Long questions: Retrieve has a query length limit, so the search query is the END of the question, at most
RETRIEVE_MAX_QUERY_CHARS (cut at a word boundary). If Retrieve still answers ValidationException, it is
retried once with RETRY_QUERY_CHARS.

Credentials: the default AWS chain. IAM: bedrock:Retrieve on the knowledge base. No S3 permissions needed.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

from app.chat.ai.state import Passage
from app.core.settings import get_settings
from app.knowledge.labels import ALL_AGES

log = logging.getLogger(__name__)

SEARCH_TIMEOUT_SECONDS = 8
RETRY_QUERY_CHARS = 500
PAGE_KEY = "x-amz-bedrock-kb-document-page-number"
# set by our ingestion pipeline on every chunk file (Bedrock sets PAGE_KEY only for PDFs it parsed itself)
CHUNK_PAGE_KEY = "page"
CHUNK_ID_KEY = "x-amz-bedrock-kb-chunk-id"


@dataclass(frozen=True)
class SearchResult:
    # kept passages (score >= RETRIEVE_MIN_SCORE), best first; with reranking on: ALL candidates, unfiltered
    passages: list[Passage]
    failed: bool = False  # the search itself failed (AWS error / timeout)
    query_truncated: bool = False  # the question was too long, only its end was searched
    candidates: bool = False  # reranking is on: `passages` are unfiltered candidates for the reranker
    age_filter: str | None = None  # the age group the search was limited to (None = no label filter)
    age_filter_relaxed: bool = False  # nothing was found with it: these passages come from a search without


async def search(question: str, collection: str, k: int) -> list[Passage]:
    """Top-k passages of `collection` for the question, best first, without those below RETRIEVE_MIN_SCORE
    (with reranking on: RETRIEVE_CANDIDATES unfiltered candidates, see search_kb)."""
    return (await search_kb(question, collection, k)).passages


async def search_kb(question: str, collection: str, k: int, age_group: str | None = None) -> SearchResult:
    """Like search(), but also says whether the search failed (errors are logged, never raised).

    Reranking off: top `k`, without those below RETRIEVE_MIN_SCORE (unchanged behavior).
    Reranking on: RETRIEVE_CANDIDATES results, unfiltered (the reranker applies its own threshold).
    `age_group`: limit to chunks labelled with it or "all" (Bedrock only; the caller checks
    RETRIEVE_AGE_FILTER). No result with the filter -> the same search without it.
    """
    settings = get_settings()
    reranking = settings.rerank_provider != "none"
    if reranking:
        k = settings.retrieve_candidates
    query = search_query(question, settings.retrieve_max_query_chars)
    truncated = query != question.strip()
    relaxed = False
    if settings.knowledge_provider == "fake":
        age_group = None  # canned passages have no labels
    try:
        if settings.knowledge_provider == "fake":
            found = _fake_search(collection)
        else:
            try:
                found = await _search_bedrock(query, collection, k, age_group)
            except Exception as exc:
                shorter = search_query(query, RETRY_QUERY_CHARS)
                if not _is_validation_error(exc) or shorter == query:
                    raise
                log.warning(
                    "Knowledge Base rejected the query (ValidationException); retrying with a shorter one"
                )
                query = shorter
                found = await _search_bedrock(query, collection, k, age_group)
                truncated = True
            if age_group and not found:
                log.info("kb search: nothing labelled %s or all; searching without the age filter", age_group)
                found = await _search_bedrock(query, collection, k, None)
                relaxed = True
    except Exception as exc:
        code = _aws_error_code(exc)
        if "AccessDenied" in code or "AccessDenied" in type(exc).__name__:
            log.warning(
                "Knowledge Base search denied (%s): the AWS identity needs bedrock:Retrieve on KB %s",
                code or type(exc).__name__,
                settings.bedrock_kb_id,
            )
        else:
            log.warning("Knowledge Base search failed (%s %s); no passages", type(exc).__name__, code)
        return SearchResult(
            passages=[],
            failed=True,
            query_truncated=truncated,
            candidates=reranking,
            age_filter=age_group,
            age_filter_relaxed=relaxed,
        )

    kept = found if reranking else [p for p in found if p["score"] >= settings.retrieve_min_score]
    log.info(
        "kb search: collection=%s age_filter=%s results=%d kept=%d top_score=%.3f%s",
        collection,
        f"{age_group}{' (relaxed)' if relaxed else ''}" if age_group else "-",
        len(found),
        len(kept),
        max((p["score"] for p in found), default=0.0),
        " (rerank candidates, unfiltered)" if reranking else "",
    )
    return SearchResult(
        passages=kept,
        query_truncated=truncated,
        candidates=reranking,
        age_filter=age_group,
        age_filter_relaxed=relaxed,
    )


def search_query(question: str, max_chars: int) -> str:
    """The question itself, or its last `max_chars` characters starting at a word boundary.

    The end is kept because that's where the actual question usually is (after the background story).
    """
    text = question.strip()
    if len(text) <= max_chars:
        return text
    tail = text[-max_chars:]
    if not text[-max_chars - 1].isspace():  # the cut fell inside a word: drop that partial word
        parts = re.split(r"\s+", tail, maxsplit=1)
        tail = parts[1] if len(parts) == 2 and parts[1].strip() else tail
    return tail.strip()


def _is_validation_error(exc: Exception) -> bool:
    return "ValidationException" in (_aws_error_code(exc), type(exc).__name__)


async def _bedrock_search_async(
    query: str, collection: str, k: int, age_group: str | None = None
) -> list[Passage]:
    args = (query, collection, k, age_group) if age_group else (query, collection, k)
    return await asyncio.wait_for(asyncio.to_thread(_bedrock_search, *args), timeout=SEARCH_TIMEOUT_SECONDS)


async def _search_bedrock(query: str, collection: str, k: int, age_group: str | None) -> list[Passage]:
    # without a filter exactly the old call (search stubs in tests take three arguments)
    if age_group:
        return await _bedrock_search_async(query, collection, k, age_group)
    return await _bedrock_search_async(query, collection, k)


def retrieve_filter(collection: str, age_group: str | None = None) -> dict:
    """The Retrieve metadata filter: always the collection (never across collections), and with an age
    group only chunks labelled with it or "all"."""
    by_collection = {"equals": {"key": "collection", "value": collection}}
    if not age_group:
        return by_collection
    by_age = {"in": {"key": "age_group", "value": [age_group, ALL_AGES]}}
    return {"andAll": [by_collection, by_age]}


# ---------- Bedrock ----------


@lru_cache
def _client() -> Any:
    import boto3  # lazy: slow to import, not needed for the fake provider
    from botocore.config import Config

    return boto3.client(
        "bedrock-agent-runtime",
        region_name=get_settings().aws_region,
        config=Config(connect_timeout=5, read_timeout=SEARCH_TIMEOUT_SECONDS, retries={"max_attempts": 2}),
    )


def _bedrock_search(question: str, collection: str, k: int, age_group: str | None = None) -> list[Passage]:
    response = _client().retrieve(
        knowledgeBaseId=get_settings().bedrock_kb_id,
        retrievalQuery={"text": question},
        retrievalConfiguration={
            "vectorSearchConfiguration": {
                "numberOfResults": k,
                # never search across collections
                "filter": retrieve_filter(collection, age_group),
            }
        },
    )
    return [_to_passage(r, i, collection) for i, r in enumerate(response.get("retrievalResults", []))]


def _to_passage(result: dict, index: int, collection: str) -> Passage:
    md = result.get("metadata") or {}
    uri = (result.get("location") or {}).get("s3Location", {}).get("uri", "")
    page = _as_int(md.get(PAGE_KEY))
    if page is None:
        page = _as_int(md.get(CHUNK_PAGE_KEY))
    document_id = _as_str(md.get("document_id"))
    file_name = unquote(PurePosixPath(urlparse(uri).path).name) if uri else ""
    passage_id = _as_str(md.get(CHUNK_ID_KEY)) or f"{document_id or uri or 'doc'}:{page or 0}:{index}"
    return Passage(
        id=passage_id,
        text=(result.get("content") or {}).get("text", ""),
        source_title=_as_str(md.get("title")) or file_name or "Untitled",
        author=_as_str(md.get("author")),
        page=page,
        collection=_as_str(md.get("collection")) or collection,
        url=_as_str(md.get("url")),
        score=float(result.get("score") or 0.0),
    )


def _as_str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):  # KB metadata can be a list of strings
        return ", ".join(str(v) for v in value) or None
    return str(value)


def _as_int(value: Any) -> int | None:
    try:
        return int(float(value)) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _aws_error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code", ""))
    return ""


# ---------- fake ----------

_FAKE_PARENTING: list[Passage] = [
    Passage(
        id="fake-parenting-sleep-1",
        text=(
            "Փոքր երեխաների համար օգտակար է ամեն երեկո կրկնվող նույն ծեսը՝ լոգանք, պիժամա, կարճ գիրք և "
            "լույսերի մարում մոտավորապես նույն ժամին։ Կանխատեսելի հաջորդականությունը օգնում է երեխային "
            "հանգստանալ և ավելի հեշտ քնել։"
        ),
        source_title="Փորձնական աղբյուր․ Երեկոյան քնի ծես",
        author="Hovnani (sample)",
        page=1,
        collection="parenting",
        url=None,
        score=0.82,
    ),
    Passage(
        id="fake-parenting-sleep-2",
        text=(
            "Ինքնուրույն քնել սովորելու համար երեխային պառկեցրեք քնկոտ, բայց դեռ արթուն վիճակում։ Եթե նա "
            "արթնանում է, մոտեցեք կարճ և հանգիստ, առանց լույսը վառելու և առանց երկար խաղի։"
        ),
        source_title="Փորձնական աղբյուր․ Երեկոյան քնի ծես",
        author="Hovnani (sample)",
        page=2,
        collection="parenting",
        url=None,
        score=0.74,
    ),
]


def _fake_search(collection: str) -> list[Passage]:
    return [dict(p) for p in _FAKE_PARENTING] if collection == "parenting" else []  # type: ignore[misc]
