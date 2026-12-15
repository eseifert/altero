/**
 * An attachment is somebody else's file, and opening one must not let it act
 * as whoever opened it.
 */
import { expect, signIn, state, test } from './state'

test('an HTML attachment opened from the library runs nothing', async ({ page, context }) => {
  const { page: key } = state()
  await signIn(page)

  const tab = await context.newPage()
  await tab.goto(`/web/libraries/1/items/${key}/file`)

  await expect(tab).not.toHaveTitle('ran')
})

test('an attachment link with a key in the query is refused and runs nothing', async ({ page }) => {
  /* A link anybody holding a key can send to somebody signed in here. A file
     URL may not carry a key at all, as on zotero.org, since such links get
     published and hand out the key with the file. */
  const { page: key, key: apiKey } = state()
  await signIn(page)

  const response = await page.goto(`/users/1/items/${key}/file/view?key=${apiKey}`)

  expect(response?.status()).toBe(400)
  await expect(page).not.toHaveTitle('ran')
})

test('a note on a public profile is shown without its script', async ({ page }) => {
  await page.goto('/app/u/ada')
  await page.locator('.publication__summary').first().click()

  const note = page.locator('.publication__note').first()
  await expect(note).toContainText('algebraic patterns')
  expect(await note.innerHTML()).not.toMatch(/onerror/i)
})

test('a note on a public profile has the browser fetch nothing it names', async ({ page }) => {
  /* Fetched from here, it would be asked with the reader's session. */
  const fetched: string[] = []
  page.on('request', (request) => {
    if (['image', 'media'].includes(request.resourceType())) fetched.push(new URL(request.url()).pathname)
  })
  await page.goto('/app/u/ada')
  await page.locator('.publication__summary').first().click()

  await expect(page.locator('.publication__note').first()).toContainText('algebraic patterns')
  expect(fetched.filter((path) => path.startsWith('/web/'))).toEqual([])
})
