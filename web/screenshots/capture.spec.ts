/**
 * One test per documentation image. Each leaves the demo library as it found
 * it, since the light and dark projects run against the same server.
 */
import { devices, expect, type Page, test as base } from '@playwright/test'

import { capture, PASSWORD, settle, signIn, state } from './state'

const SHANNON = 'A Mathematical Theory of Communication'

/** Every capture starts signed in, with a sidebar wide enough for the demo's collection names. */
const test = base.extend<{ scheme: string }>({
  scheme: async ({}, use, info) => use(info.project.name),
  page: async ({ page }, use) => {
    await page.addInitScript(() => localStorage.setItem('altero.sidebar-width', '320'))
    await use(page)
  },
})

async function openCollection(page: Page, name: string): Promise<void> {
  await page.locator('.tree__name', { hasText: name }).click()
  await expect(page.locator('.library__heading, h1').filter({ hasText: name }).first()).toBeVisible()
}

async function openItem(page: Page, title: string): Promise<void> {
  await page.locator('.library__items [data-row]', { hasText: title }).first().click()
  await expect(page.locator('.detail__title')).toHaveText(title)
  // Off the row, which would otherwise show as hovered rather than selected.
  await page.mouse.move(0, 0)
}

test('library', async ({ page, scheme }) => {
  await signIn(page)
  await openCollection(page, 'Information Theory')
  await openItem(page, SHANNON)
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
  await capture(page, 'library', scheme)
})

test('item detail', async ({ page, scheme }) => {
  await signIn(page)
  await openCollection(page, 'Information Theory')
  await openItem(page, SHANNON)
  await capture(page, 'item-detail', scheme, page.locator('aside.library__detail'))
})

test('note editor', async ({ page, scheme }) => {
  // The formatting toolbar is wider than the default pane; readers drag it wider too.
  await page.addInitScript(() => localStorage.setItem('altero.detail-width', '560'))
  await signIn(page)
  await openCollection(page, 'Information Theory')
  await openItem(page, SHANNON)
  await page.locator('.detail__child', { hasText: 'Reading notes' }).click()
  // A word in the middle of a line, so the toolbar above it stays inside the pane.
  const word = page.locator('.note-editor .ProseMirror li').nth(1)
  await expect(word).toBeVisible()
  await word.dblclick({ position: { x: 300, y: 10 } })
  const toolbar = page.getByRole('toolbar', { name: 'Formatting' })
  await expect(toolbar).toBeVisible()
  await capture(page, 'note-editor', scheme, [page.locator('aside.library__detail'), toolbar])
})

test('collection tree', async ({ page, scheme }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'Expand' }).first().click()
  // A raw pointer move once the tree has stopped growing: `hover()` on a row
  // still moving would scroll the page and put the sticky header in the crop.
  await settle(page)
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
  const row = (await page.locator('.tree__row', { hasText: 'Information Theory' }).boundingBox())!
  await page.mouse.move(row.x + row.width / 2, row.y + row.height / 2)
  await expect(page.getByRole('button', { name: 'Settings for “Information Theory”' })).toBeVisible()
  await capture(page, 'collection-tree', scheme, page.locator('nav[aria-label="Libraries"]'), 8)
})

test('export dialog', async ({ page, scheme }) => {
  await signIn(page)
  await openCollection(page, 'Information Theory')
  await openItem(page, SHANNON)
  await page.locator('.library__tools').getByRole('button', { name: 'Export…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Export…' })
  await expect(dialog).toBeVisible()
  await capture(page, 'export-dialog', scheme, dialog)
})

test('publications wizard', async ({ page, scheme }) => {
  await signIn(page)
  await openCollection(page, 'Information Theory')
  await openItem(page, SHANNON)
  await page.locator('.detail__tools').getByRole('button', { name: 'Add to My Publications…' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('checkbox', { name: 'Include files', exact: true }).check()
  await dialog
    .getByRole('checkbox', { name: 'I created this work and have the rights to distribute the files included.' })
    .check()
  await dialog.getByRole('button', { name: 'Next: Sharing', exact: true }).click()
  await dialog
    .getByRole('radio', { name: 'Yes, under a Creative Commons license', exact: true })
    .check()
  await capture(page, 'publications-wizard', scheme, dialog)
  // Closed without finishing: nothing is published.
})

test('share a collection', async ({ page, scheme }) => {
  await signIn(page)
  await page.locator('.tree__row', { hasText: 'Information Theory' }).hover()
  await page.getByRole('button', { name: 'Settings for “Information Theory”' }).click()
  await page.getByRole('button', { name: 'Share a link…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Share this collection' })
  await dialog.getByRole('checkbox', { name: 'Include the collections inside this one' }).check()
  await dialog.getByRole('checkbox', { name: 'Include attached files' }).check()
  await dialog.getByRole('button', { name: 'Create a link' }).click()
  const url = dialog.locator('#share-url')
  await expect(url).toBeVisible()
  // The address a real instance would print, rather than this throwaway one's.
  await url.evaluate((input: HTMLInputElement) => {
    input.value = input.value.replace(location.origin, 'https://altero.example.org')
  })
  try {
    await capture(page, 'share-collection', scheme, dialog)
  } finally {
    // The next project would otherwise find this project's link in the list.
    await dialog.getByRole('button', { name: 'Revoke' }).click()
    await expect(dialog.locator('.share__item')).toHaveCount(0)
  }
})

test('link the desktop', async ({ page, request, scheme }) => {
  await signIn(page)
  const started = await request.post(`${state().baseURL}/keys/sessions`)
  const { loginURL } = (await started.json()) as { loginURL: string }
  await page.goto(loginURL)
  await expect(page.getByRole('button', { name: 'Connect' })).toBeVisible()
  await capture(page, 'link-account', scheme, page.locator('section.auth-form'), 24)
})

test('header buttons', async ({ page, scheme }) => {
  await signIn(page)
  await capture(page, 'header-buttons', scheme, page.locator('.shell__actions'), 8)
})

test('api keys', async ({ page, scheme }) => {
  await signIn(page)
  await page.goto('/app/settings/keys')
  await page.getByRole('button', { name: 'Create a key', exact: true }).click()
  // A key is random; its last characters would change the image on every run.
  await page.locator('.settings__suffix').evaluate((suffix) => {
    suffix.textContent = '…k7Qe'
  })
  await capture(page, 'api-keys', scheme, page.locator('.section-panel'), 24)
})

test('import and export', async ({ page, scheme }) => {
  await page.setViewportSize({ width: 1440, height: 1240 })
  await signIn(page)
  await page.goto('/app/settings/import-export')
  await expect(page.getByText('Restore a library').first()).toBeVisible()
  await capture(page, 'import-export', scheme, page.locator('.section-panel'), 24)
})

test('group members', async ({ page, scheme }) => {
  await page.setViewportSize({ width: 1280, height: 1100 })
  await signIn(page)
  await page.goto('/app/groups')
  await page.locator('.groups__list button', { hasText: 'History of Science Reading Group' }).click()
  const heading = page.getByRole('heading', { name: 'Members', exact: true })
  await heading.scrollIntoViewIfNeeded()
  await capture(page, 'group-members', scheme, [heading, page.locator('ul.members')], 16)
})

test('administration accounts', async ({ page, scheme }) => {
  await page.setViewportSize({ width: 1440, height: 1100 })
  await signIn(page)
  await page.goto('/app/admin/accounts')
  await page.locator('.accounts__row', { hasText: 'Jonas Berg' }).click()
  const detail = page.locator('.accounts__detail')
  await expect(detail).toBeVisible()
  // The actions wait for the administrator's own password; with it, they read as available.
  await detail.getByLabel('Current password').fill(PASSWORD)
  await capture(page, 'admin-accounts', scheme, page.locator('.section-panel'), 24)
})

test('phone', async ({ browser, scheme }) => {
  const context = await browser.newContext({
    ...devices['Pixel 7'],
    // As every other image, so a page shows each at half its pixel width.
    deviceScaleFactor: 2,
    colorScheme: scheme as 'light' | 'dark',
    locale: 'en-US',
    timezoneId: 'UTC',
  })
  const page = await context.newPage()
  try {
    await signIn(page)
    // The whole library: a collection of four is too short to scroll its heading to the top.
    await page.locator('.library__tools').getByRole('button', { name: 'Select' }).click()
    await page.getByRole('checkbox', { name: /^Select “A Mathematical Theory of Communication/ }).check()
    await page.getByRole('checkbox', { name: /^Select “Error Detecting/ }).check()
    // The list's heading just under the sticky header, rather than the sidebar's tags.
    await page.getByRole('heading', { name: 'My Library', exact: true }).evaluate((heading) => {
      const header = document.querySelector('header')?.getBoundingClientRect().height ?? 0
      window.scrollTo({ top: heading.getBoundingClientRect().top + window.scrollY - header - 16, behavior: 'instant' })
    })
    await capture(page, 'phone-selection', scheme)
  } finally {
    await context.close()
  }
})
