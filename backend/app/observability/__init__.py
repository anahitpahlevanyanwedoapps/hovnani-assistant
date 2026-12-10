"""Observability: request ids, logs and traces of the AI graph (docs/observability.md).

- `context`: the request id of the current request (a context variable).
- `middleware`: gives every HTTP request an id and returns it as the X-Request-ID header.
- `logs`: logging setup (text or JSON lines), every line carries the request id, secrets are masked.
- `tracer`: a LangChain callback that records one span per graph node and per model call (timings, tokens,
  model, a safe summary of what the node decided). Never the user's text or the answer.
- `cost`: estimated USD cost from the token counts (LLM_PRICES).
- `store` / `router`: the `trace` table and the admin API (GET /api/admin/traces[/{id}]).
"""
