/** Runtime config read from Vite env (only public values — never secrets). */
export const config = {
  /** decided at build time in vite.config.ts: chat answers come from the in-browser mock (auth is always real) */
  useMockChat: __USE_MOCK_CHAT__,
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL || '/api',
} as const;
