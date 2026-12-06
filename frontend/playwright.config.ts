import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 180_000,
  expect: { timeout: 90_000 },
  use: { browserName: 'chromium', channel: process.env.CI ? undefined : 'chrome', headless: true, baseURL: 'http://127.0.0.1:5173' },
});
