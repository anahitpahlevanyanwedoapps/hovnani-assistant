import type { Api } from './client';
import { realApi } from './realApi';

/**
 * The rest of the app imports `api` and never cares whether chat is mocked.
 * Auth is always the real backend. Chat uses the in-browser mock until the chat backend exists; the mock is
 * loaded with a dynamic import so that, when it's disabled, the bundler drops it entirely.
 */
export const api: Api = {
  auth: realApi.auth,
  chat: __USE_MOCK_CHAT__ ? (await import('./mock/mockChatApi')).mockChatApi : realApi.chat,
  admin: realApi.admin,
  memory: realApi.memory,
};

export * from './types';
export { onUnauthorized } from './http';
