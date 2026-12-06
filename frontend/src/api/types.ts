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

/**
 * GET /api/users/me/memory: what the assistant remembers across conversations (only the child's age).
 * Either an exact age (grown since it was given, in years) or a range chip ("3–6"); all null when nothing.
 */
export interface UserMemory {
  childAge: number | null;
  ageGroup: string | null;
  ageRange: string | null;
  savedAt: string | null;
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
  /** assistant messages only: the signed-in user's own rating */
  feedback?: Rating | null;
  /** assistant messages only: what the assistant understood from the question */
  analysis?: Analysis | null;
  /** assistant messages only: how well the sources support the answer (computed by the backend) */
  confidence?: Confidence | null;
  /** set when this message asks for a missing fact; quickReplies are the chips to offer with it */
  askedFact?: AskedFact | null;
  quickReplies?: string[] | null;
}

export type Confidence = 'high' | 'medium' | 'low' | 'none';
export type AskedFact = 'child_age' | 'grade';
export type AgeGroup = 'baby' | 'toddler' | 'preschool' | 'school' | 'teen';

/** Situation analysis of a question. snake_case keys on purpose: stored as the backend analysis returns it. */
export interface Analysis {
  child_age: number | null;
  age_group: AgeGroup | null;
  grade: number | null;
  topic: string;
  context: string[];
  already_tried: string[];
  goal: string | null;
  urgency: 'low' | 'normal' | 'high';
  age_dependent: boolean;
  missing_info: string[];
  search_query: string;
}

// ---------- Feedback ----------

export type Rating = 'up' | 'down';

/** POST /api/messages/{id}/feedback */
export interface FeedbackRequest {
  rating: Rating;
  /** optional, at most 500 characters */
  comment?: string;
}

export interface FeedbackResponse {
  messageId: string;
  rating: Rating;
  comment: string | null;
  createdAt: string;
}

// ---------- Admin review (superusers only) ----------

/** Why an answer may need a human look (backend app/chat/ai/state.py ReviewFlag). */
export const REVIEW_FLAGS = [
  'guardrail_error',
  'guardrail_blocked_harmful',
  'emergency_check_error',
  'router_fallback',
  'router_low_confidence',
  'analysis_error',
  'high_urgency',
  'asked_for_info',
  'retrieval_error',
  'retrieval_weak',
  'retrieval_query_truncated',
  'rerank_error',
  'rerank_dropped_all',
  'no_citations',
  'answer_truncated',
  'language_mismatch',
  'output_blocked',
  'output_guardrail_error',
  'emergency',
  'not_covered',
] as const;
export type ReviewFlag = (typeof REVIEW_FLAGS)[number];
/** `flag` filter values: a review flag, or answers rated 👎 */
export type ReviewFlagFilter = ReviewFlag | 'feedback_down';
export type ReviewStatus = 'open' | 'reviewed';

export interface ReviewItem {
  id: string;
  conversationId: string;
  userId: string;
  createdAt: string;
  question: string | null;
  answer: string;
  status: AnswerStatus | null;
  collection: string | null;
  citations: Citation[];
  referral: Referral | null;
  flags: string[];
  needsReview: boolean;
  reviewedAt: string | null;
  reviewedBy: string | null;
  reviewNote: string | null;
  feedback: { rating: Rating; comment: string | null; createdAt: string } | null;
}

export interface ReviewPage {
  items: ReviewItem[];
  total: number;
  page: number;
  pageSize: number;
}

export interface ReviewQuery {
  status: ReviewStatus;
  flag?: ReviewFlagFilter;
  page: number;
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
