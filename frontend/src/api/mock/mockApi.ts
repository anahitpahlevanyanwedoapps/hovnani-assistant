/**
 * In-browser mock of the backend, so the UI works before FastAPI exists.
 *
 * ⚠️ DEV ONLY. It stores a fake "database" in localStorage, including plain passwords and a fake
 * refresh "cookie". The real backend hashes passwords (argon2id) and sets an httpOnly cookie —
 * none of this code ships to production when VITE_USE_MOCK_API=false.
 */
import i18n from '@/i18n';
import type { Api } from '../client';
import { tokenStore } from '../http';
import { ApiError, type AuthResponse, type Conversation, type Message, type User } from '../types';
import { mockReply } from './mockReplies';

const DB_KEY = 'assistant.mockdb.v1';
const COOKIE_KEY = 'assistant.mock.refreshCookie';
const CODE_TTL_MS = 15 * 60 * 1000;
const ACCESS_TTL_S = 15 * 60;

interface MockUser extends User {
  password: string | null;
  googleSub: string | null;
}
interface MockCode {
  email: string;
  purpose: 'verify' | 'reset';
  code: string;
  expiresAt: number;
  attempts: number;
}
interface MockDb {
  users: MockUser[];
  codes: MockCode[];
  sessions: { refreshToken: string; userId: string }[];
  conversations: (Conversation & { userId: string })[];
  messages: Message[];
  failedLogins: Record<string, number[]>;
}

const emptyDb = (): MockDb => ({
  users: [],
  codes: [],
  sessions: [],
  conversations: [],
  messages: [],
  failedLogins: {},
});

function load(): MockDb {
  try {
    const raw = localStorage.getItem(DB_KEY);
    return raw ? { ...emptyDb(), ...JSON.parse(raw) } : emptyDb();
  } catch {
    return emptyDb();
  }
}
function save(db: MockDb) {
  localStorage.setItem(DB_KEY, JSON.stringify(db));
}

const accessTokens = new Map<string, string>(); // token -> userId (memory, like a JWT would be)

const delay = (ms = 350 + Math.random() * 300) => new Promise((r) => setTimeout(r, ms));
const id = () => crypto.randomUUID();
const now = () => new Date().toISOString();
const sixDigits = () => String(Math.floor(100000 + Math.random() * 900000));
const normEmail = (e: string) => e.trim().toLowerCase();

function publicUser(u: MockUser): User {
  const { password: _p, googleSub: _g, ...rest } = u;
  void _p;
  void _g;
  return rest;
}

function requireCaptcha(token: string) {
  if (!token) throw new ApiError(400, 'captcha_failed');
}

function issueSession(db: MockDb, user: MockUser): AuthResponse {
  const refreshToken = id();
  db.sessions.push({ refreshToken, userId: user.id });
  save(db);
  localStorage.setItem(COOKIE_KEY, refreshToken); // stands in for the httpOnly cookie
  const accessToken = `mock.${id()}`;
  accessTokens.set(accessToken, user.id);
  tokenStore.set(accessToken);
  return { accessToken, expiresIn: ACCESS_TTL_S, user: publicUser(user) };
}

function newCode(db: MockDb, email: string, purpose: MockCode['purpose']): string {
  db.codes = db.codes.filter((c) => !(c.email === email && c.purpose === purpose));
  const code = sixDigits();
  db.codes.push({ email, purpose, code, expiresAt: Date.now() + CODE_TTL_MS, attempts: 0 });
  return code;
}

function consumeCode(db: MockDb, email: string, purpose: MockCode['purpose'], code: string) {
  const entry = db.codes.find((c) => c.email === email && c.purpose === purpose);
  if (!entry || entry.expiresAt < Date.now() || entry.attempts >= 5) throw new ApiError(400, 'invalid_code');
  if (entry.code !== code) {
    entry.attempts += 1;
    save(db);
    throw new ApiError(400, 'invalid_code');
  }
  db.codes = db.codes.filter((c) => c !== entry);
}

function currentUser(db: MockDb): MockUser {
  const token = tokenStore.get();
  const userId = token ? accessTokens.get(token) : undefined;
  const user = userId ? db.users.find((u) => u.id === userId) : undefined;
  if (!user) throw new ApiError(401, 'unauthorized');
  return user;
}

const mockChatApi: Api['chat'] = {
  async listConversations() {
    await delay(200);
    const db = load();
    const user = currentUser(db);
    return db.conversations
      .filter((c) => c.userId === user.id)
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
      .map(({ userId: _u, ...c }) => {
        void _u;
        return c;
      });
  },

  async getMessages(conversationId) {
    await delay(200);
    const db = load();
    const user = currentUser(db);
    const conv = db.conversations.find((c) => c.id === conversationId && c.userId === user.id);
    if (!conv) throw new ApiError(404, 'not_found');
    return db.messages.filter((m) => m.conversationId === conversationId);
  },

  async deleteConversation(conversationId) {
    await delay(200);
    const db = load();
    const user = currentUser(db);
    db.conversations = db.conversations.filter((c) => !(c.id === conversationId && c.userId === user.id));
    db.messages = db.messages.filter((m) => m.conversationId !== conversationId);
    save(db);
  },

  async sendMessage({ conversationId, content }) {
    await delay(1200 + Math.random() * 800);
    const db = load();
    const user = currentUser(db);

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

    const { userId: _u, ...conversation } = conv;
    void _u;
    return { conversation, userMessage, assistantMessage };
  },
};

export const mockApi: Api = {
  auth: {
    async register({ name, email, password, captchaToken }) {
      await delay();
      requireCaptcha(captchaToken);
      const db = load();
      const e = normEmail(email);
      let user = db.users.find((u) => u.email === e);
      if (user?.emailVerified) {
        // Don't reveal that the email exists — same response. (Backend would email the owner instead.)
        return { email: e, verificationRequired: true };
      }
      if (!user) {
        user = {
          id: id(),
          email: e,
          name: name.trim(),
          role: 'user',
          emailVerified: false,
          password,
          googleSub: null,
        };
        db.users.push(user);
      } else {
        user.name = name.trim();
        user.password = password;
      }
      const code = newCode(db, e, 'verify');
      save(db);
      return { email: e, verificationRequired: true, devCode: code };
    },

    async verifyEmail({ email, code }) {
      await delay();
      const db = load();
      const e = normEmail(email);
      consumeCode(db, e, 'verify', code.trim());
      const user = db.users.find((u) => u.email === e);
      if (!user) throw new ApiError(400, 'invalid_code');
      user.emailVerified = true;
      return issueSession(db, user);
    },

    async resendCode({ email, captchaToken }) {
      await delay();
      requireCaptcha(captchaToken);
      const db = load();
      const e = normEmail(email);
      const user = db.users.find((u) => u.email === e && !u.emailVerified);
      if (!user) return { ok: true };
      const code = newCode(db, e, 'verify');
      save(db);
      return { ok: true, devCode: code };
    },

    async login({ email, password, captchaToken }) {
      await delay();
      requireCaptcha(captchaToken);
      const db = load();
      const e = normEmail(email);
      const recent = (db.failedLogins[e] ?? []).filter((t) => Date.now() - t < 60_000);
      if (recent.length >= 5) throw new ApiError(429, 'rate_limited');

      const user = db.users.find((u) => u.email === e);
      if (!user || !user.password || user.password !== password) {
        db.failedLogins[e] = [...recent, Date.now()];
        save(db);
        throw new ApiError(401, 'invalid_credentials');
      }
      delete db.failedLogins[e];
      if (!user.emailVerified) {
        const code = newCode(db, e, 'verify');
        save(db);
        throw Object.assign(new ApiError(403, 'email_not_verified'), { devCode: code });
      }
      return issueSession(db, user);
    },

    async loginWithGoogle(idToken) {
      await delay();
      if (!idToken) throw new ApiError(401, 'google_failed');
      const db = load();
      // Real backend: verify the ID token signature, aud, iss and email_verified with google-auth.
      const sub = 'mock-google-sub';
      const email = 'demo.user@gmail.com';
      let user = db.users.find((u) => u.googleSub === sub) ?? db.users.find((u) => u.email === email);
      if (!user) {
        user = {
          id: id(),
          email,
          name: 'Demo User',
          role: 'user',
          emailVerified: true,
          password: null,
          googleSub: sub,
        };
        db.users.push(user);
      } else {
        user.googleSub = sub; // link Google to an existing account with the same verified email
        user.emailVerified = true;
      }
      return issueSession(db, user);
    },

    refresh() {
      // single-flight, like the real client (React StrictMode calls effects twice in dev)
      mockRefreshPromise ??= mockRefresh().finally(() => {
        mockRefreshPromise = null;
      });
      return mockRefreshPromise;
    },

    async logout() {
      await delay(150);
      const db = load();
      const cookie = localStorage.getItem(COOKIE_KEY);
      db.sessions = db.sessions.filter((s) => s.refreshToken !== cookie);
      save(db);
      localStorage.removeItem(COOKIE_KEY);
      const token = tokenStore.get();
      if (token) accessTokens.delete(token);
      tokenStore.set(null);
    },

    async logoutAll() {
      await delay(150);
      const db = load();
      const user = currentUser(db);
      db.sessions = db.sessions.filter((s) => s.userId !== user.id);
      save(db);
      localStorage.removeItem(COOKIE_KEY);
      for (const [t, uid] of accessTokens) if (uid === user.id) accessTokens.delete(t);
      tokenStore.set(null);
    },

    async forgotPassword({ email, captchaToken }) {
      await delay();
      requireCaptcha(captchaToken);
      const db = load();
      const e = normEmail(email);
      const user = db.users.find((u) => u.email === e);
      if (!user) return { ok: true }; // same response either way
      const code = newCode(db, e, 'reset');
      save(db);
      return { ok: true, devCode: code };
    },

    async resetPassword({ email, code, newPassword }) {
      await delay();
      const db = load();
      const e = normEmail(email);
      consumeCode(db, e, 'reset', code.trim());
      const user = db.users.find((u) => u.email === e);
      if (!user) throw new ApiError(400, 'invalid_code');
      user.password = newPassword;
      user.emailVerified = true;
      db.sessions = db.sessions.filter((s) => s.userId !== user.id); // reset kills all sessions
      save(db);
    },

    async me() {
      await delay(100);
      return publicUser(currentUser(load()));
    },
  },
  chat: mockChatApi,
};

let mockRefreshPromise: Promise<AuthResponse> | null = null;

async function mockRefresh(): Promise<AuthResponse> {
  await delay(150);
  const db = load();
  const cookie = localStorage.getItem(COOKIE_KEY);
  const session = cookie ? db.sessions.find((s) => s.refreshToken === cookie) : undefined;
  const user = session ? db.users.find((u) => u.id === session.userId) : undefined;
  if (!session || !user) {
    localStorage.removeItem(COOKIE_KEY);
    throw new ApiError(401, 'unauthorized');
  }
  db.sessions = db.sessions.filter((s) => s !== session); // rotation: old refresh token is now dead
  return issueSession(db, user);
}
