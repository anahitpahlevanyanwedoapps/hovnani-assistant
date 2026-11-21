# Hovnani Assistant: API contract

The frontend (`frontend/src/api/realApi.ts`, types in `frontend/src/api/types.ts`) and the backend (FastAPI,
`backend/app`) implement exactly this.

- Base path: `/api`, same origin (the Vite dev proxy / nginx forwards it to the backend).
- JSON in/out with **camelCase** keys. Login is the only form-encoded request.
- **Session:** an httpOnly cookie `session` (SameSite=Strict, `Secure` in production, 7 days). The session row is
  stored in SQLite, so logout really ends it. The browser sends the cookie by itself (`withCredentials`).
- Every request also sends `X-Requested-With: XMLHttpRequest`.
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
}
Citation = { id, sourceTitle, author: string | null, page: number | null, collection: string, url: string | null }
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

## Health

`GET /api/health` → `{"status": "ok"}`, no session needed (used by the Docker healthcheck).
