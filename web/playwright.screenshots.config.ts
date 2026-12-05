/**
 * The documentation's screenshots: `npm run screenshots` after `npm run build`.
 *
 * `screenshots/setup.ts` seeds a demo library on a throwaway server, and each
 * capture in `screenshots/capture.spec.ts` writes into `docs/assets/screenshots/`
 * in a light and a dark variant. The pages pick the variant matching the
 * reader's color scheme. Run it again after an interface change and review
 * the image diff before committing.
 */
import { defineConfig, devices } from '@playwright/test'

import { PORT } from './screenshots/state'

/** A documentation-sized window: wide enough for three panes, small enough to read. */
const desktop = { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 }

export default defineConfig({
  testDir: 'screenshots',
  outputDir: 'screenshot-results',
  globalSetup: './screenshots/setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    locale: 'en-US',
    timezoneId: 'UTC',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'light', use: { ...desktop, colorScheme: 'light' } },
    { name: 'dark', use: { ...desktop, colorScheme: 'dark' } },
  ],
})
