import { defineConfig, devices } from '@playwright/test'

// A ceiling, not an estimate. Cutouts dominate every spec's runtime and their
// cost depends on which background-removal model the server was started with
// (~0.2s under u2net, ~10s under bria), so the budget is set per run by
// `make e2e` rather than baked in here.
export const TIMEOUT_MS = Number(process.env.E2E_TIMEOUT_MS ?? 300_000)

export default defineConfig({
  testDir: './tests',
  timeout: TIMEOUT_MS,
  // One at a time, deliberately.
  //
  // The server runs exactly ONE background image worker (WORKER_THREADS=1,
  // because bria needs ~9GB per concurrent job), so every spec's cutouts go
  // through the same queue. Parallel browser workers therefore buy no speed --
  // the bottleneck is server-side and shared -- while multiplying the load on
  // it enough to make interactions flaky. Serialised, the whole suite runs in
  // about a minute; at two workers it fails.
  workers: 1,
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
