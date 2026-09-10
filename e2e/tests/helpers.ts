import { expect, type Page } from '@playwright/test'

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
  // Background removal has to finish before a garment can be put on.
  await expect(page.getByText('Navy Top')).toBeVisible({ timeout: 60_000 })
  await expect(page.getByText('Navy Bottom')).toBeVisible({ timeout: 60_000 })
}
