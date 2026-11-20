/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_USE_MOCK_CHAT?: string;
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

/** Set by vite.config.ts `define` — true when chat uses the in-browser mock. */
declare const __USE_MOCK_CHAT__: boolean;
