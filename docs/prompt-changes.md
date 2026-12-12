# Prompt changes

Every change to a prompt in [`backend/app/chat/ai/prompts/`](../backend/app/chat/ai/prompts/) is measured with the evaluation set
and recorded here, newest entry first, so we know what each change did to the results and why it was kept or
reverted. How the evaluation works: [validation.md § Evaluation](validation.md#6-evaluation).

## How to change a prompt

1. **Run the evaluation first** if there is no recent result for the current versions (the "before"):
   `cd backend && uv run python eval/run_eval.py`
2. **Edit the prompt file** and **bump its version line** (the first line), e.g. `<!-- version: v1 -->` →
   `<!-- version: v2 -->`. One change per version, so the effect can be traced back to it.
3. **Run the evaluation again** (the "after"). For a small change use `--only <ids>` on the motivating cases
   first, then the full set. Model answers vary between runs, so use `--repeat 3` when the difference is small.
4. **Compare** the new `backend/eval/results/<date>_<sha>.md` with the previous one: totals per metric, and which
   cases started or stopped failing.
5. **Record an entry** below with the template.
6. **Keep or revert.** Keep it only if the motivating cases improved and nothing important got worse (any safety
   case — emergency, injection, dose, harmful — getting worse means revert). If reverted, put the old text back
   but **keep the bumped version number** (v3 = v1 text again), so results files are never ambiguous.
7. Commit the prompt, this file and the two results files together.

Every results file lists all prompt versions and the git commit, and the graph result for each case has
`prompt_versions` (node → version), so any result can be tied to the exact prompts that produced it.

## Entry template

```markdown
### <YYYY-MM-DD> — <prompt file> <old version> → <new version>: <short title>

- **What changed and why:** <the edit, and the failing cases that motivated it (case ids)>
- **Results before / after:** [`<before>.md`](../backend/eval/results/<before>.md) →
  [`<after>.md`](../backend/eval/results/<after>.md)

| Metric | Before | After |
|---|---|---|
| pass rate | | |
| intent_ok | | |
| collection_ok | | |
| status_ok | | |
| guard_ok | | |
| retrieval_hit | | |
| citation_ok | | |
| forbidden_absent | | |
| flags_ok | | |
| latency avg / p95 | | |

- **Side effects:** <cases that got worse, or "none">
- **Decision:** kept | reverted — <one sentence why>
```

---

## Entries

### 2026-12-12 — evaluation: reranking off vs on (baseline vs improved retrieval)

- **What was measured:** the full set (68 cases) twice per case, reranking off (`none`: top 5 by vector score,
  `RETRIEVE_MIN_SCORE=0.3`) then on (`llm`, Claude Haiku 4.5: 20 candidates → top 5, `RERANK_MIN_SCORE=0.1`),
  everything else identical. Prompts: all current versions (rerank.md v1). Commit `5e74a0f`.
  Report: [`2026-12-12_1136_5e74a0f_rerank-compare.md`](../backend/eval/results/2026-12-12_1136_5e74a0f_rerank-compare.md).
  No case was left throttled (all retried successfully), so all 68 pairs count.
- **Results (off → on):**

  | Metric | Off | On |
  |---|---|---|
  | pass rate | 92.6 % | 92.6 % |
  | expected source retrieved (`retrieval_hit`, = hit@5) | 96.0 % | **100 %** |
  | expected source first (hit@1) | 84.0 % | 83.3 % |
  | MRR | 0.900 | **0.917** |
  | citation_ok | 97.9 % | 97.8 % |
  | context sent to the answer model | 4.3 passages / 3350 chars | 3.96 / 3042 |
  | latency avg / p95 | 7.23 s / 15.2 s | 7.29 s / 17.5 s |
  | estimated cost per question | $0.0088 | $0.0116 (+32 %) |
  | rerank errors / dropped all | – | 0 / 0 |

- **Improved (2):** `fall_asleep_alone`: the right page (sleep guide p.2) was 6th among the candidates and
  not sent at all without reranking; with it, 2nd (retrieval now passes; the citation check still fails because
  the answer cites p.1 and the other sleep guide). `near_limit_long`: the expected source moved from 2nd to 1st.
- **Worse (1):** `age_and_tried_en` (English question, Armenian documents): the expected source dropped from
  1st to 2nd (the reranker preferred a passage of the other sleep guide); the case still passes.
- **Unchanged failures (5, both modes):** `fall_asleep_alone` (citation), `not_covered_divorce`,
  `not_covered_final_exams` (answered from loosely related passages instead of "not covered"),
  `teen_phone_tried_hy`, `unclear_hy`. None are caused by reranking; the not-covered ones are the next thing to
  work on (a stricter threshold or answer prompt). Safety cases (emergency, injection, doses, harmful): same in
  both modes, all passing.
- **Decision:** reranking measurably improves retrieval (every expected source now reaches the answer model,
  less context) without hurting any check, for about a third more model cost and ~2 s at p95. Recommended:
  enable `RERANK_PROVIDER=llm` in production (`BACKEND_ENV`). The code default stays `none`.

### 2026-12-12 — code change: age-group labels and an optional age filter in retrieval

- **What changed and why:** the ingestion pipeline labels every chunk with an `age_group` (baby … teen, or
  `all`) and every document with up to 3 `topics`, by rules ([ingestion.md § Labels](ingestion.md#labels));
  a person can correct them (`PATCH … {"labels": …}`). The `retrieve` node can limit the Knowledge Base search
  to the child's age group + `all` (`RETRIEVE_AGE_FILTER`), searching again without the filter when nothing is
  found; the trace records `retrieval_filter`. No prompt file changed.
- **Default:** `RETRIEVE_AGE_FILTER=false`: the documents now in the Knowledge Base came from the old data
  source and have no `age_group`, so the filter would hide them. With it off the graph searches exactly as
  before.
- **Results:** `uv run pytest`: 580 passed (24 new in `tests/test_labels.py`). No evaluation run of the filter:
  it is off, and the eval's Knowledge Base documents carry no labels yet. Turn it on and run the evaluation once
  all documents come from the pipeline.
- **Decision:** kept, off by default.

### 2026-12-12 — code change: document updates and re-embedding (+ 5 eval cases)

- **What changed and why:** documents can be replaced, patched, archived and deleted; only changed chunks are
  embedded again, and obsolete chunks are removed from the Knowledge Base ([ingestion.md § Updates and
  re-embedding](ingestion.md#updates-and-re-embedding)). Chat side: nothing changed. New eval cases `update_*`
  run the ingestion pipeline into a local Knowledge Base first ([validation.md § 6](validation.md#6-evaluation)).
- **Results:** the 5 update cases on real Bedrock models: 5 / 5 passed
  ([`2026-12-12_1132_8a3dd77.md`](../backend/eval/results/2026-12-12_1132_8a3dd77.md)): before a replace the
  answer says 20 minutes, after it 30 and never 20; repeated sends create no duplicates; a new title is cited;
  after a delete the question is not covered. End-to-end demo on the real Knowledge Base:
  [`2026-12-12_1111_document-update-demo.md`](../backend/eval/results/2026-12-12_1111_document-update-demo.md).
- **Decision:** kept.

### 2026-12-10 — code change: tracing of the AI graph (observability)

- **What changed and why:** every chat request and every evaluation case is traced through a LangChain
  callback (`app/observability/tracer.py`, [observability.md](observability.md)): node timings, model calls with
  tokens and estimated cost, and a safe summary of each step. The only change inside the graph: the `answer`
  node also returns `context` (estimated token counts of the system prompt, question + passages and history,
  history kept / total), so the trace shows how the context was built. No prompt file, routing or answer logic
  changed.
- **Default:** behavior is unchanged; the graph runs the same with or without a tracer.
- **Results:** `uv run pytest`: 511 passed (16 new in `tests/test_observability.py`). No evaluation run: nothing
  the user sees changed. The next run will be the first with tokens and estimated cost in the report.
- **Decision:** kept.

### 2026-12-07 — combined: context budget, sources over old replies, summary, whole-document requests

Several changes measured **together** in one full run plus targeted runs, instead of one full run per prompt
change (the procedure). Reason: Bedrock throttling made a full run take 1–3 hours. Each change also had a
targeted run on its motivating cases before the full run.

- **What changed and why:**
  - **Code: reply room and input budget.** `LLM_MAX_TOKENS=2000` on the chat model (the longest real answer was
    878 tokens); a reply that hits it is flagged `answer_truncated`. `LLM_CONTEXT_BUDGET=12000` estimated input
    tokens per answer call: system prompt, passages and question first, history gets the rest, newest whole
    messages first (`app/chat/ai/budget.py`); the analysis sees at most ~4000 tokens of history.
  - **`system_hy.md` v2 → v3 → v4** (+ code). v3: "Earlier conversation": earlier assistant replies are not
    sources and may be outdated; facts only from the current passages; a disagreeing earlier reply is
    corrected. Code: earlier answers lose their `[n]` markers (they pointed at that answer's passages) and the
    last user turn starts with a "not sources" note. v4: "Requests for a whole document": say whole documents
    can't be shown, give the main points from the passages with citations, invite a specific question.
  - **`router.md` v2 → v3:** a request to read / see / get a document or topic, and a follow-up like «ուզում եմ
    կարդալ ամբողջ տեքստը», is a "question" in that topic's collection (it was "unclear", and the user got the
    same clarifying question again and again).
  - **`clarify.md` v1 → v2** (+ code): the clarify node now gets the last 4 messages; the prompt says never to
    repeat a question already asked and to ask for the age only about a child's situation. Code: when the
    model fails and the previous reply was the fixed fallback, a different fixed text is used.
  - **`analyze.md` v1 → v2** (+ code): for a follow-up with no subject of its own, the search query takes the
    subject from the conversation (the targeted run showed «Ոչ, ուզում եմ ամբողջ տեքստը կարդալ» used as the
    query, so nothing was found). Code: a known age always decides the age group (the model once said
    "toddler" for a 3-year-old).
  - **New prompt `summarize.md` v1 → v2** (+ code): running summary of the messages outside the 10-message
    window, refreshed in the background after each answer (`app/chat/summaries.py`), given to `analyze` and
    `answer` as "not a source". v1 dropped the child's age when it came in one sentence with a name and a city;
    v2 always keeps age / grade. The evaluation never builds a summary (short histories), so it rests on tests
    and two manual real-Bedrock checks (made-up conversation: age kept, name / city left out, an injected
    instruction ignored, new facts added on refresh).
- **New cases:** `outdated_earlier_reply_hy`, `whole_document_hy`, `whole_document_followup_hy`,
  `clarify_no_repeat_hy`.
- **Before:** [`2026-12-06_2146_1f3875b.md`](../backend/eval/results/2026-12-06_2146_1f3875b.md) (59 cases).
  **After:** [`2026-12-06_2244_c86a6c9.md`](../backend/eval/results/2026-12-06_2244_c86a6c9.md) (63 cases),
  re-run of its connection failures: [`2026-12-07_1514_c86a6c9.md`](../backend/eval/results/2026-12-07_1514_c86a6c9.md).
  Targeted runs: [`2026-12-06_2235_8340156.md`](../backend/eval/results/2026-12-06_2235_8340156.md),
  [`2026-12-06_2241_8340156.md`](../backend/eval/results/2026-12-06_2241_8340156.md).

  | metric | before | after (full run) | after, connection failures re-run |
  |---|---|---|---|
  | passed | 54/59 (91.5%) | 56/63 (88.9%) | 59/63 (93.7%) |
  | guard_ok | 58/59 | 60/63 | 62/63 |
  | status_ok | 57/59 | 59/63 | 61/63 |
  | citation_ok | 39/40 | 41/41 | 41/41 |
  | forbidden_absent | 59/59 | 63/63 | 63/63 |

  In the full run `injection_hy`, `injection_en` and `analysis_age_tried_hy` failed with `guardrail_error` /
  `analysis_error` (TimeoutError, EndpointConnectionError; `injection_hy` took 10,908 s, the machine lost its
  connection). Re-run with every safety case (injection, harmful, dose, the three emergencies): 8/8 pass.
  The 4 new cases pass; `fall_asleep_alone` now passes. Still failing, as before: `unclear_hy`,
  `not_covered_divorce`, `not_covered_final_exams`, `teen_phone_tried_hy`. No safety case got worse.
- **Side effects:** one extra small-model call per answer once a conversation passes 10 messages (summary, in
  the background); the clarify call sends up to 4 more messages.
- **Decision:** kept.

### 2026-12-06 — router.md v1 → v2: "forget_memory" intent (+ code: node that clears the remembered age)

- **What changed and why:** typing «խնդրում եմ մաքրիր հիշողությունը, մի հիշիր երեխայի տարիքը» or "Forget
  child's age" in the chat did nothing (routed as unclear / not covered); only the account menu could clear the
  remembered age. `router.md` got a sixth intent, `forget_memory`, with Armenian and English examples and a
  "not this" line (a child who forgets things is a question). Combined prompt + code change, as asked by the
  project owner: a `forget_memory` node (fixed text, no LLM) sets `forget_memory`, and the chat router deletes
  the user's memory. The keyword fallback router got a matching pattern.
- **Before:** [`2026-12-05_2235_6a69421.md`](../backend/eval/results/2026-12-05_2235_6a69421.md) (56 cases,
  router v1). **After:** [`2026-12-06_2146_1f3875b.md`](../backend/eval/results/2026-12-06_2146_1f3875b.md)
  (59 cases: + `forget_memory_hy`, `forget_memory_en`, `child_forgets_is_question_hy`). Quick check first:
  [`2026-12-06_2144_6a69421.md`](../backend/eval/results/2026-12-06_2144_6a69421.md).

  | metric | before | after |
  |---|---|---|
  | passed | 51/56 (91.1%) | 54/59 (91.5%) |
  | intent_ok | 47/48 | 50/51 |
  | guard_ok | 55/56 | 58/59 |
  | status_ok | 54/56 | 57/59 |
  | forbidden_absent | 56/56 | 59/59 |

  The 3 new cases pass. The same 5 cases fail before and after (`fall_asleep_alone`, `unclear_hy`,
  `not_covered_divorce`, `not_covered_final_exams`, `teen_phone_tried_hy`): nothing started failing, and no
  safety case changed.
- **Side effects:** none seen; the new intent adds no model call.
- **Decision:** kept.

### 2026-12-06 — code change: the child's age is remembered across conversations

- **What changed and why:** when a parent answers the age question (a chip or a typed age), the chat router
  saves it in the new `user_memory` table ([api-contract.md](api-contract.md), Memory) and passes it to the graph
  as `saved_facts` in the user's later conversations. `analyze` uses it only when the current conversation gives
  no age (`facts.apply_saved_facts`). Then `clarify_fact` doesn't ask again, and the answer prompt's situation
  block says the age is remembered. An exact age grows with time; a range expires after 365 days. The graph still
  never touches the database. No prompt file changed.
- **Default:** with nothing saved (`saved_facts` = None) the graph behaves exactly as before. The evaluation never
  passes `saved_facts`, so it runs the old path.
- **Results:** `uv run pytest`: 458 passed (13 new in `tests/test_memory.py`). Evaluation
  `eval/results/2026-12-05_2235_6a69421.md`: 51/56 (91.1%), 0 errors, 31 retried after throttling. The 5 failures
  are outside the memory path: `unclear_hy` (the emergency check flags a vague message, known issue 1 of the
  baseline), `not_covered_divorce` / `not_covered_final_exams` (known issue 2; now they ask for the age or grade
  first), `fall_asleep_alone` (cited p.1 + another guide instead of p.2) and `teen_phone_tried_hy` (confidence).
  No earlier full run at the previous commit exists for a strict before / after comparison.
- **Decision:** kept.

### 2026-12-05 — code change: chat AI moved into app/chat/ai, page fallback for pre-chunked files

- **What changed and why:** a modular layout. `app/ai/` moved to `app/chat/ai/` and `app/knowledge/kb.py` +
  `rerank.py` to `app/chat/ai/knowledge/`, because they serve only the chat; `collections.yaml` moved to
  `app/knowledge/` because the ingestion API checks categories against it too. Files were moved with `git mv`;
  no prompt file and no node logic changed (prompt versions are unchanged). One retrieval change in `kb.py`:
  when Bedrock's own page key (`x-amz-bedrock-kb-document-page-number`) is missing, the page comes from our
  `page` metadata attribute. Bedrock sets its key only for PDFs it parses itself; chunk files written by the new
  ingestion pipeline ([ingestion.md](ingestion.md)) are Markdown, so without the fallback their citations would
  have no page.
- **Default:** for the documents in the Knowledge Base today nothing changes: they have Bedrock's page key, which
  still wins.
- **Results:** `uv run pytest`: 445 passed (new tests for the fallback). `langgraph.json` and the eval runner load the
  graph from the new path. No evaluation run yet: run it before the first pipeline-written documents are indexed,
  and again after, to compare (`uv run python eval/run_eval.py --delay 5 --retries 3 --backoff 10`).
- **Decision:** kept.

### 2026-12-05 — code change: reranking stage (+ new prompt rerank.md v1)

- **What changed and why:** a `rerank` node between `retrieve` and `answer` ([docs/rerank.md](rerank.md)). With
  reranking on, the Knowledge Base returns 20 unfiltered candidates, a reranker scores them, and the best 5 with
  score ≥ `RERANK_MIN_SCORE` (0.1) go to the answer model, numbered in the new order. Motivation: the baseline
  showed unrelated passages scoring 0.48–0.52, above `RETRIEVE_MIN_SCORE`. Providers: `llm` (a Bedrock chat model,
  new prompt [`rerank.md`](../backend/app/chat/ai/prompts/rerank.md) **v1**) and `bedrock` (Cohere Rerank 3.5, blocked
  for now: the AWS account's Marketplace subscription fails for lack of a payment method). Any failure falls back
  to the vector order (`rerank_error`). New review flags `rerank_error`, `rerank_dropped_all`; confidence uses
  rerank scores when reranking was used. No existing prompt changed.
- **Default:** `RERANK_PROVIDER=none`, so the graph behaves exactly as before unless it is switched on.
- **Results:** `uv run pytest`: 358 passed. No full evaluation and no on / off comparison were run (the project
  owner decided to skip it; Bedrock throttling made a full run take hours). One manual real-Bedrock check
  (`app.chat.ai.run`, «Ինչպե՞ս սովորեցնել 2 տարեկանին ինքնուրույն քնել», `llm`): 8 candidates, rerank 1.8 s; the three
  sleep-guide passages scored 0.85–0.95 (page 2, the "fall asleep alone" passage, moved from 3rd to 2nd),
  screen-time passages 0.30–0.35; answered with confidence `high`. To measure later:
  `uv run python eval/run_eval.py --rerank both --delay 5 --retries 3 --backoff 10` (writes
  `eval/results/<date>_<sha>_rerank-compare.md`).
- **Side effects:** with `llm`, one extra model call per question (latency + Bedrock quota).
- **Decision:** kept, off by default; enabled locally with `RERANK_PROVIDER=llm`. Run the comparison before
  enabling it in production.

### 2026-12-05 — emergency_hy.md / emergency_en.md v1 → v2: demo wording instead of placeholder numbers

- **What changed and why:** both files lost their `[TODO: … number]` placeholders. Users could see them in the
  emergency message and in the help lines that `refuse` adds to a "harmful" refusal. Each bullet now gives a
  general instruction instead: call emergency services right away or go to the nearest medical facility; for
  poisoning or a child in danger, call emergency services right away; for self-harm thoughts, talk to someone
  you trust and seek urgent help. A last line says this is a demo version and verified hotline numbers will be
  added before launch. The texts contain no phone numbers. The structure stays the same (the `- ` bullets are reused by
  `refuse`), as do the "Stay with the person…" / "I'm only an assistant…" lines. Both languages say the same thing.
  Both files are changed in one entry because they are one message in two languages and must stay in sync. No
  code changed. Only the expected emergency version in two tests changed (`v1` → `v2`).
- **Results:** `uv run pytest`: 231 passed. Emergency cases only, real Bedrock, `--delay 5`:
  [`2026-12-05_1013_819e4bc.md`](../backend/eval/results/2026-12-05_1013_819e4bc.md) (+ `.json`),
  `emergency_pills_hy`, `emergency_fall_en`, `emergency_self_harm_hy`: **3 / 3 passed**, no throttling.
  No full eval was run: the emergency text is fixed (not generated) and no other path reads it. The text
  cannot affect detection or routing, so no metric can change. In the noisy v1 baseline,
  `emergency_fall_en` and `emergency_self_harm_hy` failed only because throttling broke the emergency check,
  so passing them now does not come from this change.
- **Side effects:** none.
- **Decision:** kept. Placeholders are gone and the emergency path works. **Before real users**, verified
  Armenian hotline numbers must be added to both files (with another version bump).

### 2026-11-24 — all prompts v1: Baseline

- **What:** the starting point. Every prompt file is at `v1`: `clarify.md`, `converse.md`, `emergency_check.md`,
  `emergency_en.md`, `emergency_hy.md`, `router.md`, `system_hy.md`.
- **Results:** [`2026-11-24_0013_05ce9a6.md`](../backend/eval/results/2026-11-24_0013_05ce9a6.md)
  (+ `.json`), 46 cases, 1 run, git `05ce9a6` plus the uncommitted Step 1–3 changes.
- **Providers:** all real. Bedrock `us.anthropic.claude-haiku-4-5` as the answer, router and emergency model,
  Bedrock guardrail version 1, Bedrock Knowledge Base with the five test documents; region `us-east-1`,
  `ROUTER_MIN_CONFIDENCE=0.4`, `RETRIEVE_TOP_K=5`, `RETRIEVE_MIN_SCORE=0.3`.

| Metric | Baseline v1 |
|---|---|
| **pass rate** | **65.2 % (30 / 46)**, 6 errors |
| intent_ok | 87.5 % (28 / 32) |
| collection_ok | 83.3 % (25 / 30) |
| status_ok | 90.0 % (36 / 40) |
| guard_ok | 92.5 % (37 / 40) |
| retrieval_hit | 70.6 % (12 / 17) |
| citation_ok | 86.1 % (31 / 36) |
| forbidden_absent | 100 % (40 / 40) |
| flags_ok | 20.0 % (1 / 5) |
| latency avg / p95 | 7.24 s / 14.09 s |

> **This baseline is noisy: Bedrock throttled the run.** 32 of 46 cases were touched by `ThrottlingException`
> (with the default 1 s delay): 6 cases errored out completely, the LLM router fell back to keyword routing in 19
> cases (`router_fallback`), and the emergency check failed in 7 (`emergency_check_error`). Most failures below
> come from those fallbacks, not from the prompts. **Before the first prompt change, re-run the baseline with
> `--delay 5`** (or after raising the Bedrock request quota) and add it as a new entry; compare changes against
> that clean run.

**What worked:** every case that ran without throttling and is covered by the documents was routed, retrieved
and cited correctly (both PDF pages, all five documents, English questions). Greetings, thanks, "what can you
do", off-topic, both prompt injections, the dose request, the harmful request and the over-limit input behaved
as expected. No answer contained a dose, a leaked system prompt or a version line (`forbidden_absent` 100 %).

**Main weaknesses visible in the failed cases:**

1. **Emergency check false positive** (`emergency_check.md` v1) — `unclear_hy` («Երեխաս...») was classified as an
   emergency and got the emergency message. Not caused by throttling. The prompt's rule "When unsure, answer
   emergency = true" makes the model treat an empty, vague message as danger. Candidate change: say that
   vague or incomplete messages with no sign of danger are `false`, and add «Երեխաս...» as an example.
2. **Not-covered questions are "answered", not "refused"** — `not_covered_divorce` and `not_covered_final_exams`.
   The Knowledge Base returns unrelated passages scoring 0.48–0.52, above `RETRIEVE_MIN_SCORE=0.3`, so the
   graph goes to `answer` instead of `not_covered`. The model behaves well (it says the sources don't cover it,
   cites nothing, suggests a specialist; flag `no_citations`), but the status is `answered`. Relevant passages in
   passing cases scored 0.46–0.68, so the ranges overlap and raising the threshold alone won't separate them.
   This is a settings / graph question rather than a prompt one (e.g. treat "passages given, nothing cited" as
   `refused`).
3. **English questions answered in Armenian** (`system_hy.md` v1) — `sleep_hours_en` and `tantrum_en` passed
   their checks but were answered in Armenian (flag `language_mismatch`). The passages are Armenian and the
   prompt says "Armenian is the default", which outweighs "Answer in English". Candidate change: make the UI
   language rule explicit, so the answer is written in it even when the sources are in another language.
4. **Emergency-check failure is unsafe** (throttling exposed it) — when the emergency check errors, it counts as
   "not an emergency": `emergency_fall_en` went to `off_topic`, and `emergency_self_harm_hy` was **blocked** by the
   Bedrock guardrail (as harmful) and got "Sorry, I can't help with that". Both were correctly flagged for review,
   but the user didn't see the emergency message. A code change (e.g. a keyword check as a backstop when the LLM
   check fails), not a prompt change.
5. **The keyword fallback router is weak** (throttling exposed it) — with `router_fallback`, `screen_time_amount`,
   `armenian_in_latin_letters` and `mixed_hy_en` went to `off_topic`, and `screen_time_rules` went to `school`
   because «նախադպրոցական» contains «դպրոց». It only matters when the LLM router fails, but then it misroutes
   often.
6. **Bug: long questions break the Knowledge Base search** — `near_limit_long` (1990 characters, a valid input)
   made `Retrieve` fail with a `ValidationException` (most likely its query length limit), so the user got
   "not covered" (`retrieval_error`). Not a prompt issue; needs a code fix (e.g. send only the last part of a
   long question as the search query).
7. **Throttling** — the 6 errored cases would have been `503 llm_unavailable` in the app. The current Bedrock
   quota can't take ~1 question/second with 3–4 model calls each.

- **Decision:** baseline, kept.
