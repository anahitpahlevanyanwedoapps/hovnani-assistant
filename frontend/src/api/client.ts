import type {
  Conversation,
  FeedbackRequest,
  FeedbackResponse,
  LoginRequest,
  Message,
  RegisterRequest,
  ReviewItem,
  ReviewPage,
  ReviewQuery,
  SendMessageRequest,
  SendMessageResponse,
  User,
  UserMemory,
} from './types';

/** Auth always talks to the real backend; the session is an httpOnly cookie the browser sends by itself. */
export interface AuthApi {
  register(body: RegisterRequest): Promise<User>;
  /** sets the "session" cookie; returns nothing (204) */
  login(body: LoginRequest): Promise<void>;
  logout(): Promise<void>;
  me(): Promise<User>;
}

/** Chat: real HTTP (./realApi) or the in-browser mock (./mock/mockChatApi) until the chat backend exists. */
export interface ChatApi {
  listConversations(): Promise<Conversation[]>;
  getMessages(conversationId: string): Promise<Message[]>;
  deleteConversation(conversationId: string): Promise<void>;
  sendMessage(body: SendMessageRequest): Promise<SendMessageResponse>;
  /** 👍 / 👎 on an assistant answer; sending again replaces the earlier rating */
  sendFeedback(messageId: string, body: FeedbackRequest): Promise<FeedbackResponse>;
}

/** Superusers only (the backend answers 403 otherwise). Always the real backend. */
export interface AdminApi {
  listReview(query: ReviewQuery): Promise<ReviewPage>;
  markReviewed(messageId: string, note?: string): Promise<ReviewItem>;
}

/** What the assistant remembers about the signed-in user (the child's age). Always the real backend. */
export interface MemoryApi {
  get(): Promise<UserMemory>;
  /** forget everything remembered (204, also when nothing was saved) */
  clear(): Promise<void>;
}

export interface Api {
  auth: AuthApi;
  chat: ChatApi;
  admin: AdminApi;
  memory: MemoryApi;
}
