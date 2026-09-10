import { expect, test } from '@playwright/test'
import { CUTOUT_TIMEOUT_MS, register, useNonSecureContext } from './helpers'

/**
 * Browser tests for the phone upload path.
 *
 * These run against a NON-SECURE context on purpose: `crypto.randomUUID` is
 * absent there, and that absence once made "choose photos" do nothing at all,
 * with no error anywhere. See helpers.useNonSecureContext.
 */
test.beforeEach(async ({ page }) => {
  await useNonSecureContext(page)
})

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

  // Both land in the closet, named from their own colour once cut out. Same
  // budget as seedCloset: this waits on the same shared cutout queue, and 60s
  // was low enough to flake.
  await expect(page.getByText('Navy Top')).toBeVisible({ timeout: CUTOUT_TIMEOUT_MS })
  await expect(page.getByText('Navy Bottom')).toBeVisible({ timeout: CUTOUT_TIMEOUT_MS })

  // And they are filed in the right slots.
  await page.getByRole('button', { name: 'Bottom', exact: true }).click()
  await expect(page.getByText('Navy Bottom')).toBeVisible()
  await expect(page.getByText('Navy Top')).toHaveCount(0)
})
