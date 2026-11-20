import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';

// In development the backend (FastAPI) runs on :8000 and Vite proxies /api to it,
// so the browser sees a single origin — same as production behind nginx.
export default defineConfig(({ mode }) => {
  // '' = load every variable from .env files, not only VITE_* (DEV_API_PROXY_TARGET is dev-server only and
  // never reaches the browser bundle, because only VITE_* values are exposed to client code).
  const env = loadEnv(mode, process.cwd(), '');
  // Chat uses the real backend (conversations stored in SQLite). VITE_USE_MOCK_CHAT=true swaps in the old
  // in-browser mock for UI work without a backend. Compile-time constant: the mock is dropped when it's off.
  const useMockChat = env.VITE_USE_MOCK_CHAT === 'true';
  // 127.0.0.1 rather than "localhost": Node may resolve localhost to IPv6 (::1) while uvicorn listens on IPv4.
  const apiProxyTarget = env.DEV_API_PROXY_TARGET || 'http://127.0.0.1:8000';

  return {
    plugins: [react()],
    define: { __USE_MOCK_CHAT__: JSON.stringify(useMockChat) },
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': { target: apiProxyTarget, changeOrigin: true },
      },
    },
  };
});
