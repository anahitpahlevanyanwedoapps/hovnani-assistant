import type { Api } from './client';
import { api, publicRequest } from './http';
import type { Conversation, Message, SendMessageResponse, User } from './types';

const enc = encodeURIComponent;

export const realApi: Api = {
  auth: {
    register: (body) => api.post<User>('/auth/register', body, publicRequest),
    // OAuth2 password form (application/x-www-form-urlencoded): the email goes in "username"
    login: ({ email, password }) =>
      api.post<void>('/auth/login', new URLSearchParams({ username: email, password }), publicRequest),
    // public: if the session already ended, a 401 here is fine; we're signing out anyway
    logout: () => api.post<void>('/auth/logout', undefined, publicRequest),
    // public: on start-up a 401 just means "not signed in"
    me: () => api.get<User>('/users/me', publicRequest),
  },
  chat: {
    listConversations: () => api.get<Conversation[]>('/conversations'),
    getMessages: (id) => api.get<Message[]>(`/conversations/${enc(id)}/messages`),
    deleteConversation: (id) => api.delete(`/conversations/${enc(id)}`),
    // the answer can take up to 60 s on the server, longer than the default 30 s axios timeout
    sendMessage: (body) => api.post<SendMessageResponse>('/chat/messages', body, { timeout: 75_000 }),
  },
};
