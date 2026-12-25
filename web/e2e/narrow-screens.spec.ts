/** What a tablet and a phone do with the panes there is no room for. */
import { accessibilityProblems, closeDetail, expect, libraryRow, openItem, openTree, signIn, test } from './state'

const sideways = 'document.documentElement.scrollWidth - document.documentElement.clientWidth'

for (const [name, width, height] of [['phone', 390, 844], ['tablet', 820, 1180]] as const) {
  test.describe(`on a ${name}`, () => {
    test.beforeEach(({ page }) => page.setViewportSize({ width, height }))

    test('the tree is a drawer that keeps the focus and gives it back', async ({ page }) => {
      await signIn(page)
      await libraryRow(page, 'Notes on the Analytical Engine')
      const opener = page.locator('.library__header > .icon-button')
      const drawer = page.getByRole('dialog', { name: 'Libraries', exact: true })
      await opener.focus()
      await page.keyboard.press('Enter')
      await expect(drawer).toBeVisible()
      await expect(drawer.getByRole('button', { name: 'Close', exact: true })).toBeFocused()
      await expect(page.locator('.library__list')).toHaveAttribute('inert', '')
      expect(await accessibilityProblems(page)).toEqual([])
      // Round the end and back in, never out to the page behind.
      await page.keyboard.press('Shift+Tab')
      expect(await drawer.evaluate((element) => element.contains(document.activeElement))).toBe(true)
      await page.keyboard.press('Escape')
      await expect(drawer).toHaveCount(0)
      await expect(page.locator('.library__sidebar')).toBeHidden()
      await expect(opener).toBeFocused()
      await expect(page.locator('.library__list')).not.toHaveAttribute('inert')

      await openTree(page)
      await page.locator('.library__scrim').click({ position: { x: width - 32, y: height / 2 } })
      await expect(drawer).toHaveCount(0)
      await openTree(page)
      await page.goBack()
      await expect(drawer).toHaveCount(0)
      await expect(page).toHaveURL(/\/app\/library/)
      expect(await page.evaluate(sideways)).toBeLessThanOrEqual(0)
    })

    test('an open item can be left again with the browser’s Back', async ({ page }) => {
      await signIn(page)
      await openItem(page, 'Notes on the Analytical Engine')
      await expect(page.locator('.detail__title')).toBeVisible()
      await expect(page.locator('.library__list')).toBeVisible({ visible: name === 'tablet' })
      expect(await page.evaluate(sideways)).toBeLessThanOrEqual(0)
      expect(await accessibilityProblems(page)).toEqual([])
      if (name === 'phone') await page.goBack()
      else await closeDetail(page)
      await expect(page.locator('.library__detail')).toHaveCount(0)
      await expect(page.locator('.library__list')).toBeVisible()
      await expect(page).toHaveURL(/\/app\/library/)
    })
  })
}

test('on a phone the tools fold into a menu, and picking rows out keeps the list', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await signIn(page)
  const first = await libraryRow(page, 'Notes on the Analytical Engine')
  const second = await libraryRow(page, 'On the Economy of Machinery')
  await page.getByRole('button', { name: 'More', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Select', exact: true }).click()
  await first.click()
  await second.click()
  await expect(page.locator('.library__row--selected')).toHaveCount(2)
  await expect(first).toBeVisible()
  const bar = page.locator('.selection')
  await expect(bar).toBeInViewport({ ratio: 1 })
  expect(await accessibilityProblems(page)).toEqual([])
  // Leaving the mode is not an undo: what was picked out stays picked out.
  await page.getByRole('button', { name: 'Done selecting', exact: true }).click()
  await expect(page.locator('.library__row--selected')).toHaveCount(2)
  await bar.getByRole('button', { name: 'Clear the selection', exact: true }).click()
  await expect(bar).toHaveCount(0)
  expect(await page.evaluate(sideways)).toBeLessThanOrEqual(0)
})
