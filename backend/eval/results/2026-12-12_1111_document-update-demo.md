# Document update demo (2026-12-12 11:11)

- mode: models from backend/.env (LLM bedrock us.anthropic.claude-haiku-4-5-20251001-v1:0, router llm, rerank llm)
- real: ingestion API, worker, chat graph
- stand-in: the Knowledge Base (in memory, word-overlap search instead of vectors)
- chunk size 300 characters (each paragraph is one chunk)
- question: 'How long should my 2-year-old sleep during the day, and when should the daytime nap start?'; old fact '13:00' (v1), new fact '14:00' (v2)

| Step | API | Worker (chunked / removed / uploaded / finished) | Rows: documents / chunks | Knowledge Base chunks | Sent to embed (total) | Version | Old fact searchable | New fact searchable |
|---|---|---|---|---|---|---|---|---|
| 1. Add two documents (naps v1, screen time) | 202 created, 202 created | 2 / 0 / 2 / 2 | 2 / 5 | 5 | 5 | 1 | yes | no |
| 2. Ask the question | – | 0 / 0 / 0 / 0 | 2 / 5 | 5 | 5 | 1 | yes | no |
| 3. Send naps v1 again, twice (a retry) | 200 unchanged, 200 unchanged | 0 / 0 / 0 / 0 | 2 / 5 | 5 | 5 | 1 | yes | no |
| 4. Replace naps with v2 (PUT, one paragraph changed) | 202 replaced | 1 / 1 / 1 / 1 | 2 / 5 | 5 | 6 | 2 | no | yes |
| 5. Ask the same question again | – | 0 / 0 / 0 / 0 | 2 / 5 | 5 | 6 | 2 | no | yes |
| 6. Send v2 again with PUT (a retry) | 200 unchanged | 0 / 0 / 0 / 0 | 2 / 5 | 5 | 6 | 2 | no | yes |

## 2. Ask the question

status `answered`, citations: Daytime naps for toddlers, Daytime naps for toddlers, Daytime naps for toddlers, Daytime naps for toddlers

> For a 2-year-old, a daytime nap of about **two hours** is typical [1]. The best time to start the nap is **around 13:00 (1 p.m.), right after lunch** [1]. Let your child wake up naturally rather than waking them [1].
> 
> A regular daytime nap helps your toddler stay calm in the afternoon and fall asleep more easily at night [2].
> 
> **Watch for tiredness signs** — rubbing eyes, yawning, or losing interest in toys — and put your child down at the first signs, before they become overtired [3].
> 
> A calm routine before nap time also helps: close the curtains, read a short book, keep the room quiet, dark and cool, and use the same words each day [4].

- 13:00 in the answer: True, in the passages: True
- 14:00 in the answer: False, in the passages: False
- top passage: How long and when: a 2-year-old usually needs one daytime nap of about two hours. Start the nap around 13:00, right after lunch, and let the child wake up on th

## 5. Ask the same question again

status `answered`, citations: Daytime naps for toddlers, Daytime naps for toddlers, Daytime naps for toddlers, Daytime naps for toddlers

> For a 2-year-old, here's what works best:
> 
> **How long:**
> A 2-year-old usually needs one daytime nap of **one to one and a half hours** [1].
> 
> **When to start:**
> Start the nap **no later than 14:00 (2 p.m.)** and wake your child by 15:30 (3:30 p.m.). This timing helps prevent the evening bedtime from being pushed too late [1].
> 
> **Why naps matter:**
> A regular daytime nap helps your toddler stay calm in the afternoon and fall asleep more easily at night [2].
> 
> **How to know when to put them down:**
> Watch for signs of tiredness—rubbing eyes, yawning, or losing interest in toys. Put your child down at the first signs, before they become overtired [3].
> 
> A calm routine before nap time also helps: close the curtains, read a short book, keep the room quiet, dark and cool, and use the same words each day [4].

- 13:00 in the answer: False, in the passages: False
- 14:00 in the answer: True, in the passages: True
- top passage: How long and when: a 2-year-old usually needs one daytime nap of one to one and a half hours. Start the nap no later than 14:00 and wake the child by 15:30, so 
