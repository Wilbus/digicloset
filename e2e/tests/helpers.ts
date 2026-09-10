import { expect, type Page } from '@playwright/test'

/** Ceiling for any wait that depends on a cutout finishing. See the note in seedCloset. */
export const CUTOUT_TIMEOUT_MS = Number(
  process.env.E2E_CUTOUT_TIMEOUT_MS ?? process.env.E2E_TIMEOUT_MS ?? 300_000,
)

/**
 * Reproduce the deployed context before anything loads.
 *
 * The app is served over plain HTTP on a LAN address, where a handful of web
 * APIs are silently absent while being perfectly present on localhost. Every
 * spec runs under this, not just the one that caught the original bug.
 */
export async function useNonSecureContext(page: Page) {
  await page.addInitScript(() => {
    // It lives on Crypto.prototype, not as an own property of `crypto`:
    // deleting it off `window.crypto` would quietly do nothing.
    delete (window.Crypto as unknown as { prototype: Record<string, unknown> }).prototype
      .randomUUID
  })
}

export async function register(page: Page) {
  await page.goto('/')
  await page.getByRole('button', { name: 'Register' }).click()
  await page.getByPlaceholder('Email').fill(`e2e-${Date.now()}-${Math.random()}@example.com`)
  await page.getByPlaceholder('Password').fill('correct-horse-battery')
  await page.getByRole('button', { name: 'Create account' }).click()
  // exact: the default is a substring match, and 'Closet' is contained in the
  // login page's own 'DigiCloset' heading -- so without this the helper returns
  // while registration is still in flight.
  await expect(page.getByRole('heading', { name: 'Closet', exact: true })).toBeVisible()
}

/** Upload both fixtures and file them into their slots, ready to wear. */
export async function seedCloset(page: Page) {
  await page.setInputFiles('input[type=file][multiple]', [
    'fixtures/shirt.jpg',
    'fixtures/trousers.jpg',
  ])
  await expect(page).toHaveURL(/\/triage$/)
  await page.getByRole('button', { name: 'Top', exact: true }).click()
  await page.getByRole('button', { name: 'Bottom', exact: true }).click()
  await expect(page.getByText('All sorted')).toBeVisible()
  await page.getByRole('button', { name: 'Go to closet' }).click()
  // Background removal has to finish before a garment can be put on, and the
  // wait has to cover the whole suite's queue, not just this seed: every spec's
  // uploads share one server worker (WORKER_THREADS=1, because bria needs ~9GB
  // per concurrent job), plus a one-off ONNX session load on the first cutout
  // after a container restart.
  //
  // Deliberately a generous ceiling read from the environment rather than a
  // total computed from the current number of specs -- that arithmetic goes
  // stale the moment a spec is added, and it is what made 60s flake here.
  const CUTOUT_TIMEOUT = CUTOUT_TIMEOUT_MS
  await expect(page.getByText('Navy Top')).toBeVisible({ timeout: CUTOUT_TIMEOUT })
  await expect(page.getByText('Navy Bottom')).toBeVisible({ timeout: CUTOUT_TIMEOUT })

  // A name appears as soon as the item is FILED -- the closet deliberately
  // shows it straight away with a "Cutting out..." badge. The builder only
  // offers items whose cutout has finished, so waiting on the name alone hands
  // back a closet you cannot yet build with. That was only ever accidentally
  // true: u2net finished in 0.2s, so the race was never lost until bria (~10s)
  // made it reliable.
  await expect(page.getByText('Cutting out')).toHaveCount(0, { timeout: CUTOUT_TIMEOUT })
}
