import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e/lifecycle',
  testMatch: ['local-wizard-portal.spec.ts', 'local-wizard-portal-ui.spec.ts'],
  workers: 1,
  timeout: 15000,
  retries: 0,
  use: {
    browserName: 'chromium',
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
});
