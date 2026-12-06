import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: { proxy: Object.fromEntries(['/auth', '/organizations', '/projects', '/documents', '/document-versions', '/ingestion-jobs', '/conversations', '/answers', '/citations', '/requirements'].map(path => [path, process.env.EVIDENCEOS_FRONTEND_API_TARGET ?? 'http://127.0.0.1:8000'])) },
  test: { environment: 'jsdom', setupFiles: ['./tests/setup.ts'], exclude: ['tests/e2e/**', 'node_modules/**'] },
});
