import type {
  AcceptedResponse,
  AuthResponse,
  Conversation,
  EmailWithCaptcha,
  LoginRequest,
  Message,
  RegisterRequest,
  RegisterResponse,
  ResetPasswordRequest,
  SendMessageRequest,
  SendMessageResponse,
  User,
  VerifyEmailRequest,
} from './types';

/** One interface, two implementations: real HTTP (./realApi) and in-browser mock (./mock). */
export interface AuthApi {
  register(body: RegisterRequest): Promise<RegisterResponse>;
  verifyEmail(body: VerifyEmailRequest): Promise<AuthResponse>;
  resendCode(body: EmailWithCaptcha): Promise<AcceptedResponse>;
  login(body: LoginRequest): Promise<AuthResponse>;
  /** idToken = Google Identity Services credential (JWT); verified server-side */
  loginWithGoogle(idToken: string): Promise<AuthResponse>;
  refresh(): Promise<AuthResponse>;
  logout(): Promise<void>;
  logoutAll(): Promise<void>;
  forgotPassword(body: EmailWithCaptcha): Promise<AcceptedResponse>;
  resetPassword(body: ResetPasswordRequest): Promise<void>;
  me(): Promise<User>;
}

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
