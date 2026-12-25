import { ref } from 'vue'

/**
 * Whether an item's empty fields are listed with the ones that say something.
 *
 * A type has twenty fields and an item fills in eight of them. Zotero lists
 * them all, and a pane this narrow is then mostly labels, so here the rest wait
 * behind a button. Which way it stands is remembered on this device, as the
 * theme and the pane widths are, and shared by every item opened.
 */
export const EMPTY_FIELDS_STORAGE_KEY = 'altero.empty-fields'

function read(): boolean {
  try {
    return localStorage.getItem(EMPTY_FIELDS_STORAGE_KEY) === 'shown'
  } catch {
    // Storage can be refused outright, which leaves the default.
    return false
  }
}

export const showEmptyFields = ref(read())

export function toggleEmptyFields(): void {
  showEmptyFields.value = !showEmptyFields.value
  try {
    if (showEmptyFields.value) localStorage.setItem(EMPTY_FIELDS_STORAGE_KEY, 'shown')
    else localStorage.removeItem(EMPTY_FIELDS_STORAGE_KEY)
  } catch {
    // It still holds for as long as the page is open.
  }
}
