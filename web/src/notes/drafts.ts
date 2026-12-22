import type { ItemEnvelope } from '@/stores/library'

/**
 * Note text the server would not take, kept until it does.
 *
 * A note closed while its save fails -- the connection gone, the session over
 * -- has no pane left to hold what was typed. It waits in this tab instead,
 * through a reload and signing in again, and the note takes it up when it is
 * next opened. Under the account that typed it, and gone when that signs out.
 */
const PREFIX = 'altero.note-draft.'

export interface Draft {
  html: string
  /** The item the draft began from, whose version saving it replaces. */
  item: ItemEnvelope
}

function name(account: number, library: number, key: string): string {
  return `${PREFIX}${account}.${library}.${key}`
}

export function keepDraft(account: number, library: number, draft: Draft): void {
  try {
    sessionStorage.setItem(name(account, library, draft.item.key), JSON.stringify(draft))
  } catch {
    // No room, or no storage in this browser: the notice that it was not saved
    // is then all there is.
  }
}

export function keptDraft(account: number, library: number, key: string): Draft | null {
  try {
    return JSON.parse(sessionStorage.getItem(name(account, library, key)) ?? 'null') as Draft | null
  } catch {
    return null
  }
}

export function dropDraft(account: number, library: number, key: string): void {
  try {
    sessionStorage.removeItem(name(account, library, key))
  } catch {
    // As above.
  }
}

/** Drops every draft in this tab, as its account signs out. */
export function dropDrafts(): void {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(PREFIX)) sessionStorage.removeItem(key)
    }
  } catch {
    // As above.
  }
}
