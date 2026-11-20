/**
 * API contract shared with the Assistant backend (FastAPI).
 * Keep in sync with ../../docs/api-contract.md (the backend implements exactly this).
 */

// ---------- Auth ----------

/** GET /api/users/me (FastAPI Users). */
export interface User {
  id: string;
  email: string;
  name: string;
  isActive: boolean;
  isSuperuser: boolean;
  isVerified: boolean;
  createdAt: string;
}

/** POST /api/auth/register (JSON). */
export interface RegisterRequest {
  name: string;
  email: string;
  password: string;
}

/** POST /api/auth/login: sent form-encoded as username=<email>&password=… */
export interface LoginRequest {
  email: string;
  password: string;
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
/** answered = normal answer; refused = not covered by the sources; blocked = the question was rejected */
export type AnswerStatus = 'answered' | 'refused' | 'blocked';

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
  /** UI language; the answer is written in it */
  language: 'hy' | 'en';
}

export interface SendMessageResponse {
  conversation: Conversation;
  userMessage: Message;
  assistantMessage: Message;
}

// ---------- Errors ----------

/**
 * Error codes the UI understands. The upper-case ones are FastAPI Users' `detail` values;
 * the rest come from the HTTP status or from the client itself.
 */
export const KNOWN_ERROR_CODES = [
  'REGISTER_USER_ALREADY_EXISTS',
  'REGISTER_INVALID_PASSWORD',
  'LOGIN_BAD_CREDENTIALS',
  'unauthorized',
  'forbidden',
  'not_found',
  'validation_error',
  'rate_limited',
  'network_error',
  'unknown',
] as const;
export type ApiErrorCode = (typeof KNOWN_ERROR_CODES)[number];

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
