import type { Api } from './client';
import { api, publicRequest, refreshSession, tokenStore } from './http';
import type {
  AcceptedResponse,
  AuthResponse,
  Conversation,
  Message,
  RegisterResponse,
  SendMessageResponse,
  User,
} from './types';

function keepToken(res: AuthResponse): AuthResponse {
  tokenStore.set(res.accessToken);
  return res;
}

const enc = encodeURIComponent;

export const realApi: Api = {
  auth: {
    register: (body) => api.post<RegisterResponse>('/auth/register', body, publicRequest),
    verifyEmail: (body) => api.post<AuthResponse>('/auth/verify-email', body, publicRequest).then(keepToken),
    resendCode: (body) => api.post<AcceptedResponse>('/auth/resend-code', body, publicRequest),
    login: (body) => api.post<AuthResponse>('/auth/login', body, publicRequest).then(keepToken),
    loginWithGoogle: (idToken) => api.post<AuthResponse>('/auth/google', { idToken }, publicRequest).then(keepToken),
    refresh: () => refreshSession(),
    logout: () => api.post<void>('/auth/logout', undefined, publicRequest).finally(() => tokenStore.set(null)),
    logoutAll: () => api.post<void>('/auth/logout-all').finally(() => tokenStore.set(null)),
    forgotPassword: (body) => api.post<AcceptedResponse>('/auth/forgot-password', body, publicRequest),
    resetPassword: (body) => api.post<void>('/auth/reset-password', body, publicRequest),
    me: () => api.get<User>('/me'),
  },
  chat: {
    listConversations: () => api.get<Conversation[]>('/conversations'),
    getMessages: (id) => api.get<Message[]>(`/conversations/${enc(id)}/messages`),
    deleteConversation: (id) => api.delete(`/conversations/${enc(id)}`),
    sendMessage: (body) => api.post<SendMessageResponse>('/chat/messages', body),
  },
};
