import { expect, test } from '@playwright/test'
import { register, seedCloset, useNonSecureContext } from './helpers'

test.beforeEach(async ({ page }) => {
  await useNonSecureContext(page)
})

/**
 * Taller than the iPhone 13 descriptor's 390x664.
 *
 * Not a layout requirement -- a harness one. Under WebKit mobile emulation the
 * scroll extent is computed against a layout viewport ~245px taller than the
 * visual one, so the last 245px of any page is unreachable at every scroll
 * offset (the shortfall stays exactly 245 whatever the content height). This
 * page's save button lands in that band. Real iOS Safari scrolls to the bottom.
 */
test.use({ viewport: { width: 390, height: 900 } })

/**
 * The grid's picture is loaded by the browser as a subresource, so it is the one
 * part of this feature that neither pytest (which calls the route directly) nor
 * tsc (which cannot check a URL string) can prove. Hence: did it actually decode.
 */
test('a saved outfit shows up with its picture', async ({ page }) => {
  // Most of the budget goes on background removal in seedCloset, before this
  // test's own subject matter even starts.
  test.slow()

  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))

  await register(page)
  await seedCloset(page)

  await page.getByRole('link', { name: 'Build' }).click()
  // The whole card is the tap target, not just its caption -- and the caption
  // alone sits low enough that the fixed tab bar covers it once scrolled to.
  await page.getByRole('button', { name: 'Add top' }).click()
  await page.getByRole('button', { name: 'Navy Top' }).click()
  await page.getByRole('button', { name: 'Add bottom' }).click()
  await page.getByRole('button', { name: 'Navy Bottom' }).click()

  // Saving is meant to follow the preview, and waiting for it also lets the
  // layout stop shifting as the rendered image lands.
  await expect(page.getByRole('img', { name: 'Outfit preview' })).toBeVisible()

  await page.getByLabel('Outfit name').fill('Friday')
  await page.getByRole('button', { name: 'Save outfit' }).click()

  // Saving lands on the list rather than an alert that leaves you where you were.
  await expect(page).toHaveURL(/\/outfits$/)
  await expect(page.getByText('Friday')).toBeVisible()

  const thumb = page.getByRole('img', { name: 'Friday' })
  await expect
    .poll(() => thumb.evaluate((el) => (el as HTMLImageElement).naturalWidth), {
      timeout: 30_000,
    })
    .toBeGreaterThan(0)

  expect(errors).toEqual([])
})
