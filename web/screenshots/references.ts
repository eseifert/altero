/**
 * Keep the pages that show the screenshots in step with the images.
 *
 * Every image is taken at twice its CSS size, so a page shows it at half its
 * pixel width; that width is written into each `<img>` here, since a crop
 * grows and shrinks with the interface. A page naming an image that was never
 * captured, or an image no page names, fails the run: the first is a broken
 * picture on the site, the second dead weight in the repository.
 */
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { OUTPUT } from './state'

const ROOT = resolve(import.meta.dirname, '..', '..')
const SCALE = 2

/** A PNG's width, from its header. */
function pngWidth(path: string): number {
  return readFileSync(path).readUInt32BE(16)
}

function pages(directory: string): string[] {
  return readdirSync(directory).flatMap((name) => {
    const path = join(directory, name)
    if (statSync(path).isDirectory()) return pages(path)
    return name.endsWith('.md') ? [path] : []
  })
}

export function syncReferences(): void {
  const images = new Set(readdirSync(OUTPUT).filter((name) => name.endsWith('.png')))
  const used = new Set<string>()
  const missing: string[] = []

  for (const page of [join(ROOT, 'README.md'), ...pages(join(ROOT, 'docs'))]) {
    const text = readFileSync(page, 'utf8')
    for (const [, name] of text.matchAll(/assets\/screenshots\/([\w-]+\.png)/g)) {
      used.add(name!)
      if (!images.has(name!)) missing.push(`${page}: ${name}`)
    }
    const updated = text.replace(
      /(<img src="[^"]*assets\/screenshots\/([\w-]+\.png)[^"]*" width=")\d+(")/g,
      (whole, before: string, name: string, after: string) =>
        images.has(name) ? `${before}${pngWidth(join(OUTPUT, name)) / SCALE}${after}` : whole,
    )
    if (updated !== text) writeFileSync(page, updated)
  }

  const unused = [...images].filter((name) => !used.has(name))
  const problems = [
    ...missing.map((reference) => `Referenced but not captured: ${reference}`),
    ...unused.map((name) => `Captured but referenced nowhere: ${name}`),
  ]
  if (problems.length) throw new Error(problems.join('\n'))
}
