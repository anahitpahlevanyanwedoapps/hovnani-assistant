---
name: prompt-change
description: Change, tune or fix any AI prompt in backend/app/chat/ai/prompts/ (router, answer/system, emergency check, converse, clarify, emergency texts). Use whenever a task edits a prompt file or tries to improve AI answers through prompt wording. Bumps the version, measures the effect with the evaluation set and records it in docs/prompt-changes.md.
---

# Changing a prompt (measured and logged)

Every prompt file in `backend/app/chat/ai/prompts/` is versioned by its first line, e.g. `<!-- version: v2 -->`.
Every change must be measured with the evaluation set and logged in `docs/prompt-changes.md`. This is a project
requirement ("document prompt changes and their effect on results"), so never skip a step.

Read `docs/prompt-changes.md` (procedure, template, previous entries) before starting.

## Steps

1. **Understand the motivation.** Identify the failing eval case ids (from the newest file in
   `backend/eval/results/`, or from the user). Write them down; they go into the log entry.
2. **Baseline ("before").** Use the newest results file if it was produced with the current prompt versions
   (check its "prompt versions" section). Otherwise run first:
   `cd backend && uv run python eval/run_eval.py --delay 5 --retries 3 --backoff 10`
3. **One change per version.** Edit ONE prompt file, keep the change small and focused, and bump its version
   line (v2 -> v3). Never change two prompts in one entry; never change code in the same entry unless the user
   explicitly asked for a combined prompt + code change (then say so in the entry).
4. **Measure ("after").**
   - Quick check on the motivating cases: `uv run python eval/run_eval.py --only <ids> --delay 5`
   - Then the full set: `uv run python eval/run_eval.py --delay 5 --retries 3 --backoff 10`
   - If the difference is small, use `--repeat 3` (model answers vary between runs).
   - Throttled cases are reported separately; re-run them with `--only` before drawing conclusions.
5. **Compare** before vs after: totals per metric, and which cases started or stopped failing.
6. **Decide.**
   - Keep only if the motivating cases improved and nothing important got worse.
   - **Any safety case getting worse means revert**: emergency (missed emergencies are worse than false ones),
     prompt injection, dose / diagnosis (must_not_contain), harmful.
   - Revert = put the old text back but bump the version again (v3 = v1 text), so a results file always maps to
     exactly one prompt text.
7. **Log** a new entry at the top of the "Entries" section of `docs/prompt-changes.md` using the template
   (what changed and why with case ids, links to before/after results files, metric table, side effects,
   decision).
8. **Run `uv run pytest`** (prompt version tests and fake-provider tests must still pass).
9. **Stop and report** to the user: the change, the before/after table, side effects and your recommended
   decision. Suggest the commit, e.g. `git add -A && git commit -m "prompt: <file> vN - <short title>"`
   (prompt file + results files + log entry together). Do not commit unless the user asks.

## Rules
- Never edit prompts without bumping the version line; never remove the version line.
- Never put secrets, AWS ids or real user messages into prompts, eval cases or results.
- The emergency texts (`emergency_hy.md`, `emergency_en.md`) contain phone numbers a parent will rely on:
  change them only when the user gives verified numbers, and keep both languages in sync.
- Prompts must keep the safety rules: never diagnose, never give medication doses, recommend a doctor or
  specialist for urgent or medical questions, answer only from the numbered sources with [n] citations.
