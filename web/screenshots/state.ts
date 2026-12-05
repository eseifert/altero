/** What `setup.ts` made, and the helpers every capture shares. */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { expect, type Locator, type Page } from '@playwright/test'

export const PORT = process.env.ALTERO_SCREENSHOTS_PORT ?? '8768'
export const STATE_FILE = resolve(import.meta.dirname, '.state.json')
/** Where the documentation, and the README through it, find the images. */
export const OUTPUT = resolve(import.meta.dirname, '..', '..', 'docs', 'assets', 'screenshots')

/** Fictional demo accounts: username, display name. The first signs in. */
export const DEMO: [string, string][] = [
  ['mira', 'Mira Okafor'],
  ['jonas', 'Jonas Berg'],
  ['lena', 'Lena Fischer'],
  ['sam', 'Samuel Ortiz'],
]
export const USERNAME = DEMO[0]![0]
export const PASSWORD = 'correct horse battery staple'

export interface State {
  baseURL: string
  group: number
  /** "Information Theory". */
  collection: string
  /** Shannon (1948), with a note and a PDF. */
  item: string
}

export function state(): State {
  return JSON.parse(readFileSync(STATE_FILE, 'utf8')) as State
}

export async function signIn(page: Page): Promise<void> {
  await page.goto('/app/sign-in')
  await page.locator('input[autocomplete=username]').fill(USERNAME)
  await page.locator('input[autocomplete=current-password]').fill(PASSWORD)
  await page.locator('button[type=submit]').click()
  await page.waitForURL(/\/app\/library/)
  await expect(page.locator('.library__items [data-row]').first()).toBeVisible()
}

/** Wait for fonts, images and transitions, so a capture is never mid-animation. */
export async function settle(page: Page): Promise<void> {
  await page.evaluate(() => document.fonts.ready)
  await page.waitForLoadState('networkidle')
  await page.evaluate(
    () => Promise.all(document.getAnimations().map((animation) => animation.finished.catch(() => undefined))),
  )
}

/**
 * Save `target` as `<name>-<scheme>.png`, where scheme is the project's.
 *
 * Locators are cropped to the box around all of them plus `margin` pixels of
 * the page, so a dialog keeps a little of its context rather than ending at
 * its border. Without a target the whole window is saved.
 *
 * The image is taken again until two in a row are identical, as Playwright's
 * own `toHaveScreenshot` does: a frame caught mid-transition would otherwise
 * change the file on a run where nothing in the interface did.
 */
export async function capture(
  page: Page,
  name: string,
  scheme: string,
  target?: Locator | Locator[],
  margin = 0,
): Promise<void> {
  await settle(page)
  let previous: Buffer | undefined
  for (let attempt = 0; attempt < 20; attempt += 1) {
    const shot = await page.screenshot({ animations: 'disabled', caret: 'hide', clip: await clip(page, target, margin) })
    if (previous?.equals(shot)) {
      mkdirSync(OUTPUT, { recursive: true })
      writeFileSync(resolve(OUTPUT, `${name}-${scheme}.png`), shot)
      return
    }
    previous = shot
    await page.waitForTimeout(150)
  }
  throw new Error(`${name}: the page never held still long enough to capture`)
}

async function clip(page: Page, target: Locator | Locator[] | undefined, margin: number) {
  const viewport = page.viewportSize()!
  if (!target) return { x: 0, y: 0, ...viewport }
  const boxes = await Promise.all([target].flat().map((locator) => locator.boundingBox()))
  if (boxes.some((box) => !box)) throw new Error('Nothing to crop to')
  const left = Math.max(0, Math.floor(Math.min(...boxes.map((box) => box!.x)) - margin))
  const top = Math.max(0, Math.floor(Math.min(...boxes.map((box) => box!.y)) - margin))
  const right = Math.min(viewport.width, Math.ceil(Math.max(...boxes.map((box) => box!.x + box!.width)) + margin))
  const bottom = Math.min(viewport.height, Math.ceil(Math.max(...boxes.map((box) => box!.y + box!.height)) + margin))
  return { x: left, y: top, width: right - left, height: bottom - top }
}
