---
name: add-collection
description: Add, enable or disable a knowledge collection (a section such as parenting, school, faith) in the Hovnani Assistant. Use when a new Hovnani app starts writing documents to the Knowledge Base under a new collection slug, or when a collection is switched on or off.
---

# Adding (or enabling / disabling) a knowledge collection

A collection is a label on every Knowledge Base document (metadata `collection`) and an entry in
`backend/app/knowledge/collections.yaml`. The chat only READS the Knowledge Base; documents are written by the
ingestion pipeline (or another writer following `docs/knowledge-contract.md`). For the Ingestion API to accept the
new category, also add it to the right app in `backend/app/ingestion/apps.yaml`. A collection only works when
BOTH sides use the same slug.

Read `docs/knowledge-contract.md`, `backend/app/knowledge/collections.yaml` and `collections.py` before starting.

## Steps

1. **Confirm the slug** with the user: lowercase, letters/digits/underscore, not "none", and exactly the value the
   writing app puts in `metadataAttributes.collection`. Ask which documents already exist under it.
2. **collections.yaml**: add the entry (or set `enabled: true/false`): `slug`, `name_hy`, `name_en`,
   `description` (English, 2–4 sentences, for the router), `examples` (5 short Armenian questions),
   `answer_rules`, `specialist_kind` (family | medical | priest | null). Keep the comment style of the file.
3. **Router**: the router prompt is built from the enabled collections, but check `prompts/router.md` for any
   hard-coded collection names or examples. If you change `router.md`, that is a prompt change: follow the
   `prompt-change` skill (bump version, measure, log).
4. **Fake router keywords** (`app/chat/ai/nodes/route.py`): add a few whole-word hy/en keywords for the new collection
   so development without AWS still routes it; make sure they don't overlap existing ones (e.g. «դպրոց» inside
   «նախադպրոցական»). Add or extend the fallback-router tests.
5. **Other texts that list collections** (off_topic / converse / clarify texts, frontend hy.json / en.json if any
   collection names are shown): check they read from collections.yaml or update them.
6. **Eval cases** (`backend/eval/cases.yaml`): add at least 3 normal cases answered by the new collection's
   documents (with expected source titles), 1 "not covered" case, and 1 ambiguous case between the new and an
   existing collection. When disabling a collection, update or remove the cases that expect it.
7. **Run** `uv run pytest`, then the evaluation (`uv run python eval/run_eval.py --delay 5 --retries 3 --backoff 10`).
8. **Log** a "code/config change" entry in `docs/prompt-changes.md` (what was added, results before/after,
   routing accuracy for the new and the existing collections).
9. **Docs**: update the list of collections in `docs/knowledge-contract.md` and the README.
10. **Stop and report** with the results; suggest the commit
    (`git add -A && git commit -m "collections: add <slug>"`). Do not commit unless the user asks.

## Rules
- Never search without a collection filter; never route to a disabled collection.
- Do not create or upload Knowledge Base documents from the Assistant; that is the owning app's job.
- Existing collections must not get worse: if routing accuracy for them drops, improve descriptions/examples
  before keeping the change.
