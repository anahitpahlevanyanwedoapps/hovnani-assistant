import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';

// In development the backend (FastAPI) runs on :8000 and Vite proxies /api to it,
// so the browser sees a single origin — same as production behind Apache.
export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_');
  // Mock API: on by default in `vite dev`; a production build uses the real API unless
  // VITE_USE_MOCK_API=true is set explicitly (a forgotten env var can't ship the mock).
  // Compile-time constant, so the bundler drops the mock entirely when it's off.
  const useMockApi =
    command === 'serve' ? env.VITE_USE_MOCK_API !== 'false' : env.VITE_USE_MOCK_API === 'true';

  return {
    plugins: [react()],
    define: { __USE_MOCK_API__: JSON.stringify(useMockApi) },
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': { target: 'http://localhost:8000', changeOrigin: true },
      },
    },
  };
});
