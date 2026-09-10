import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  timeout: 90_000,
  // Phone-shaped by default: that is the primary client, and several of the
  // things that break (viewport units, safe areas, file pickers) only break
  // there.
  use: {
    baseURL: process.env.DIGICLOSET_URL ?? 'http://127.0.0.1:8000',
    ...devices['iPhone 13'],
    trace: 'retain-on-failure',
  },
  reporter: 'line',
})
