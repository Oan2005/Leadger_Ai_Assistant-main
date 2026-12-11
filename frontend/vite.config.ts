import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const backend = env.VITE_BACKEND_ORIGIN || 'http://127.0.0.1:8000';

  return {
    plugins: [react()],
    resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
    build: {
      // Keep the ~260 country flags (PhoneInput) as separate cached files instead of
      // inlining them as data URIs into the main bundle; only the visible ones load.
      assetsInlineLimit: (file: string) => (file.includes('country-flag-icons') ? false : undefined),
    },
    server: {
      port: 5173,
      // The FastAPI app has no CORS middleware, so the dev server proxies /api to it (same origin).
      proxy: {
        '/api': {
          target: backend,
          changeOrigin: true,
          rewrite: (p) => p.replace(/^\/api/, ''),
        },
      },
    },
    preview: {
      port: 4173,
      proxy: {
        '/api': { target: backend, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') },
      },
    },
  };
});
