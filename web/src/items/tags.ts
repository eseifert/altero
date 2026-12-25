import type { TagColor } from '@/stores/library'

/*
 * The order Zotero draws an item's tags in: coloured ones first, in the order
 * their colours were assigned; then any containing an emoji; then the rest
 * alphabetically (`Zotero.Tags.compareTagsOrder`).
 */

/**
 * `Zotero.Utilities.Internal.containsEmoji`, which needs the `v` flag. Built at
 * run time, because a browser older than Safari 17 cannot even parse that
 * literal; those fall back to the plainer pictographic class.
 */
const EMOJI: RegExp = (() => {
  try {
    return new RegExp(
      '\\p{RGI_Emoji}|[[\\p{Extended_Pictographic}[\\p{So}&&[☀-➿\\u{1F000}-\\u{1FAFF}]]]--[©®™\\u{1F1E6}-\\u{1F1FF}]]',
      'v',
    )
  } catch {
    return /\p{Extended_Pictographic}/u
  }
})()

export function containsEmoji(text: string): boolean {
  return EMOJI.test(text)
}

/** A colour as Zotero writes one. */
const COLOR = /^#[0-9a-f]{6}$/i

/**
 * Each coloured tag's colour and place, by name.
 *
 * The setting is synced as whoever wrote it left it, and any member of a group
 * can, so an entry that is no tag and colour is passed over. The colour goes
 * into a style, where a `url()` would have every reader's browser fetch it.
 */
export function colorIndex(
  colors: (Partial<TagColor> | null)[],
): Map<string, { color: string; position: number }> {
  const index = new Map<string, { color: string; position: number }>()
  colors.forEach((entry, position) => {
    if (
      typeof entry?.name === 'string' &&
      typeof entry.color === 'string' &&
      COLOR.test(entry.color)
    ) {
      index.set(entry.name, { color: entry.color, position })
    }
  })
  return index
}

export function compareTags(
  a: string,
  b: string,
  colors: Map<string, { position: number }>,
  locale: string,
): number {
  const first = colors.get(a)
  const second = colors.get(b)
  if (first && !second) return -1
  if (!first && second) return 1
  if (first && second) return first.position - second.position
  const emojiA = containsEmoji(a)
  const emojiB = containsEmoji(b)
  if (emojiA !== emojiB) return emojiA ? -1 : 1
  return a.localeCompare(b, locale, { sensitivity: 'base' })
}
