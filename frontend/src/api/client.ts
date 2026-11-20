import type {
  Conversation,
  LoginRequest,
  Message,
  RegisterRequest,
  SendMessageRequest,
  SendMessageResponse,
  User,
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
}

export interface Api {
  auth: AuthApi;
  chat: ChatApi;
}
