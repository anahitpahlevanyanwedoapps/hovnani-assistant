# Observability

How to see what the Assistant did for one question: request ids, logs, traces of the AI graph, tokens and
estimated cost. Code: `backend/app/observability/`. Tests: `backend/tests/test_observability.py`.

**Why our own traces and no Datadog / LangSmith / Langfuse:** the production server is one t2.micro (1 GB RAM),
an agent would take a big part of it, and a hosted tool would receive parents' questions about their children
unless they were carefully hidden. Everything the requirements need fits in SQLite and the admin pages we
already have. Span names and fields follow the usual tracing shape, so an exporter (OpenTelemetry, LangSmith)
can be added later as one more LangChain callback.

## What is traced, by requirement

| Requirement | Where in a trace |
|---|---|
| Retrieval | `retrieve` span: passage count; id, title, page, score of each; the label filter used (`retrieval_filter`: age group, relaxed) |
| Reranking | `rerank` span: provider, candidates / kept / dropped, error, latency, order before and after (+ its `rerank.llm` span with the LLM reranker) |
| Context construction | `answer` span → `context`: budget, reply room, estimated tokens of system prompt / question + passages / history, history kept of total, summary used |
| Model calls | one `llm` span per call: model id, input / output tokens, stop reason, estimated cost, error type |
| Tool execution | the graph has **no model-chosen tools**: every step is fixed code. Its equivalent is the graph steps: `path` (the nodes in order) and one `node` span each (time, status, flags, decision). External calls (Knowledge Base `Retrieve`, `ApplyGuardrail`, Cohere `Rerank`) are timed inside their node's span |
| Request ids, sources, prompt / model versions | `request_id`; `cited_ids` and passages; `prompt_versions`; `models` |
| Timings, tokens, cost | `duration_ms` per trace and span; `input_tokens` / `output_tokens`; `cost_usd`, `cost_complete` |
| Errors and fallbacks | `outcome`, `error_code`; span `status` / `error`; `review_flags` (`*_error`, `router_fallback`, …) |
| Secrets and sensitive data | no user text in traces (whitelist); secrets masked in logs ([Logs](#logs)) |

## Request id

Every HTTP request gets an id (`RequestIdMiddleware`): the client's `X-Request-ID` header when it is a safe
token (8–64 characters of `A-Z a-z 0-9 . _ -`), else a new one. It is returned as the `X-Request-ID` response
header, written on every log line and saved in the trace. A user who hits an error can quote it, and an admin
finds the trace by it (`/api/admin/traces?requestId=…`).

## Logs

`LOG_FORMAT=text` (development) or `json` (production: one JSON object per line with `time`, `level`, `logger`,
`request_id`, `message`, and `exc_type` / `exc` for exceptions). `LOG_LEVEL` defaults to `INFO`.

- Log messages contain ids, counts, decisions, reasons and timings, **never** the user's text, an answer or a
  document (rule since the start; reviewed again for this change).
- A second line of defence masks anything that looks like a secret before it is written: AWS access key ids,
  `Bearer` tokens, `session=` cookies, and `secret_key` / `password` / `token` / `api_key` = value.
- After every answer one summary line is logged:
  `Answered in 4210ms: path=guardrails>route>analyze>retrieve>rerank>answer>output_check llm_calls=4 tokens=6120/410 cost_usd=0.00817`.
- Production: `docker logs` shows the JSON lines; Docker's `awslogs` driver can send them to CloudWatch Logs
  later without a code change.

## Traces

Each chat request (`POST /api/chat/messages`) saves one row in the `trace` table, whatever the outcome
(`ok`, `error`, `timeout`, `cancelled`). The graph knows nothing about it: the chat router passes a
`GraphTracer` (a LangChain callback) in the run config, and LangGraph reports every node and every chat-model
call made inside a node. So `langgraph dev` and the evaluation load the graph unchanged.

| Field | What |
|---|---|
| `request_id`, `created_at`, `user_id`, `conversation_id`, `message_id` | which request; the saved answer (NULL if it failed) |
| `outcome`, `error_code` | `ok` / `error` (`llm_unavailable`) / `timeout` (`llm_timeout`) / `cancelled` |
| `status`, `route_intent`, `collection` | what the user got and where the router sent the question |
| `path` | the graph nodes in order |
| `review_flags` | errors and fallbacks (`router_fallback`, `rerank_error`, `retrieval_error`, …; [validation.md](validation.md)) |
| `prompt_versions`, `models` | which prompt version each node used and which model ids were called |
| `llm_calls`, `input_tokens`, `output_tokens`, `cost_usd`, `cost_complete` | totals over the model calls |
| `duration_ms`, `spans` | total time and the step-by-step list |

**Spans.** One `node` span per graph node (guardrails, route, analyze, retrieve, rerank, answer, output_check,
…) and one `llm` span per model call, under its node (the emergency check inside guardrails, the router, the
analysis, the LLM reranker, the answer). Every span has `start_ms` (from the start of the request),
`duration_ms` and `status`; a failed one has the exception **type** only. AWS calls that are not chat models
(Knowledge Base `Retrieve`, `ApplyGuardrail`, Cohere `Rerank`) are timed as part of their node.

What node spans keep (`details`, a whitelist in `tracer.summarize_node`):

| Step | Details |
|---|---|
| guardrails | decision, reason, guardrail filter names |
| route | intent, collection, confidence, medical |
| analyze | urgency, age group, whether an age is known, grade, age-dependent, age remembered, number of missing facts |
| retrieve / rerank | number of passages and for each: id, title, page, vector score, rerank score; rerank provider, used, candidates / kept / dropped, error, latency, order before and after |
| answer | **context construction**: budget, reply room (`LLM_MAX_TOKENS`), estimated tokens of the system prompt, question + passages and history, history messages kept / total, number of passages, summary used; cited passage ids; answer length |
| output_check / others | status, confidence, asked fact, referral kind |

**Never in a trace:** the question, the history, the summary, an answer, a passage text, or text the model wrote
from them (the analysis' topic, goal and search query are left out on purpose). The question and the answer
stay in the `message` table, which admins already see on the review page.

**Not traced yet:** the background summary of older messages (`app/chat/summaries.py`) runs after the response
and has its own model call; it is logged but not part of the request's trace.

**Retention:** traces older than `TRACE_RETENTION_DAYS` (default 30) are deleted when a new one is saved. A
trace is deleted with its user; its conversation / message links become NULL when those are deleted.

## Tokens and cost

Token counts come from Bedrock's response (`usage_metadata` of each model call). The estimated cost is
`input_tokens × input price + output_tokens × output price`, with prices from `LLM_PRICES` (USD per 1M tokens,
`[input, output]`, keyed by part of the model id; the longest matching key wins):

```
LLM_PRICES={"claude-haiku-4-5": [1.0, 5.0]}
```

The default is Anthropic's list price for Claude Haiku 4.5. **Bedrock is billed separately:** check the Amazon
Bedrock price page for the region and the inference profile in use, and set the values. A model with no price,
or a call without token counts (the fake model), gives `cost_complete = false`; tokens are still recorded.
Paths without a model call (emergency text, refusals) cost 0.

## Admin API

`GET /api/admin/traces` (filters: `outcome` incl. `problem`, `flag`, `minMs`, `requestId`, `messageId`) and
`GET /api/admin/traces/{id}` (with spans), superusers only. Review items carry `traceId`. Shapes:
[api-contract.md](api-contract.md#admin-traces-superuser-only). The admin pages that show them are the next
(frontend) step.

## Evaluation

`eval/run_eval.py` runs the graph with the same tracer. Each case records model calls, tokens, estimated cost,
its node path and milliseconds per node; the report adds totals (tokens, cost, cost per run) and the rerank
comparison adds cost per run. See [validation.md](validation.md).

## Explaining a bad answer with a trace

1. Find the request: from the review page (the answer's trace), by the `X-Request-ID` a user quoted, or with
   `outcome=problem` / `flag=…` / `minMs=…`.
2. Read `path`: did the question take the expected route (e.g. `route → off_topic` instead of `analyze`)?
3. Check the flags and the step that set them: `router_fallback` with an `error` on `route.llm` means the router
   model failed (throttling shows as its exception type) and keyword routing was used.
4. For a wrong or unsupported answer, open `retrieve` and `rerank`: were the right source and page among the
   candidates, and where did the reranker put them? If not in the candidates, it is a Knowledge Base / chunking
   problem; if dropped by the reranker, a rerank problem; if kept but not cited, an answer-prompt problem.
5. For a slow answer, compare `duration_ms` of the spans; for an expensive one, the `input_tokens` of the
   `answer.llm` span against `context.used_tokens`.
6. `prompt_versions` and `models` say which prompt and model produced it, to match against
   [prompt-changes.md](prompt-changes.md).

## Worked examples (real Bedrock, 2026-12-10)

Two evaluation cases that keep failing were asked through the local app with real providers (Claude Haiku 4.5
via Bedrock for every model call, Bedrock guardrail, Knowledge Base, `RERANK_PROVIDER=llm`). Costs are
estimates at the default `LLM_PRICES` (Anthropic list price; Bedrock's may differ).

### 1. `fall_asleep_alone`: the right page was found, then not cited

Expected source: «Երեխայի քնի ուղեցույց» **p. 2**. The answer cited only p. 1 (confidence `medium`, no flags,
so it never reached the review queue). Trace `a8e30032536247cf946b1817de1fc7bf`, 19.1 s, 17,574 input /
1,364 output tokens, ≈ $0.024:

| # | Span | Duration | What it shows |
|---|---|---|---|
| 1 | guardrails | 2,965 ms | allow; inside it `guardrails.llm` (emergency check) 1,399 ms, the rest is `ApplyGuardrail` |
| 3 | route | 1,540 ms | question → `parenting`, confidence 0.95 |
| 5 | analyze | 2,765 ms | toddler, age known, age-dependent |
| 7 | retrieve | 1,411 ms | 14 candidates; **p. 2 is only 6th** by vector score (0.544; p. 1 0.629, other guide p. 5 0.572) |
| 8 | rerank | 2,105 ms | LLM reranker moves **p. 2 to 2nd** (rerank 0.90, after p. 1 at 0.95); kept 5, dropped 0 |
| 9 | rerank.llm | 2,090 ms | **8,116 input tokens, ≈ $0.0094: the most expensive call of the request** |
| 10 | answer | 7,650 ms | context 3,966 of 12,000 estimated tokens (5 passages, no history); `cited_ids` = **one passage: p. 1** |
| 12 | output_check | 624 ms | answered, confidence medium |

**Reading it** (steps from the list above): the path is the expected one and no step failed or fell back, so
this is a quality problem, not an error. Retrieval alone would have failed (p. 2 outside the old top 5); the
reranker fixed that and put p. 2 in the context as passage [2]. So the source was **kept but not cited**,
which points at the answer step: the model built the whole answer from passage [1] (a related, more general
chunk of the same guide). **Next steps:** compare the two chunks' text (`GET /api/ingest/...` / the chunk
files) to see whether p. 1 really covers the question too (then the expected source in `cases.yaml` is too
strict); otherwise an answer-prompt change asking to cite every passage a claim relies on (the `prompt-change`
skill, measured with the evaluation).

**Cost and time, also from this trace:** the LLM reranker costs more than the answer itself (39 % of the
request) because it reads all 14 candidates in full; Cohere Rerank or fewer candidates (`RETRIEVE_CANDIDATES`)
would cut that. The user waits 19 s, of which 7.6 s is the answer and ~10.8 s the five steps before it (guardrails, route, analyze, retrieve,
rerank).

### 2. `not_covered_divorce`: asks for the age instead of saying "not covered"

Expected: "not covered by my sources" (the test documents don't cover divorce). The user was asked for the
child's age instead. Trace `46edf8d54e754b2fa3a130613144257f`, 4.3 s, ≈ $0.008:

`path` = `guardrails → route → analyze → clarify_fact`. `analyze` marked the question `age_dependent` with no
age known, so `clarify_fact` asked for it (`asked_fact: child_age`, flag `asked_for_info`) and the run ended
**before `retrieve`**. The Knowledge Base was never asked, so the graph could not know the topic isn't covered.
After the parent answers the age, the next turn retrieves and only then says "not covered": a wasted round
trip for the parent. **Cause:** graph order (the age question is decided before coverage is known), not a model
error. **Possible fix:** a quick retrieval before `clarify_fact`, asking for the age only when passages exist (a
graph change: measure it with the evaluation and log it in [prompt-changes.md](prompt-changes.md)).
