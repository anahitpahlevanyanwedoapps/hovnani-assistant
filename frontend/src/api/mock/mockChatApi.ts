/**
 * In-browser mock of the CHAT backend, used until the real chat API exists. Auth is always real.
 *
 * ⚠️ DEMO ONLY. Conversations live in this browser's localStorage, per signed-in user. Each call first asks the
 * real backend who is signed in (GET /api/users/me, a protected call), so an expired session still sends the
 * user to /login exactly like a real chat request would.
 */
import i18n from '@/i18n';
import type { ChatApi } from '../client';
import { api } from '../http';
import { ApiError, type Conversation, type Message, type User } from '../types';
import { mockReply } from './mockReplies';

const DB_KEY = 'assistant.mockchat.v1';

interface MockDb {
  conversations: (Conversation & { userId: string })[];
  messages: Message[];
}

// The old full mock (auth + chat) kept users with plain-text passwords here. Remove it.
try {
  localStorage.removeItem('assistant.mockdb.v1');
  localStorage.removeItem('assistant.mock.refreshCookie');
} catch {
  /* storage unavailable */
}

function load(): MockDb {
  try {
    const raw = localStorage.getItem(DB_KEY);
    return raw ? { conversations: [], messages: [], ...JSON.parse(raw) } : { conversations: [], messages: [] };
  } catch {
    return { conversations: [], messages: [] };
  }
}
function save(db: MockDb) {
  localStorage.setItem(DB_KEY, JSON.stringify(db));
}

const delay = (ms = 350 + Math.random() * 300) => new Promise((r) => setTimeout(r, ms));
const id = () => crypto.randomUUID();
const now = () => new Date().toISOString();

/** Real backend call: 401 here → the app's normal "session ended → /login" path. */
const currentUser = () => api.get<User>('/users/me');

function strip({ userId: _u, ...c }: Conversation & { userId: string }): Conversation {
  void _u;
  return c;
}

export const mockChatApi: ChatApi = {
  async listConversations() {
    const user = await currentUser();
    await delay(200);
    return load()
      .conversations.filter((c) => c.userId === user.id)
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
      .map(strip);
  },

  async getMessages(conversationId) {
    const user = await currentUser();
    await delay(200);
    const db = load();
    const conv = db.conversations.find((c) => c.id === conversationId && c.userId === user.id);
    if (!conv) throw new ApiError(404, 'not_found');
    return db.messages.filter((m) => m.conversationId === conversationId);
  },

  async deleteConversation(conversationId) {
    const user = await currentUser();
    await delay(200);
    const db = load();
    const owned = db.conversations.some((c) => c.id === conversationId && c.userId === user.id);
    if (!owned) return;
    db.conversations = db.conversations.filter((c) => c.id !== conversationId);
    db.messages = db.messages.filter((m) => m.conversationId !== conversationId);
    save(db);
  },

  async sendMessage({ conversationId, content }) {
    const user = await currentUser();
    await delay(1200 + Math.random() * 800);
    const db = load();

    let conv = conversationId
      ? db.conversations.find((c) => c.id === conversationId && c.userId === user.id)
      : undefined;
    if (conversationId && !conv) throw new ApiError(404, 'not_found');
    if (!conv) {
      const title = content.trim().replace(/\s+/g, ' ').slice(0, 60);
      conv = { id: id(), userId: user.id, title, createdAt: now(), updatedAt: now() };
      db.conversations.push(conv);
    }

    const userMessage: Message = {
      id: id(),
      conversationId: conv.id,
      role: 'user',
      content: content.trim(),
      createdAt: now(),
    };
    const reply = mockReply(content, i18n.language);
    const assistantMessage: Message = {
      id: id(),
      conversationId: conv.id,
      role: 'assistant',
      content: reply.content,
      createdAt: new Date(Date.now() + 1).toISOString(),
      citations: reply.citations.map((c) => ({ ...c, id: id() })),
      referral: reply.referral,
      status: reply.status,
    };
    db.messages.push(userMessage, assistantMessage);
    conv.updatedAt = assistantMessage.createdAt;
    save(db);

    return { conversation: strip(conv), userMessage, assistantMessage };
  },

  async sendFeedback(messageId, { rating, comment }) {
    const user = await currentUser();
    await delay(150);
    const db = load();
    const message = db.messages.find((m) => m.id === messageId);
    const owned = message && db.conversations.some((c) => c.id === message.conversationId && c.userId === user.id);
    if (!message || !owned) throw new ApiError(404, 'not_found');
    message.feedback = rating;
    save(db);
    return { messageId, rating, comment: comment ?? null, createdAt: now() };
  },
};
