# Reranking

## Why

The Knowledge Base search compares the question and each passage as vectors. That is fast but rough: in the
evaluation, unrelated passages scored 0.48–0.52, as high as the right ones, so the answer model often got
off-topic passages and `RETRIEVE_MIN_SCORE` could not separate them. A reranker reads the question **together
with** each candidate and scores how useful it really is. It only looks at the ~20 candidates the search found.

## Flow

```
retrieve ── RETRIEVE_CANDIDATES (20) candidates, no RETRIEVE_MIN_SCORE filter
   │
rerank ──── score every candidate → keep the best RERANK_TOP_N (5) with score ≥ RERANK_MIN_SCORE (0.1)
   │          └─ any failure → vector order: first RERANK_TOP_N with vector score ≥ RETRIEVE_MIN_SCORE (+ rerank_error)
   ├─ nothing left → not_covered        (+ rerank_dropped_all when candidates existed)
   └─ passages → answer ([1..n] numbered in the NEW order) → output_check
```

With `RERANK_PROVIDER=none` (the default) `retrieve` asks for `RETRIEVE_TOP_K` with the vector threshold and
`rerank` changes nothing: exactly the behavior before reranking existed.

## Providers

| `RERANK_PROVIDER` | What | Needs |
|---|---|---|
| `none` | vector order only (default) | – |
| `fake` | word overlap, deterministic (tests / development; refused in production) | – |
| `llm` | a Bedrock chat model scores every candidate 0..1 with structured output ([`prompts/rerank.md`](../backend/app/chat/ai/prompts/rerank.md)); exactly one score per candidate index is required | `RERANK_MODEL_ID` (else `ROUTER_MODEL_ID`, else `BEDROCK_MODEL_ID`); no new IAM permission for those models; one extra model call per question (same Bedrock quota) |
| `bedrock` | Bedrock `Rerank` API with Cohere Rerank 3.5 (a cross-encoder, usually faster and cheaper per call) | `bedrock:Rerank` (Resource `*`) + `bedrock:InvokeModel` on the model ARN; Cohere is an AWS **Marketplace** model, so the account needs a valid payment method |

Code: [`app/chat/ai/knowledge/rerank.py`](../backend/app/chat/ai/knowledge/rerank.py) (providers, fallback) and
[`app/chat/ai/nodes/rerank.py`](../backend/app/chat/ai/nodes/rerank.py) (the graph node). Reranker query =
`analysis.search_query` + the question (≤ 1000 characters, the question keeps its end).

## Settings

| Setting | Default | |
|---|---|---|
| `RERANK_PROVIDER` | `none` | see above |
| `RERANK_MODEL_ID` | – | `llm` only |
| `RERANK_MODEL_ARN` | Cohere Rerank 3.5 in `AWS_REGION` | `bedrock` only |
| `RETRIEVE_CANDIDATES` | `20` | candidates asked from the KB when reranking is on |
| `RERANK_TOP_N` | `5` | passages sent to the answer model |
| `RERANK_MIN_SCORE` | `0.1` | candidates below are dropped |
| `RERANK_TIMEOUT_SECONDS` | `6` | the whole rerank call (`llm` measured at ~1.8 s for 8 candidates) |

## Failure behavior

Never fails the answer. Timeout, throttling, AccessDenied, a model-access / Marketplace error, a validation
error, or a malformed result (wrong count, missing / duplicate / unknown index) → a warning in the log, flag
`rerank_error`, and the **vector order** as before (first `RERANK_TOP_N` with vector score ≥ `RETRIEVE_MIN_SCORE`).
If the reranker works but scores every candidate below `RERANK_MIN_SCORE`, the user gets "not covered" and the
message gets `rerank_dropped_all` for review.

## How source references are preserved

The reranker only returns **indexes** into the list it was given (and scores). Each result is mapped back to a
copy of the original passage, so `id`, title, author, page, collection and url always come from the Knowledge
Base, never from the reranker. The kept passages replace `passages` in the state **before** the answer node, so
`[1]`, `[2]`… refer to the reranked order and citations point to the right title / page. Each passage also keeps
`vector_score` (and `score`) and gets `rerank_score`; neither is sent to the frontend `Citation`. Confidence uses
the rerank score when reranking was used (`high` = 2+ cited and best ≥ 0.5, `low` = best < `RERANK_MIN_SCORE` +
0.15), the vector score otherwise.

## Decision

- **Provider: `llm`.** `bedrock` (Cohere) cannot be used yet: the AWS account has no valid payment method, so
  the Marketplace subscription fails (`INVALID_PAYMENT_INSTRUMENT`). Switching later is one setting.
- **Default stays `none`** in the code and in the production template, so nothing changes until it is enabled
  per environment. Locally it is enabled with `RERANK_PROVIDER=llm`.
- **`RERANK_MIN_SCORE` stays 0.1** (permissive): in the first real test the right sleep-guide passages scored
  0.85–0.95 and unrelated screen-time passages 0.30–0.35, so 0.1 only drops clearly unrelated text. Raising it
  (e.g. 0.4) would also drop weakly related passages; decide that with an evaluation run.
- **On / off comparison (2026-12-12, 68 cases, real Bedrock, `llm` provider):**
  [`2026-12-12_1136_5e74a0f_rerank-compare.md`](../backend/eval/results/2026-12-12_1136_5e74a0f_rerank-compare.md).
  Expected source among the passages sent to the answer model 96.0 % → **100 %**, MRR 0.900 → 0.917, context
  3350 → 3042 characters; pass rate unchanged (92.6 %, the same 5 cases fail in both modes, none of them
  because of reranking); no rerank errors, no safety case changed. Cost: +32 % per question (≈ $0.0088 →
  $0.0116), p95 latency +2.3 s (rerank ≈ 1.4 s avg). Details and the per-case changes:
  [prompt-changes.md](prompt-changes.md). Rerun with
  `uv run python eval/run_eval.py --rerank both --delay 5 --retries 3 --backoff 10`.
