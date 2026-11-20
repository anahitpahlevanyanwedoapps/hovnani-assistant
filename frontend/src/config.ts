/** Runtime config read from Vite env (only public values — never secrets). */
export const config = {
  /** decided at build time in vite.config.ts (dev: on unless "false"; build: off unless "true") */
  useMockApi: __USE_MOCK_API__,
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL || '/api',
  googleClientId: import.meta.env.VITE_GOOGLE_CLIENT_ID || '',
  recaptchaSiteKey: import.meta.env.VITE_RECAPTCHA_SITE_KEY || '',
} as const;
