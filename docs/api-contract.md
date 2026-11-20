# Hovnani Assistant — API contract (v0)

The frontend already uses exactly these endpoints (see `frontend/src/api/realApi.ts` and `types.ts`).
The Assistant backend (FastAPI) must implement them so we can switch `VITE_USE_MOCK_API=false` with no UI changes.

- Base path: `/api` (same origin; Apache / Vite proxy forwards it to FastAPI)
- JSON in/out, field names in **camelCase** (use Pydantic `alias_generator=to_camel`, `populate_by_name=True`)
- Every request carries `X-Requested-With: XMLHttpRequest`. Reject cookie-authenticated requests without it (CSRF).
- Errors: `{ "code": "<error_code>", "message": "<human text>" }` with a matching HTTP status

## Tokens

| | Access token | Refresh token |
|---|---|---|
| Format | JWT (HS256 or RS256): `sub`, `role`, `exp`, `iat`, `jti` | 32+ random bytes, opaque |
| Lifetime | 15 min | 30 days |
| Where | JSON body → kept **in memory** by the SPA → `Authorization: Bearer` | **httpOnly; Secure; SameSite=Strict; Path=/api/auth** cookie `refresh_token` |
| Server storage | none | **SHA-256 hash** in `refresh_tokens` with `family_id`, `expires_at`, `revoked_at` |

**Rotation:** every `/auth/refresh` revokes the presented token and issues a new one in the same family.
If a revoked token is ever presented again → revoke the **whole family** (likely theft) and return 401.

## Auth endpoints

| Method | Path | Body | Success | Captcha | Notes |
|---|---|---|---|---|---|
| POST | `/auth/register` | `{name, email, password, captchaToken}` | `200 {email, verificationRequired: true}` | ✅ `register` | Same response if the email already exists (no enumeration). Sends 6-digit code. |
| POST | `/auth/verify-email` | `{email, code}` | `200 AuthResponse` + sets cookie | – | Code: hashed, 15-min TTL, max 5 attempts |
| POST | `/auth/resend-code` | `{email, captchaToken}` | `200 {ok: true}` | ✅ `resend_code` | Always `ok` |
| POST | `/auth/login` | `{email, password, captchaToken}` | `200 AuthResponse` + cookie | ✅ `login` | 401 `invalid_credentials`; 403 `email_not_verified` (only after the password is correct; also resend a code) |
| POST | `/auth/google` | `{idToken}` | `200 AuthResponse` + cookie | – | Verify with `google.oauth2.id_token.verify_oauth2_token`: `aud`=client ID, `iss`=accounts.google.com, `email_verified`=true. Link to an existing user with the same email. |
| POST | `/auth/refresh` | – (cookie) | `200 AuthResponse` + new cookie | – | 401 `unauthorized` if missing/expired/revoked |
| POST | `/auth/logout` | – (cookie) | `204` | – | Revoke this refresh token, clear cookie |
| POST | `/auth/logout-all` | – (Bearer) | `204` | – | Revoke all of the user's refresh tokens |
| POST | `/auth/forgot-password` | `{email, captchaToken}` | `200 {ok: true}` | ✅ `forgot_password` | Always `ok`; sends code if the account exists |
| POST | `/auth/reset-password` | `{email, code, newPassword}` | `204` | – | Revoke all sessions after reset |
| GET | `/me` | – | `200 User` | – | |

`AuthResponse = { accessToken, expiresIn, user: User }`
`User = { id, email, name, role: 'user'|'admin', emailVerified, avatarUrl? }`

### reCAPTCHA v3 (server side)
POST `https://www.google.com/recaptcha/api/siteverify` with `secret` + `response`.
Accept only if `success`, `action` matches the endpoint, `hostname` is ours and `score >= 0.5` (tune later).
Failure → `400 captcha_failed`. In local dev (`RECAPTCHA_SECRET` empty) accept `dev-token`.

### Rate limits (slowapi)
- login: 5/min per IP+email, 20/hour per IP → `429 rate_limited`
- register / resend / forgot: 3/min per IP
- add growing delay after repeated failed logins for one account

### Passwords
argon2id (`pwdlib[argon2]`), 8–128 chars. Never log passwords, codes or tokens.

## Chat endpoints (Bearer required)

| Method | Path | Body | Success |
|---|---|---|---|
| GET | `/conversations` | – | `Conversation[]` newest first |
| GET | `/conversations/{id}/messages` | – | `Message[]` oldest first (404 if not the user's) |
| DELETE | `/conversations/{id}` | – | `204` |
| POST | `/chat/messages` | `{conversationId?, content}` (1–2000 chars) | `SendMessageResponse` |

- `POST /chat/messages` without `conversationId` creates a conversation (title = first 60 chars).
- Rate-limit sends per user (e.g. 20/min) → `429 rate_limited`. Plans/quotas are a product concern (Parenting, later), not part of v0.
- Later this endpoint gets a streaming variant (SSE). The response shape stays the same, so the UI won't change.

```ts
Conversation = { id, title: string|null, createdAt, updatedAt }
Message = {
  id, conversationId, role: 'user'|'assistant', content, createdAt,
  citations?: { id, sourceTitle, author?, page?, collection: string, url? }[],   // collection = 'parenting' | 'faith' | …
  referral?: { kind: 'family'|'medical'|'priest', urgent: boolean } | null,  // a suggestion only; shown as a notice
  status?: 'answered'|'refused'
}
SendMessageResponse = { conversation, userMessage, assistantMessage }
```

## Error codes
`invalid_credentials`, `email_not_verified`, `invalid_code`, `rate_limited`, `captcha_failed`,
`google_failed`, `unauthorized`, `forbidden`, `not_found`, `validation_error`
