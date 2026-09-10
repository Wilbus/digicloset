import { expect, test } from '@playwright/test'

/**
 * Browser tests for the phone upload path.
 *
 * These run against a NON-SECURE context on purpose. The app is served over
 * plain HTTP on a LAN address -- that is the documented deployment -- and a
 * handful of web APIs are silently absent there while being perfectly present
 * on localhost. `crypto.randomUUID` is one, and its absence once made "choose
 * photos" do nothing at all, with no error anywhere.
 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    // It lives on Crypto.prototype, not as an own property of `crypto`:
    // deleting it off `window.crypto` would quietly do nothing.
    delete (window.Crypto as unknown as { prototype: Record<string, unknown> }).prototype
      .randomUUID
  })
})

async function register(page: import('@playwright/test').Page) {
  await page.goto('/')
  await page.getByRole('button', { name: 'Register' }).click()
  await page.getByPlaceholder('Email').fill(`e2e-${Date.now()}-${Math.random()}@example.com`)
  await page.getByPlaceholder('Password').fill('correct-horse-battery')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: 'Closet' })).toBeVisible()
}

test('choosing photos from the album opens triage', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))

  await register(page)
  expect(
    await page.evaluate(
      () => typeof (window.crypto as unknown as Record<string, unknown>).randomUUID,
    ),
  ).toBe('undefined')

  await page.setInputFiles('input[type=file][multiple]', [
    'fixtures/shirt.jpg',
    'fixtures/trousers.jpg',
  ])

  // The regression: nothing happened at all -- no navigation, no error.
  await expect(page).toHaveURL(/\/triage$/)
  await expect(page.getByText('2 to sort')).toBeVisible()
  expect(errors).toEqual([])
})

test('one tap per photo files the whole batch into the closet', async ({ page }) => {
  await register(page)
  await page.setInputFiles('input[type=file][multiple]', [
    'fixtures/shirt.jpg',
    'fixtures/trousers.jpg',
  ])
  await expect(page).toHaveURL(/\/triage$/)

  // One tap each, which is the whole interaction the design is built around.
  await page.getByRole('button', { name: 'Top', exact: true }).click()
  await page.getByRole('button', { name: 'Bottom', exact: true }).click()

  await expect(page.getByText('All sorted')).toBeVisible()
  await page.getByRole('button', { name: 'Go to closet' }).click()

  // Both land in the closet, named from their own colour once cut out.
  await expect(page.getByText('Navy Top')).toBeVisible({ timeout: 60_000 })
  await expect(page.getByText('Navy Bottom')).toBeVisible({ timeout: 60_000 })

  // And they are filed in the right slots.
  await page.getByRole('button', { name: 'Bottom', exact: true }).click()
  await expect(page.getByText('Navy Bottom')).toBeVisible()
  await expect(page.getByText('Navy Top')).toHaveCount(0)
})
