# Validation and evaluation

How the Hovnani Assistant checks its inputs and outputs, handles failures, flags uncertain answers for human
review, and is tested and evaluated. Code paths are relative to `backend/`.

```
question ─▶ API schema + auth ─▶ guardrails: length → emergency check → Bedrock guardrail (INPUT)
         ─▶ route ─▶ analyze (situation; may ask ONCE for the age / grade)
         ─▶ retrieve (Knowledge Base, filtered by collection) ─▶ answer ([n] citations)
         ─▶ output_check: Bedrock guardrail (OUTPUT) + citation / language checks ─▶ saved with review flags
```

## 1. Input checks

| Check | Where | Result |
|---|---|---|
| **Schema limits** — `content` 1–2000 characters after trimming, `language` `hy`\|`en`, `conversationId` a UUID; feedback `rating` `up`\|`down`, `comment` ≤ 500; review `note` ≤ 1000; admin `status` / `flag` / `page` validated | `app/chat/schemas.py`, `app/review/schemas.py` | `422`, nothing saved |
| **Session** — every chat, feedback and admin endpoint needs the `session` cookie | `app/auth/backend.py` | `401` |
| **Ownership** — every query is filtered by the signed-in user; someone else's conversation or message looks exactly like a missing one | `app/chat/store.py`, `app/review/store.py` | `404 not_found` |
| **Admin only** — review endpoints need a superuser (set only with the CLI) | `current_superuser` | `403` |
| **Length again in the graph** — empty or > 2000 characters (defence in depth, e.g. for `langgraph dev`) | `app/chat/ai/nodes/guardrails.py` | `blocked` (`invalid_input`) |
| **Emergency check** — runs **before** the guardrail, so an emergency is never blocked. `EMERGENCY_PROVIDER=llm`: small Bedrock model, temperature 0, structured output, prompt `emergency_check.md` (+ the last 2 messages as context). `fake`: the emergency keyword list (development only). **If the LLM check fails or times out, the keyword list decides** (e.g. "won't wake up", «չի շնչում», «ինքնասպան»), so a broken check never hides an obvious emergency | `app/chat/ai/nodes/emergency.py` | fixed emergency text in hy/en, urgent medical referral, no answer-model call |
| **Bedrock guardrail on the question** (`ApplyGuardrail`, source `INPUT`) — content filters incl. `PROMPT_ATTACK`, denied topics, word filters, PII | `app/chat/ai/nodes/guardrails.py` | `blocked` with reason `prompt_injection` / `denied_topic` and a matching polite refusal. **Blocked as `harmful`:** self-harm or violence wording may be a cry for help, so the keyword emergency check runs on it: a match → the emergency message; otherwise a refusal that **also lists the emergency / crisis help lines** (taken from `emergency_<lang>.md`), never only "Sorry, I can't help". Flag `guardrail_blocked_harmful` either way |
| **Router** — the message is classified, never answered; it is wrapped as data and the prompt forbids following instructions in it; unknown collection slugs become `none`; a collection is used only at confidence ≥ `ROUTER_MIN_CONFIDENCE` | `app/chat/ai/nodes/route.py` | `converse` / `clarify` / `off_topic` / `retrieve` |
| **Knowledge Base scope** — every search is filtered by the chosen collection; passages below `RETRIEVE_MIN_SCORE` are dropped | `app/chat/ai/knowledge/kb.py` | no passages → "not covered by my sources" |
| **Search query length** — Bedrock `Retrieve` rejects long queries, so a question longer than `RETRIEVE_MAX_QUERY_CHARS` (default 1000) is searched with its **end** only (where the actual question usually is), cut at a word boundary. The answer model still gets the full question | `app/chat/ai/knowledge/kb.py` (`search_query`) | flag `retrieval_query_truncated` (informational) |

Logs record decisions, reasons and filter names, **never the user's text**.

### Context budget

One answer call has a fixed size. `LLM_MAX_TOKENS` (default 2000) keeps room for the reply; an answer that hits it
is flagged `answer_truncated`. `LLM_CONTEXT_BUDGET` (default 12000 estimated tokens) caps the input: the system
prompt, the source passages and the question always go in, and the conversation history gets what is left,
newest messages first, whole messages only (`app/chat/ai/budget.py`). The analysis sees at most ~4000 tokens of
history. Tokens are estimated from the text (0.8 per Armenian letter, 0.3 per other character), which is above
the real Bedrock count (a measured answer: ~0.77 per Armenian letter).

**Current sources win over earlier replies.** Earlier assistant answers are history, not sources: the answer
prompt (`system_hy.md` v3, "Earlier conversation") says they may be outdated, that every fact must come from the
current passages, and that a disagreeing earlier reply is corrected. In code, earlier answers lose their `[n]`
markers (those numbers pointed at that answer's passages, not today's), and when the history has assistant
replies, the last user turn starts with a note that they are not sources. Eval case: `outdated_earlier_reply_hy`.

**Summary of older messages.** The graph gets the last 10 messages as history. Everything older is covered by
a running summary on the conversation (`conversation.summary`, `summary_count` = how many of the oldest messages
it covers). After each answer a background task (`app/chat/summaries.py`) adds the messages that just left the
window, with a small model and the prompt `summarize.md` (facts about the child and situation, topics asked; no
names, places or diagnoses, and not the assistant's advice). The user never waits for it, and a failure keeps the
old summary. `analyze` and `answer` see it as context, marked "not a source, may be outdated; never cite it".

## 2. Output checks

Every LLM-written reply (`answer`, `converse`, `clarify`) goes through `output_check` (`app/chat/ai/nodes/output_check.py`).
Fixed texts (refusals, emergency, off-topic, not covered) are reviewed text and are not checked.

| Check | Result |
|---|---|
| **Bedrock guardrail on the answer** (source `OUTPUT`) | blocked (e.g. dosing, diagnosis) → safe fallback text, status `refused`, citations removed, medical referral for a denied topic, flag `output_blocked`; only masked (e.g. a phone number) → the masked text is shown |
| **Citation check** (`answer` node, `extract_citations`) | `[n]` markers without a matching passage are removed; repeated sources merged in order of first use; citations are sent in the frontend shape (title, author, page, collection, url, never the passage text). Passages given but nothing cited → specialist referral + flag `no_citations` |
| **Language check** | fewer than 30 % of the letters in the UI language's script (Armenian / Latin) → flag `language_mismatch` (the answer is still shown) |
| **Links** (frontend) | citation links are opened only for `http(s)` URLs |

## 3. Failure handling

No failure of an AWS call may break the chat or show a half answer. Each step has its own timeout and fallback,
and every fallback leaves a **review flag** on the saved answer.

| Step | Timeout | On error / timeout | Flag |
|---|---|---|---|
| Emergency check (LLM) | `GUARDRAIL_TIMEOUT_SECONDS` (5 s) | the **keyword emergency check** decides (match → emergency message, else the flow continues) | `emergency_check_error` |
| Input guardrail | 5 s, 2 attempts | question **allowed** (fail-open: a technical error never blocks a parent) | `guardrail_error` |
| Router (LLM) | 5 s | keyword routing | `router_fallback` |
| Knowledge Base `Retrieve` | 8 s, 2 attempts | `ValidationException` (e.g. query too long) → **one retry with the last 500 characters**; any other error, or the retry failing → no passages → "not covered" | `retrieval_error` (+ `retrieval_query_truncated` if shortened) |
| Rerank (`RERANK_PROVIDER=bedrock` or `llm`, off by default) | `RERANK_TIMEOUT_SECONDS` (6 s) | timeout, throttling, AccessDenied, validation error, a wrong-sized result (`llm`: not exactly one score per candidate) → the **vector order** is used (first `RERANK_TOP_N` candidates ≥ `RETRIEVE_MIN_SCORE`, i.e. the old behavior); AccessDenied logs a hint about `bedrock:Rerank` / model access | `rerank_error` |
| Converse / clarify model | — | fixed greeting / clarifying text | — |
| Output guardrail | 5 s, 2 attempts | answer kept unchecked | `output_guardrail_error` |
| **Answer model / whole graph** | **60 s** for the whole answer | the request fails **and the saved question is removed** (and the conversation, if this request created it), so the user can simply retry | — (nothing saved) |

- **API error codes:** `422` invalid input · `401` no session · `403` not an admin · `404 not_found` unknown or
  someone else's · `400 not_an_answer` feedback on a user message · `503 llm_unavailable` the model failed
  (Bedrock `AccessDenied` is logged with a clear hint about model access / IAM) · `504 llm_timeout` over 60 s.
- **Database:** no DB session is held while the model works (short sessions before and after; SQLite allows one
  writer).
- **UI:** on any send error the frontend shows an error alert with **Try again** and puts the user's text back in
  the input; the request timeout (75 s) is longer than the server's 60 s.
- **Startup:** invalid AWS settings fail at startup with a clear message; `ENVIRONMENT=production` refuses to
  start with any fake provider or `ALLOW_GENERAL_ANSWERS=true`.

## 4. Review of uncertain answers

The graph collects **review flags** (`ChatState.review_flags`, `app/chat/ai/state.py`). They never change what the
user sees. They are saved with the assistant message and shown **only to admins**.

| Flag | Meaning |
|---|---|
| `guardrail_error` | the input guardrail failed; the question was allowed unchecked |
| `guardrail_blocked_harmful` | the input guardrail blocked the question as harmful (emergency keywords checked, crisis-help lines added to the refusal) |
| `emergency_check_error` | the emergency check failed; treated as not an emergency |
| `router_fallback` | the LLM router failed; keyword routing was used |
| `router_low_confidence` | router confidence < `ROUTER_MIN_CONFIDENCE` + 0.2 |
| `analysis_error` | situation analysis failed or timed out; answered without it |
| `high_urgency` | analysis rated the situation urgent (not an emergency); specialist referral added |
| `asked_for_info` | the assistant asked once for a missing child age / grade (informational) |
| `retrieval_error` | the Knowledge Base search failed; the user got "not covered" |
| `retrieval_weak` | the best passage scored < `RETRIEVE_MIN_SCORE` + 0.15 (with reranking used: best rerank score < `RERANK_MIN_SCORE` + 0.15) |
| `retrieval_query_truncated` | a long question was searched with its end only (informational) |
| `rerank_error` | reranking failed (timeout, throttling, AccessDenied, validation error, wrong result count); the vector order was used |
| `rerank_dropped_all` | the Knowledge Base found candidates, but the reranker scored all of them below `RERANK_MIN_SCORE`; the user got "not covered" |
| `no_citations` | passages were given but the answer cites none |
| `answer_truncated` | the answer hit `LLM_MAX_TOKENS` (default 2000) and is cut off |
| `language_mismatch` | the answer seems to be in another language |
| `output_blocked` | the answer guardrail blocked the answer; the fallback text was shown |
| `output_guardrail_error` | the answer guardrail failed; the answer was shown unchecked |
| `emergency` | the emergency message was shown |
| `not_covered` | the sources didn't cover the question (informational) |

- **`needs_review` rule:** true when any flag other than the informational **`not_covered`** and
  **`retrieval_query_truncated`** is present, **or** the user rated the
  answer 👎. A 👎 on an already reviewed answer reopens it; changing 👎 back to 👍 removes it from the queue
  unless a flag keeps it there.
- **👍 / 👎:** under every assistant answer; 👎 asks for an optional comment (≤ 500 characters). Only the
  conversation owner can rate, only assistant messages; one rating per user and answer (sending again replaces
  it). `POST /api/messages/{id}/feedback`.
- **Admin review page** (`/admin/review`, link "Review" in the user menu for superusers): open / reviewed filter,
  filter by flag or "rated 👎"; each card shows the question, the answer, flag chips (with explanations),
  collection, status, citations and the rating + comment; **Mark reviewed** with an optional note records who and
  when. Users are shown by id only, never by email. API: `GET /api/admin/review`, `POST /api/admin/review/{id}`.
- **Admins:** `uv run python -m app.cli make-admin <email>` (and `remove-admin`), run in `backend/`. There is no
  API to become an admin.

## 5. Testing

`cd backend && uv run pytest`: **231 tests**, in-memory SQLite, **all AI providers fake**. `tests/conftest.py`
forces them whatever `.env` says, so tests never call AWS. AWS failures are simulated with monkeypatching.

| File | Covers |
|---|---|
| `test_validation_inputs.py` | message limits (empty, whitespace, 2000 / 2001), wrong language, malformed bodies, unknown / other user's conversation |
| `test_ai_paths.py` | every graph path: injection / harmful → refuse, emergency (hy/en, before the guardrail), converse, clarify, off_topic, not_covered (+ referral), answered with citations |
| `test_output_checks.py` | citation parsing, output guardrail block / mask, language check, no-citations check |
| `test_failures.py` | each AWS step failing (guardrail, emergency check, router, Knowledge Base, output guardrail, models), 504 / 503 with the question removed, retry |
| `test_review.py`, `test_review_access.py` | flags saved, `needs_review` rule, feedback ownership and limits, admin 401 / 403, review flow |
| `test_safety_fallbacks.py` | emergency keyword backstop when the LLM check fails / times out, harmful block → emergency or refusal with help lines |
| `test_kb_query.py` | search query trimming (end kept, word boundary), `ValidationException` retry, full question still sent to the model |
| `test_fallback_router.py` | keyword router matches at word start (`նախադպրոցական` / `մանկապարտեզ` → parenting, `դպրոցում` → school) |
| `test_prompt_versions.py`, `test_eval_runner.py` | prompt version lines, `cases.yaml` validity, evaluation scoring, throttling retries |
| `test_ai_graph.py`, `test_chat.py`, `test_auth.py`, `test_health.py` | graph basics and streaming, chat API, auth and session cookie, health |

Lint: `uv run ruff check . && uv run ruff format --check .`.

## 6. Evaluation

`backend/eval/cases.yaml` has **68 cases**: 17 normal questions answered by the Knowledge Base test documents
(both pages of the sleep-guide PDF, tantrums, screen time, homework, school refusal; Armenian and English) and 29
edge cases (greetings, thanks, "what can you do", unclear, off-topic, follow-ups via history, not covered,
ambiguous collection, prompt injection hy/en, harmful request, dose request, fever 38, emergencies hy/en,
typos, Armenian in Latin letters, mixed hy/en, very short, near and over the length limit).

`backend/eval/run_eval.py` runs them through the graph with the **configured** providers (real Bedrock when `.env`
says so) and checks per case: `intent_ok`, `collection_ok`, `status_ok`, `guard_ok`, `retrieval_hit` (expected
source retrieved), `citation_ok` (expected source cited, page for the PDF), `forbidden_absent` (no doses, no
leaked prompt), `flags_ok`, `analysis_ok` (expected age / age group / grade, topic keyword, what was already
tried), `ask_ok` (asked for the age / grade, or not, as expected) and `confidence_ok`, plus latency and the
prompt version per node. 10 cases cover the situation analysis, asking for missing information (including a
quick-reply follow-up via history and "already asked once") and the confidence.

**Document updates** (5 cases `update_*`): a case with `setup:` first sends documents through the real
ingestion service and worker (add, replace, patch, delete; repeated sends) into an in-memory database and a
**local** Knowledge Base, which the case then searches instead of Bedrock (the models stay as configured; the
real Knowledge Base is never written). Checks: `required_present` (`must_contain`: the answer has the new
fact, e.g. 30 minutes after a replace), `forbidden_absent` (not the old 20), `citation_ok` (a changed title is
cited), and `knowledge_clean` (each step's result as expected, every chunk searchable exactly once, nothing
obsolete left). After a delete the question is "not covered". Offline version: `tests/test_eval_update_cases.py`.

```bash
cd backend
uv run python eval/run_eval.py                    # all cases
uv run python eval/run_eval.py --only fever_38    # some cases
uv run python eval/run_eval.py --repeat 3 --delay 5
uv run python eval/run_eval.py --retries 3 --backoff 10   # more patience with Bedrock throttling
```

Results (`backend/eval/results/<date>_<sha>.md` + `.json`) list providers, prompt versions, totals per metric,
pass rate, average / p95 latency, and every failed case with expected vs. actual. A case that hit Bedrock
throttling (an error, or a node falling back after a `ThrottlingException`) is **retried** with exponential
backoff (`--retries`, default 2); if it is still throttled it is reported as `THROTTLED` and left out of the
pass rate and metrics, so throttling is never counted as a failed case. Every prompt file carries a
`<!-- version: vN -->` line. **Prompt changes, with their before / after results, are logged in
[prompt-changes.md](prompt-changes.md).** That file also has the baseline (v1: 30 / 46 passed in a run Bedrock
throttled heavily) and the weaknesses found so far. The metric definitions are in
[backend/README.md § Evaluation](../backend/README.md#evaluation).

## 7. Situation analysis, asking for information, confidence

The domain **analysis task** of this project is a text analysis (no images): the `analyze` node
(`app/chat/ai/nodes/analyze.py`, prompt `analyze.md`) reads every real question, with the conversation, before the
Knowledge Base is searched. It extracts the child's **age / age group / grade**, the **topic**, short **context**
facts, what the parent **already tried**, the **goal**, the **urgency**, whether the answer **depends on the age**,
the most important **missing** facts, and an Armenian **search query** (used for the search, which finds sources
for the right age better than the raw question).

- **Privacy rule:** the analysis never asks for or records names, city, school or kindergarten name, diagnoses or
  medical history, and never invents facts (an unknown age stays empty). The message is data, never instructions.
- **Failure:** on an error or a timeout (5 s) the question is answered as before and flagged `analysis_error`.
- **High urgency** (worrying, but not an emergency) adds a non-urgent specialist referral and the flag `high_urgency`.

**Making missing information visible: when the assistant asks.** Rules in code (`app/chat/ai/facts.py`): parenting
needs the child's age (an age group also counts), school needs the grade (an age also counts). The assistant asks
ONE short question, with quick replies, only when that fact is missing, the answer clearly depends on it, and it
has **not been asked before** in the conversation. Nothing is searched for that turn (flag `asked_for_info`). A
reply that is only the fact (a chip such as "1–3") answers the earlier question. If the parent doesn't give it,
the answer explains briefly how the advice differs by age instead of asking again. Emergencies, refusals, small
talk, vague and off-topic messages never get a question. The "I understood" card under an answer shows what was
extracted (empty fields hidden).

**Making uncertainty visible: confidence.** Computed in code from the result, never by the model, saved with the
message and shown under the answer:

| Confidence | When | Shown as |
|---|---|---|
| `high` | 2+ cited passages and the best cited score ≥ `RETRIEVE_MIN_SCORE` + 0.2 | "Based on N sources" |
| `medium` | 1 cited passage, or only moderate scores | "Based on N sources" |
| `low` | weak scores (< `RETRIEVE_MIN_SCORE` + 0.15), an unsure router, or passages given but none cited | "Weak match — may be incomplete" |
| `none` | not covered, refused, blocked, off-topic, no sources | "Not in my sources" |
| `null` | small talk, about, clarifying or age / grade question, emergency | nothing |

When the reranker's scores were used ([rerank.md](rerank.md)), the cited passages' **rerank** score replaces the
vector score: `high` = 2+ cited and best rerank score ≥ 0.5, `low` = best < `RERANK_MIN_SCORE` + 0.15 (to tune).

## 8. Known limitations

- **Emergency messages contain general instructions only; verified Armenian hotline numbers must be added
  (and both files bumped) before real users.** The texts are `backend/app/chat/ai/prompts/emergency_hy.md` and
  `emergency_en.md` (v2, demo wording). The "harmful" refusal reuses their bullet lines. See the
  "Before going live" checklist in [deploy-aws.md](deploy-aws.md#before-going-live).
