import { accessibilityProblems, choosePlace, expect, openTree, signIn, state, test } from './state'

for (const [locale, direction] of [['en-US', 'ltr'], ['ar-EG', 'rtl']] as const) {
  test.describe(`library navigation in ${direction}`, () => {
    test.use({ locale })

    test('aligns libraries and shares the group icon without a heading or vertical guide', async ({ page }, info) => {
      const name = `Sidebar group ${direction} ${info.project.name}`
      const { baseURL, key } = state()
      const created = await fetch(`${baseURL}/groups`, {
        method: 'POST', headers: { 'Zotero-API-Key': key, 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      })
      expect(created.status).toBe(201)
      await signIn(page)
      await page.locator('.account-menu > button').click()
      const groupsIcon = await page.locator('a[href="/app/groups"] svg g').innerHTML()
      await page.keyboard.press('Escape')
      await openTree(page)
      await expect(page.locator('html')).toHaveAttribute('dir', direction)
      const sidebar = page.locator('.library__sidebar')
      const libraries = sidebar.locator('.library__libraries')
      await expect(libraries.getByRole('heading')).toHaveCount(0)
      const personal = libraries.locator('.library__nav-row').first()
      const group = libraries.locator('.library__nav-row').filter({ hasText: name })
      const first = (await personal.boundingBox())!
      const second = (await group.boundingBox())!
      expect(Math.abs(first.x - second.x)).toBeLessThan(1)
      expect(Math.abs(first.width - second.width)).toBeLessThan(1)
      expect(await group.locator('.library__library svg g').innerHTML()).toBe(groupsIcon)
      await expect(libraries.locator('.library__scopes--nested')).toHaveCSS('border-inline-start-width', '0px')
      await personal.locator('.library__twisty-button').click()
      await expect(libraries.locator('[aria-expanded="true"]')).toHaveCount(0)
      await expect(libraries.locator('.library__scopes--nested')).toHaveCount(0)
      await expect(page.locator('.library__items [data-row]').first()).toBeVisible()
      await expect(personal.locator('.library__twisty-button')).toBeFocused()
      await choosePlace(page, group.locator('.library__library'))
      await openTree(page)
      await expect(libraries.locator('.library__scopes--nested')).toHaveAttribute('aria-label', name)
      await expect(libraries.locator('.library__twisty-button[aria-expanded="true"]')).toHaveCount(1)
      await group.locator('.library__twisty-button').click()
      await expect(libraries.locator('.library__scopes--nested')).toHaveCount(0)
      await expect(libraries.locator('.library__twisty-button[aria-expanded="true"]')).toHaveCount(0)
      await group.locator('.library__twisty-button').press('Enter')
      await expect(libraries.locator('.library__scopes--nested')).toHaveAttribute('aria-label', name)
      await choosePlace(page, personal.locator('.library__library'))
      await openTree(page)
      await expect(personal.locator('.library__twisty-button')).toHaveAttribute('aria-expanded', 'true')
      await expect(group.locator('.library__twisty-button')).toHaveAttribute('aria-expanded', 'false')
      await expect(libraries.locator('.library__scopes--nested')).toHaveCSS('border-inline-start-width', '0px')
      await sidebar.screenshot({ path: info.outputPath(`libraries-${direction}.png`) })
      expect(await accessibilityProblems(page)).toEqual([])
    })
  })
}

test('hands the widths of the panes to the grips, and to nothing in the panes', async ({ page }) => {
  /* A property that is inherited has the whole library -- every row, every tag
     -- styled again for each frame of a drag. */
  await page.setViewportSize({ width: 1280, height: 900 })
  await signIn(page)
  await page.locator('.library__items [data-row]').first().click()
  await expect(page.locator('.library__grip--detail')).toBeVisible()

  const widths = (selector: string) => page.locator(selector).first().evaluate((element) => {
    const style = getComputedStyle(element)
    return ['--sidebar-width', '--detail-width'].map((name) => style.getPropertyValue(name))
  })
  const panes = await widths('.library')
  for (const width of panes) expect(parseFloat(width)).toBeGreaterThan(100)
  expect(await widths('.library__grip--sidebar')).toEqual(panes)
  expect(await widths('.library__grip--detail')).toEqual(panes)
  for (const inside of ['.library__sidebar', '.library__items [data-row]', '.library__detail']) {
    expect(await widths(inside), inside).toEqual(['0px', '0px'])
  }

  // Each grip stands in the gap beside its pane.
  const pane = (await page.locator('.library__sidebar').boundingBox())!
  const grip = (await page.locator('.library__grip--sidebar').boundingBox())!
  expect(Math.abs(grip.x + grip.width / 2 - (pane.x + pane.width + 8))).toBeLessThan(6)
})
