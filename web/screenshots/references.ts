/**
 * Keep the pages that show the screenshots in step with the images.
 *
 * Every image is taken at twice its CSS size, so a page shows it at half its
 * pixel width; that width is written into each `<img>` here, since a crop
 * grows and shrinks with the interface. A page naming an image that was never
 * captured, or an image no page names, fails the run: the first is a broken
 * picture on the site, the second dead weight in the repository.
 */
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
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

/**
 * Everything whose change can change a picture: the interface, the server
 * behind it, and this capture itself. `tools/release.py --tag` recomputes the
 * digest from the same list, read back from `DIGEST_FILE`, and refuses a
 * release the images are older than.
 */
const INPUTS = [
  'src/altero',
  'web/index.html',
  'web/package-lock.json',
  'web/playwright.screenshots.config.ts',
  'web/public',
  'web/screenshots',
  'web/src',
  'web/vite.config.ts',
]
export const DIGEST_FILE = 'web/screenshots/digest.json'

/**
 * The inputs' digest: each file's path and SHA-256, sorted by path. Files
 * are those git tracks or would track, so ignored build output never counts.
 */
function digest(): string {
  const listed = execFileSync('git', ['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', ...INPUTS], {
    cwd: ROOT,
    encoding: 'utf8',
  })
  const files = [...new Set(listed.split('\0'))]
    .filter((path) => path && path !== DIGEST_FILE && existsSync(join(ROOT, path)))
    .sort()
  const whole = createHash('sha256')
  for (const path of files) {
    whole.update(`${path}\0${createHash('sha256').update(readFileSync(join(ROOT, path))).digest('hex')}\n`)
  }
  return whole.digest('hex')
}

/**
 * Record what a complete run captured, and only a complete one: every image
 * must have been written since `started`, so a filtered run or a failed scene
 * leaves the previous record, and with it the release check, as it was.
 */
export function recordDigest(started: number): void {
  const stale = readdirSync(OUTPUT).filter((name) => statSync(join(OUTPUT, name)).mtimeMs < started)
  if (stale.length) {
    console.log(`Not every screenshot was taken in this run; ${DIGEST_FILE} is unchanged.`)
    return
  }
  writeFileSync(join(ROOT, DIGEST_FILE), `${JSON.stringify({ inputs: INPUTS, digest: digest() }, null, 2)}\n`)
}
