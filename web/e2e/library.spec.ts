import { accessibilityProblems, expect, libraryRow, openItem, signIn, state, test } from './state'

test('an older fixture can be found beyond the first page', async ({ page, request }, info) => {
  const headers = { 'Zotero-API-Key': state().key }
  const made = await request.post('/users/1/items', {
    headers,
    data: Array.from({ length: 50 }, (_, index) => ({
      itemType: 'book', title: `Paging fixture ${info.project.name} ${index}`,
      dateModified: '2099-01-01T00:00:00Z',
    })),
  })
  expect(made.ok()).toBe(true)
  const body = await made.json()
  expect(body.failed).toEqual({})
  const keys = Object.values(body.successful).map((item) => (item as { key: string }).key)
  try {
    await signIn(page)
    await expect(page.locator('.library__items [data-row]')).toHaveCount(50)
    await expect(page.locator('.library__row').filter({ hasText: 'Sketch of the Analytical Engine' })).toHaveCount(0)
    const row = await libraryRow(page, 'Sketch of the Analytical Engine')
    await expect(row).toBeVisible()
    await row.click()
    await expect(page.locator('.detail__title')).toHaveText('Sketch of the Analytical Engine')
  } finally {
    const current = await request.get('/users/1/items?limit=1', { headers })
    const removed = await request.delete(`/users/1/items?itemKey=${keys.join(',')}`, {
      headers: { ...headers, 'If-Unmodified-Since-Version': current.headers()['last-modified-version']! },
    })
    expect(removed.ok()).toBe(true)
  }
})

test('a library shows what a client synced, and an item opens', async ({ page }) => {
  await signIn(page)

  await openItem(page, 'Notes on the Analytical Engine')

  const detail = page.locator('.detail')
  await expect(detail.locator('dd.creator input[aria-label="last"]').first()).toHaveValue('Lovelace')
  await expect(detail).toContainText('computing')
})

test('a citation is rendered by the server', async ({ page }) => {
  await signIn(page)
  await openItem(page, 'Notes on the Analytical Engine')

  await page.locator('.citation__render').first().click()

  await expect(page.locator('.citation__text')).toContainText('Lovelace')
})

test('a field edited in the pane is still there after a reload', async ({ page }, testInfo) => {
  /* Place, which no other test reads, set to something only this project
     writes: both projects run against the one seeded library. */
  const place = `London (${testInfo.project.name})`
  await signIn(page)
  await openItem(page, 'Notes on the Analytical Engine')

  // Left out of the pane while it is empty, and remembered once asked for.
  await page.getByRole('button', { name: 'Show empty fields', exact: true }).click()
  const row = page.locator('.detail dd').filter({ has: page.locator('[aria-labelledby$="-place"]') })
  await row.locator('.info__value').click()
  await row.locator('textarea').fill(place)
  await row.locator('textarea').press('Enter')
  await expect(row.getByRole('status')).toHaveText('Saved.')

  await page.reload()
  await openItem(page, 'Notes on the Analytical Engine')
  await expect(page.locator('.detail .info__value[aria-labelledby$="-place"]')).toHaveText(place)
})

test('a creator dragged by its grip moves, and stays moved', async ({ page }) => {
  /* Both projects drag the same item, so this checks that the two swap
     whichever order the other project left them in. */
  await signIn(page)
  await openItem(page, 'Sketch of the Analytical Engine')
  const lastNames = () =>
    page.locator('.detail dd.creator input[aria-label="last"]').evaluateAll((inputs) =>
      inputs.map((input) => (input as HTMLInputElement).value),
    )
  const before = await lastNames()
  expect(before).toHaveLength(2)

  // On a phone the panes are stacked, and the creators are below the fold.
  const grips = page.locator('.detail .creator__grip')
  await grips.nth(1).scrollIntoViewIfNeeded()
  const from = (await grips.nth(1).boundingBox())!
  const to = (await page.locator('.detail dd.creator').first().boundingBox())!
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(to.x + 20, to.y + to.height / 2, { steps: 8 })
  await page.mouse.up()

  await expect.poll(lastNames).toEqual([before[1], before[0]])
  await page.reload()
  await openItem(page, 'Sketch of the Analytical Engine')
  await expect.poll(lastNames).toEqual([before[1], before[0]])
})

test('a creator is renamed in place', async ({ page }, testInfo) => {
  const first = `Luigi (${testInfo.project.name})`
  await signIn(page)
  await openItem(page, 'Sketch of the Analytical Engine')

  const name = page.locator('.detail dd.creator input[aria-label="first"]').first()
  await name.scrollIntoViewIfNeeded()
  await name.fill(first)
  await name.press('Enter')

  // Whichever row it is in: the other project may have reordered them.
  await page.reload()
  await openItem(page, 'Sketch of the Analytical Engine')
  await expect
    .poll(() =>
      page
        .locator('.detail dd.creator input[aria-label="first"]')
        .evaluateAll((inputs) => inputs.map((input) => (input as HTMLInputElement).value)),
    )
    .toContain(first)
})

test('adds and removes a link while keeping both records', async ({ page, request }, info) => {
  const titles = ['Source', 'Target'].map(part => `Related ${part} ${info.project.name}`)
  const headers = { 'Zotero-API-Key': state().key }
  const made = await request.post('/users/1/items', {
    headers, data: titles.map(title => ({ itemType: 'book', title })),
  })
  expect(made.ok()).toBe(true)
  const body = await made.json()
  expect(body.failed).toEqual({})
  const keys = ['0', '1'].map(index => body.successful[index].key as string)
  const stored = async (key: string) => {
    const response = await request.get(`/users/1/items/${key}`, { headers })
    expect(response.ok()).toBe(true)
    return (await response.json()).data
  }
  const links = async (key: string) => {
    const relation = (await stored(key)).relations?.['dc:relation']
    return (Array.isArray(relation) ? relation : relation ? [relation] : []) as string[]
  }

  await signIn(page)
  await openItem(page, titles[0]!)
  const related = page.locator('.detail .related')
  await related.getByRole('button', { name: 'Add Related', exact: true }).click()
  await related.getByRole('searchbox').fill(titles[1]!)
  const added = page.waitForResponse(response => response.request().method() === 'POST'
    && new URL(response.url()).pathname.endsWith(`/items/${keys[0]}/related`))
  await related.locator('.related__search .related__item').filter({ hasText: titles[1]! }).click()
  expect((await added).status()).toBe(200)
  await expect(related.locator('.related__search')).toHaveCount(0)
  await expect(related.locator(':scope > .related__list .related__label')).toHaveText([titles[1]!])
  expect(await links(keys[0]!)).toEqual([expect.stringMatching(new RegExp(`/items/${keys[1]}$`))])
  expect(await links(keys[1]!)).toEqual([expect.stringMatching(new RegExp(`/items/${keys[0]}$`))])

  await page.reload()
  await openItem(page, titles[1]!)
  await expect(related.locator('.related__label')).toHaveText([titles[0]!])
  const remove = related.getByRole('button', { name: 'Remove Related', exact: true })
  await expect(remove).toBeVisible()
  await remove.scrollIntoViewIfNeeded()
  await page.screenshot({ path: info.outputPath('related-link.png'), fullPage: true })
  expect(await accessibilityProblems(page)).toEqual([])
  const removed = page.waitForResponse(response => response.request().method() === 'DELETE'
    && new URL(response.url()).pathname.endsWith(`/items/${keys[1]}/related/${keys[0]}`))
  await remove.click()
  expect((await removed).status()).toBe(200)
  await expect(related.locator('.related__label')).toHaveCount(0)
  for (const [index, key] of keys.entries()) {
    expect(await links(key)).toEqual([])
    const item = await stored(key)
    expect(item.title).toBe(titles[index])
    expect(item.deleted ?? 0).toBe(0)
  }
  await page.reload()
  await openItem(page, titles[0]!)
  await expect(related.locator('.related__label')).toHaveCount(0)
})

test('a tag added in the pane is still there after a reload, and goes when removed', async ({ page }, testInfo) => {
  const name = `machinery (${testInfo.project.name})`
  await signIn(page)
  await openItem(page, 'On the Economy of Machinery')

  const tags = page.locator('.detail .tags')
  await tags.getByRole('button', { name: 'Add Tag' }).click()
  await tags.getByRole('combobox').fill(name)
  await tags.getByRole('combobox').press('Enter')
  await expect(tags.locator('.tag-pill__name')).toHaveText([name])

  await page.reload()
  await openItem(page, 'On the Economy of Machinery')
  await expect(tags.locator('.tag-pill__name')).toHaveText([name])
  // The sidebar lists it too, being a tag of the library now.
  await expect(page.locator('.library__tag').filter({ hasText: name }).first()).toBeAttached()

  await tags.getByRole('button', { name: 'Remove Tag' }).click()
  await expect(tags.locator('.tag-pill__name')).toHaveCount(0)
  await page.reload()
  await openItem(page, 'On the Economy of Machinery')
  await expect(page.locator('.detail .tag-pill__name')).toHaveCount(0)
})

test('a tag the desktop coloured shows its colour', async ({ page }) => {
  await signIn(page)
  await openItem(page, 'Notes on the Analytical Engine')

  const tag = page.locator('.detail .tags__tag--colored')
  await expect(tag).toContainText('computing')
  await expect(tag.locator('.tag-pill__swatch')).toHaveCSS('background-color', 'rgb(95, 178, 54)')
})

test('a new item opens with its title ready to type, and is kept', async ({ page }, testInfo) => {
  const title = `A new book (${testInfo.project.name})`
  await signIn(page)

  await page.getByRole('button', { name: 'New Item' }).click()
  await page.getByRole('menu', { name: 'New Item' }).getByRole('menuitem', { name: 'Book', exact: true }).first().click()

  const box = page.locator('.detail textarea')
  await expect(box).toBeFocused()
  await box.fill(title)
  await box.press('Enter')
  await expect(page.locator('.detail__title')).toHaveText(title)

  await page.reload()
  await openItem(page, title)
  await expect(page.locator('.info__type')).toHaveValue('book')
})

/** Change an item through the v3 API, as a desktop syncing meanwhile would. */
async function changeElsewhere(title: string, fields: Record<string, string>): Promise<void> {
  const { baseURL, key } = state()
  const headers = { 'Zotero-API-Key': key, 'Content-Type': 'application/json' }
  const found = await fetch(`${baseURL}/users/1/items?q=${encodeURIComponent(title)}`, { headers })
  const [item] = (await found.json()) as [{ key: string; version: number }]
  const written = await fetch(`${baseURL}/users/1/items/${item.key}`, {
    method: 'PATCH',
    headers: { ...headers, 'If-Unmodified-Since-Version': String(item.version) },
    body: JSON.stringify(fields),
  })
  expect(written.status).toBe(204)
}

test('an edit over a change made elsewhere to another field is saved', async ({ page }, testInfo) => {
  const date = testInfo.project.name === 'phone' ? '1834' : '1833'
  await signIn(page)
  await openItem(page, 'Letter to Charles Babbage')
  await page.getByRole('button', { name: 'Show empty fields', exact: true }).click()
  await changeElsewhere('Letter to Charles Babbage', { extra: `synced (${testInfo.project.name})` })

  const row = page.locator('.detail dd').filter({ has: page.locator('[aria-labelledby$="-date"]') })
  await row.locator('.info__value').click()
  await row.locator('textarea').fill(date)
  await row.locator('textarea').press('Enter')
  await expect(row.getByRole('status')).toHaveText('Saved.')

  await page.reload()
  await openItem(page, 'Letter to Charles Babbage')
  await expect(page.locator('.detail .info__value[aria-labelledby$="-date"]')).toHaveText(date)
  await expect(page.locator('.detail .info__value[aria-labelledby$="-extra"]')).toHaveText(
    `synced (${testInfo.project.name})`,
  )
})

test('an edit over a change made elsewhere to the same field asks which to keep', async ({ page }, testInfo) => {
  const mine = `Mine (${testInfo.project.name})`
  const theirs = `Theirs (${testInfo.project.name})`
  await signIn(page)
  await openItem(page, 'Letter to Charles Babbage')
  await page.getByRole('button', { name: 'Show empty fields', exact: true }).click()
  await changeElsewhere('Letter to Charles Babbage', { letterType: theirs })

  const row = page.locator('.detail dd').filter({ has: page.locator('[aria-labelledby$="-letterType"]') })
  await row.locator('.info__value').click()
  await row.locator('textarea').fill(mine)
  await row.locator('textarea').press('Enter')

  const notice = row.locator('.conflict')
  await expect(notice).toContainText(`Local version: ${mine}`)
  await expect(notice).toContainText(`Remote version: ${theirs}`)
  await expect(row.locator('.info__value')).toHaveText(theirs)

  await notice.getByRole('button', { name: 'Choose this version' }).first().click()
  await expect(row.getByRole('status')).toHaveText('Saved.')
  await page.reload()
  await openItem(page, 'Letter to Charles Babbage')
  await expect(page.locator('.detail .info__value[aria-labelledby$="-letterType"]')).toHaveText(mine)
})

test('the item list is worked with the keyboard, and ? says how', async ({ page }) => {
  // A keyboard belongs to a window that holds the list and the item at once.
  await page.setViewportSize({ width: 1280, height: 900 })
  // Keep the loading placeholders on screen until the row locator has been
  // checked. A fast local response otherwise hides clicks on those spans.
  let releaseItems!: () => void
  const itemsReady = new Promise<void>((resolve) => { releaseItems = resolve })
  await page.route(/\/web\/libraries\/\d+\/items(?:\?|$)/, async (route) => {
    await itemsReady
    await route.continue()
  })

  await signIn(page)
  const rows = page.getByRole('list', { name: 'Items in My Library', exact: true }).getByRole('button')
  try {
    await expect(page.locator('.library__row--skeleton').first()).toBeVisible()
    await expect(rows).toHaveCount(0)
  } finally {
    releaseItems()
  }
  await rows.first().click()
  const first = await page.locator('.detail__title').textContent()

  await page.keyboard.press('ArrowDown')
  await expect(page.locator('.detail__title')).not.toHaveText(first!)
  await expect(rows.nth(1)).toBeFocused()
  await page.keyboard.press('Home')
  await expect(page.locator('.detail__title')).toHaveText(first!)

  await page.keyboard.press('Enter')
  await expect(page.locator('.detail__title')).toBeFocused()

  await page.keyboard.press('?')
  const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' })
  await expect(sheet).toBeVisible()
  expect(await accessibilityProblems(page)).toEqual([])
  await page.keyboard.press('Escape')
  await expect(sheet).toBeHidden()
})

test('a change made elsewhere reaches the open page without a reload', async ({ page }, testInfo) => {
  const extra = `pushed (${testInfo.project.name})`
  await signIn(page)
  await openItem(page, 'Sketch of the Analytical Engine')

  await changeElsewhere('Sketch of the Analytical Engine', { extra })

  await expect(page.locator('.detail .info__value[aria-labelledby$="-extra"]')).toHaveText(extra)
})

test('a selected row stays lit under the pointer', async ({ page, isMobile }) => {
  test.skip(isMobile, 'A finger does not hover.')
  await signIn(page)
  await openItem(page, 'Letter to Charles Babbage')
  const row = page.locator('.library__row--selected')
  await page.mouse.move(0, 0)
  const resting = await row.evaluate((element) => getComputedStyle(element).backgroundColor)
  await row.hover()
  await expect(row).toHaveCSS('background-color', resting)
  // Still a row that answers the pointer, where it is not the selected one.
  const other = page.locator('.library__row:not(.library__row--selected)[data-row]').first()
  const plain = await other.evaluate((element) => getComputedStyle(element).backgroundColor)
  await other.hover()
  await expect(other).not.toHaveCSS('background-color', plain)
})
