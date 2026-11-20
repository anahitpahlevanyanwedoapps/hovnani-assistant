import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';

// In development the backend (FastAPI) runs on :8000 and Vite proxies /api to it,
// so the browser sees a single origin — same as production behind nginx.
export default defineConfig(({ mode }) => {
  // '' = load every variable from .env files, not only VITE_* (DEV_API_PROXY_TARGET is dev-server only and
  // never reaches the browser bundle, because only VITE_* values are exposed to client code).
  const env = loadEnv(mode, process.cwd(), '');
  // Auth always uses the real backend. Chat answers come from the in-browser mock (dev AND build) until the
  // chat backend exists; set VITE_USE_MOCK_CHAT=false to call the real chat endpoints.
  // Compile-time constant, so the bundler drops the mock entirely when it's off.
  const useMockChat = env.VITE_USE_MOCK_CHAT !== 'false';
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
