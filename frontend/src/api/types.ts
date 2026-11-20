/**
 * API contract shared with the Assistant backend (FastAPI).
 * Keep in sync with ../../docs/api-contract.md (the backend implements exactly this).
 */

export type Role = 'user' | 'admin';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  emailVerified: boolean;
  avatarUrl?: string | null;
}

/** Returned by login / google / verify-email / refresh. The refresh token is NOT here — it's an httpOnly cookie. */
export interface AuthResponse {
  accessToken: string;
  /** seconds until the access token expires */
  expiresIn: number;
  user: User;
}

export interface RegisterRequest {
  name: string;
  email: string;
  password: string;
  captchaToken: string;
}

export interface RegisterResponse {
  email: string;
  verificationRequired: true;
  /** Only ever set by the mock API so you can test without SMTP. */
  devCode?: string;
}

export interface LoginRequest {
  email: string;
  password: string;
  captchaToken: string;
}

export interface VerifyEmailRequest {
  email: string;
  code: string;
}

export interface EmailWithCaptcha {
  email: string;
  captchaToken: string;
}

export interface ResetPasswordRequest {
  email: string;
  code: string;
  newPassword: string;
}

/** Message returned for "if the email exists, we sent a code" style endpoints. */
export interface AcceptedResponse {
  ok: true;
  devCode?: string;
}

// ---------- Chat ----------

/** Knowledge collection a source belongs to, e.g. "parenting", "faith" (data, not hard-coded). */
export type CollectionSlug = string;
/** The Assistant only *suggests* which kind of human help fits; it never books anything. */
export type SpecialistKind = 'family' | 'medical' | 'priest';

export interface Citation {
  id: string;
  sourceTitle: string;
  author?: string | null;
  page?: number | null;
  collection: CollectionSlug;
  /** e.g. hovnani.am link for faith content */
  url?: string | null;
}

export interface Referral {
  kind: SpecialistKind;
  urgent: boolean;
}

export type MessageRole = 'user' | 'assistant';
/** answered = normal answer with sources; refused = not covered by the sources */
export type AnswerStatus = 'answered' | 'refused';

export interface Message {
  id: string;
  conversationId: string;
  role: MessageRole;
  content: string;
  createdAt: string;
  citations?: Citation[];
  referral?: Referral | null;
  status?: AnswerStatus;
}

export interface Conversation {
  id: string;
  title: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SendMessageRequest {
  /** omit to start a new conversation */
  conversationId?: string;
  content: string;
}

export interface SendMessageResponse {
  conversation: Conversation;
  userMessage: Message;
  assistantMessage: Message;
}

// ---------- Errors ----------

/** Machine-readable error codes the backend returns as { "code": "...", "message": "..." } */
export type ApiErrorCode =
  | 'invalid_credentials'
  | 'email_not_verified'
  | 'email_taken'
  | 'invalid_code'
  | 'rate_limited'
  | 'captcha_failed'
  | 'google_failed'
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'validation_error'
  | 'network_error'
  | 'unknown';

export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode;

  constructor(status: number, code: ApiErrorCode, message?: string) {
    super(message ?? code);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}
