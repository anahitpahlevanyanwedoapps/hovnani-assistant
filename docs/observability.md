# Observability

How to see what the Assistant did for one question: request ids, logs, traces of the AI graph, tokens and
estimated cost. Code: `backend/app/observability/`. Tests: `backend/tests/test_observability.py`.

**Why our own traces and no Datadog / LangSmith / Langfuse:** the production server is one t2.micro (1 GB RAM),
an agent would take a big part of it, and a hosted tool would receive parents' questions about their children
unless they were carefully hidden. Everything the requirements need fits in SQLite and the admin pages we
already have. Span names and fields follow the usual tracing shape, so an exporter (OpenTelemetry, LangSmith)
can be added later as one more LangChain callback.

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

A worked example from a real request will be added here once traces from Bedrock runs exist.
