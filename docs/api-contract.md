# Hovnani Assistant: API contract

The frontend (`frontend/src/api/realApi.ts`, types in `frontend/src/api/types.ts`) and the backend (FastAPI,
`backend/app`) implement exactly this.

- Base path: `/api`, same origin (the Vite dev proxy / nginx forwards it to the backend).
- JSON in/out with **camelCase** keys. Login is the only form-encoded request.
- **Session:** an httpOnly cookie `session` (SameSite=Strict, `Secure` in production, 7 days). The session row is
  stored in SQLite, so logout really ends it. The browser sends the cookie by itself (`withCredentials`).
- Every request also sends `X-Requested-With: XMLHttpRequest`.
- `/api/ingest/...` is not part of this contract: it is for content apps, see [ingestion.md](ingestion.md).
- Protected endpoints answer **401** without a valid session. The frontend then clears the user and shows /login.

## Auth (FastAPI Users)

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| POST | `/auth/register` | JSON `{email, password, name}` | `201 User` (not signed in yet) | 400 `REGISTER_USER_ALREADY_EXISTS`, 400 `{code: REGISTER_INVALID_PASSWORD}` (password < 8 chars), 422 invalid fields |
| POST | `/auth/login` | **form**: `username=<email>&password=…` | `204` + `Set-Cookie: session=…` | 400 `LOGIN_BAD_CREDENTIALS` (same for unknown email) |
| POST | `/auth/logout` | – | `204`, cookie cleared, session row deleted | 401 |
| GET | `/users/me` | – | `200 User` | 401 |

```ts
User = { id, email, name, isActive, isSuperuser, isVerified, createdAt }
```

Auth errors use FastAPI Users' format: `{"detail": "LOGIN_BAD_CREDENTIALS"}` or
`{"detail": {"code": "REGISTER_INVALID_PASSWORD", "reason": "..."}}`. Users can't set `isActive` / `isSuperuser` /
`isVerified`.

## Chat (session required)

| Method | Path | Body | Success |
|---|---|---|---|
| GET | `/conversations` | – | `Conversation[]`, most recently active first |
| GET | `/conversations/{id}/messages` | – | `Message[]`, oldest first |
| DELETE | `/conversations/{id}` | – | `204` (its messages are deleted too) |
| POST | `/chat/messages` | `{conversationId?, content, language}` | `SendMessageResponse` |

- `content`: 1–2000 characters after trimming (else 422). `language`: `"hy"` | `"en"`, the UI language; the
  answer is written in it.
- Without `conversationId` a new conversation is created (title = first 60 characters of the question).
- Someone else's conversation (or an unknown id) answers **404** `{"detail": "not_found"}` for read, send and delete.
- The answer can take a while (model + Knowledge Base). The server stops it after 60 s.
- If answering fails, **nothing is saved**, so the user can simply retry:
  `503 {"detail": "llm_unavailable"}` or `504 {"detail": "llm_timeout"}`.

```ts
Conversation = { id, title: string | null, createdAt, updatedAt }
Message = {
  id, conversationId, role: 'user' | 'assistant', content, createdAt,
  status?: 'answered' | 'refused' | 'blocked',        // assistant messages only, see below
  citations?: Citation[],                              // assistant messages only
  referral?: { kind: 'family' | 'medical' | 'priest', urgent: boolean } | null,
  feedback?: 'up' | 'down' | null,                    // assistant messages only: the signed-in user's own rating
  analysis?: Analysis | null,                         // assistant messages only: what was understood (questions only)
  confidence?: 'high' | 'medium' | 'low' | 'none' | null, // assistant messages only, see below
  askedFact?: 'child_age' | 'grade' | null,           // set when the message asks for a missing fact
  quickReplies?: string[] | null,                     // chips offered with that question, e.g. ["0–1", "1–3", …]
}
Citation = { id, sourceTitle, author: string | null, page: number | null, collection: string, url: string | null }
Analysis = {                                           // snake_case keys: stored as the analysis node returns it
  child_age: number | null, age_group: 'baby' | 'toddler' | 'preschool' | 'school' | 'teen' | null,
  grade: number | null, topic: string, context: string[], already_tried: string[], goal: string | null,
  urgency: 'low' | 'normal' | 'high', age_dependent: boolean, missing_info: string[], search_query: string,
  age_remembered?: boolean,                            // true when the age came from memory (see Memory)
}
SendMessageResponse = { conversation, userMessage, assistantMessage }
```

### What `status`, `citations` and `referral` mean

| `status` | Meaning | `content` |
|---|---|---|
| `answered` | a normal answer. Also used for the **emergency** message (with an urgent referral) | the answer, with `[1]`, `[2]`… markers that point to `citations` |
| `refused` | the Assistant has no safe or sourced answer: the sources don't cover the question (no fitting collection, or nothing found), or the answer guardrail blocked the answer (e.g. medication dosing) | a short, polite explanation, often with a suggestion who to ask |
| `blocked` | the question itself was rejected: empty / too long, a prompt-injection attempt, or harmful content | a short refusal |

- **`citations`**: only the Knowledge Base passages the answer actually cites, in order of first use and
  deduplicated. The marker `[n]` in `content` refers to the n-th passage given to the model, and its citation is
  in this list. Shown as source chips: title (+ page), linked to `url` when it's present. An empty list means no
  sources were cited (always empty for `refused` and `blocked`).
- **`referral`**: a suggestion of human help, never a booking. `urgent: true` only for emergencies (shown as a red
  notice). Otherwise it's a hint: `medical` for health topics or when the answer guardrail blocked a medical answer,
  or the collection's specialist (`family`, `priest`) when the sources don't cover the question. `null` = none.
- **`confidence`**: computed in code (never by the model) from the cited passages and their scores:
  `high` = 2+ cited passages and the best score ≥ `RETRIEVE_MIN_SCORE` + 0.2; `medium` = 1 cited passage or only
  moderate scores; `low` = weak scores, an unsure router, or passages given but none cited; `none` = not covered,
  refused, blocked or no sources. `null` = no sourced answer was expected (small talk, about, clarifying or
  age / grade question, emergency).
- **`askedFact` / `quickReplies`**: the Assistant asks for the child's age (`child_age`) or grade (`grade`) at most
  once per conversation, only when the answer depends on it. Tapping a chip sends its text as the next user
  message; the Assistant then answers the earlier question. Chips: age `0–1, 1–3, 3–6, 6–12, 12–18` (years), grade
  `1–4, 5–9, 10–12`.
- **`analysis`**: what the Assistant understood from the question. It never contains names, city, school name or
  medical history (the analysis is told to leave them out).
- **Remembered age**: when the parent answers the age question (a chip or a typed age like "4"), the age is saved
  for that user (see Memory) and used in their next conversations, so they aren't asked again. An age said in the
  current conversation always wins. Ages mentioned in passing ("my 8-year-old") are used but not saved.

## Memory (session required)

What the Assistant remembers about the signed-in user across conversations. For now only the child's age.

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| GET | `/users/me/memory` | – | `200 UserMemory` (all fields `null` when nothing is remembered) | 401 |
| DELETE | `/users/me/memory` | – | `204` (also when nothing was saved) | 401 |

```ts
UserMemory = {
  childAge: number | null,   // exact age in years, grown since it was given (saved "4" a year ago -> 5.0); null after 18
  ageGroup: string | null,   // from a range chip: 'baby' | 'toddler' | 'preschool' | 'school' | 'teen'
  ageRange: string | null,   // the chip, e.g. "3–6"; a range is forgotten 365 days after it was given
  savedAt: string | null,    // when the parent gave it (ISO 8601)
}
```

Only one of `childAge` / `ageRange` is set. A new age answer replaces the saved one. Deleting the user deletes it.
The parent can also ask in the chat («Մոռացիր երեխայիս տարիքը», "Forget my child's age"): the router's
`forget_memory` intent clears the memory like `DELETE`, and the reply is a fixed confirmation (`status: answered`).

## Feedback (session required)

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| POST | `/messages/{id}/feedback` | `{rating: 'up' \| 'down', comment?}` | `200 FeedbackResponse` | 404 `not_found` (unknown, or not in one of the user's conversations), 400 `not_an_answer` (a user message), 422 |

- Only the conversation owner can rate, only assistant messages. Sending again **replaces** the earlier rating.
- `comment`: optional, at most 500 characters after trimming; an empty string counts as no comment.
- `down` puts the answer in the admin review queue (and reopens it if it had been reviewed). Changing it back to
  `up` takes it out again unless a review flag keeps it there.

```ts
FeedbackResponse = { messageId, rating: 'up' | 'down', comment: string | null, createdAt }
```

## Admin review (superuser only)

Superusers are set with `uv run python -m app.cli make-admin <email>` (never through the API). Normal users get
**403**, and without a session it's **401**. Normal users never see review flags.

| Method | Path | Body / query | Success |
|---|---|---|---|
| GET | `/admin/review` | `?status=open\|reviewed` (default `open`), `&flag=<ReviewFlag>\|feedback_down`, `&page=1…` | `ReviewPage` (20 per page, newest first) |
| POST | `/admin/review/{id}` | `{note?}` (at most 1000 characters) | `ReviewItem` (now reviewed); 404 if it isn't an assistant message |

- Without `flag`: answers that **need review** (a review flag other than the informational `not_covered` / `retrieval_query_truncated`, or rated `down`).
  With `flag`: every answer carrying that flag (so `not_covered` answers can be browsed too); `feedback_down`
  means rated 👎.
- `open` = not reviewed yet, `reviewed` = marked reviewed. Unknown `status` / `flag` values answer 422.

```ts
ReviewFlag = 'guardrail_error' | 'guardrail_blocked_harmful' | 'emergency_check_error' | 'router_fallback'
  | 'router_low_confidence' | 'analysis_error' | 'high_urgency' | 'asked_for_info' | 'retrieval_error' | 'retrieval_weak' | 'retrieval_query_truncated' | 'rerank_error' | 'rerank_dropped_all' | 'no_citations' | 'answer_truncated'
  | 'language_mismatch' | 'output_blocked' | 'output_guardrail_error' | 'emergency' | 'not_covered'
ReviewItem = {
  id, conversationId, userId,              // the user by id only: no email or name
  createdAt, question: string | null,      // the user question right before this answer
  answer, status, collection: string | null, citations: Citation[], referral,
  flags: ReviewFlag[], needsReview: boolean,
  reviewedAt: string | null, reviewedBy: string | null, reviewNote: string | null,
  feedback: { rating, comment: string | null, createdAt } | null,
  traceId: string | null,                  // its trace (GET /admin/traces/{traceId}); null for older answers
}
ReviewPage = { items: ReviewItem[], total, page, pageSize }
```

## Admin traces (superuser only)

Every chat request is traced: which graph steps ran, how long each took, model calls with tokens and estimated
cost, and a safe summary of each step's decision. **No user text, answer or passage text is in a trace.** Same
access rules as the review endpoints (403 / 401). See [observability.md](observability.md).

Every API response carries an **`X-Request-ID`** header (the client's own `X-Request-ID` is kept when it is
8–64 characters of `A-Z a-z 0-9 . _ -`, otherwise a new id is made). The same id is on the server's log lines
and in the trace, so a user or the frontend can quote it.

| Method | Path | Query | Success |
|---|---|---|---|
| GET | `/admin/traces` | `?outcome=ok\|error\|timeout\|cancelled\|problem`, `&flag=<ReviewFlag>`, `&minMs=<int>`, `&requestId=<id>`, `&messageId=<uuid>`, `&page=1…` | `TracePage` (50 per page, newest first) |
| GET | `/admin/traces/{id}` | – | `TraceDetail`; 404 if unknown |

- `outcome=problem`: not `ok`, or any flag containing `error` or `fallback`. Unknown values answer 422.
- Traces older than `TRACE_RETENTION_DAYS` (default 30) are deleted.

```ts
TraceSummary = {
  id, requestId, createdAt, userId: string | null, conversationId: string | null,
  messageId: string | null,                // the saved answer; null when the request failed
  outcome: 'ok' | 'error' | 'timeout' | 'cancelled',
  errorCode: 'llm_unavailable' | 'llm_timeout' | null,
  status: 'answered' | 'refused' | 'blocked' | null, routeIntent: string | null, collection: string | null,
  path: string[],                          // graph nodes in order, e.g. ["guardrails", "route", …, "output_check"]
  reviewFlags: ReviewFlag[], models: string[], llmCalls: number,
  inputTokens: number | null, outputTokens: number | null,
  costUsd: number | null,                  // estimated from LLM_PRICES
  costComplete: boolean,                   // false: some model call had no price or no token counts
  durationMs: number,
}
TraceDetail = TraceSummary & { promptVersions: Record<string, string>, spans: Span[] }
// span keys are snake_case (stored JSON, passed through)
Span = {
  id: number, parent: number | null, kind: 'node' | 'llm', name: string,  // "answer", "answer.llm"
  start_ms: number, duration_ms: number | null,                           // from the start of the request
  status: 'ok' | 'error' | 'cancelled', error: string | null,             // exception type only
  // node: flags: ReviewFlag[], details: {guard?, route?, analysis?, passages?, rerank?, context?, cited_ids?, …}
  // llm:  node, model, input_tokens, output_tokens, cost_usd, stop_reason
}
TracePage = { items: TraceSummary[], total, page, pageSize }
```

## Health

`GET /api/health` → `{"status": "ok"}`, no session needed (used by the Docker healthcheck).
