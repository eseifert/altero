import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { setLocale } from '@/i18n'
import { resetLabels } from '@/items/labels'
import {
  DETAIL_DEFAULT,
  DETAIL_MAX,
  DETAIL_MIN,
  DETAIL_STORAGE_KEY,
  SIDEBAR_DEFAULT,
  SIDEBAR_MAX,
  SIDEBAR_MIN,
  SIDEBAR_STORAGE_KEY,
} from '@/panewidths'
import { useLibraryStore } from '@/stores/library'
import { useLocaleStore } from '@/stores/locale'
import MergePane from '@/components/MergePane.vue'

import LibraryView from './LibraryView.vue'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

const PERSONAL = {
  id: 1,
  type: 'user',
  ownerId: 1,
  name: 'Ada',
  version: 4,
  prefix: '/users/1',
  writable: true,
}
const GROUP = {
  id: 7,
  type: 'group',
  ownerId: 7,
  name: 'Whale Watchers',
  version: 2,
  prefix: '/groups/7',
  // A group that reserves editing for its administrators, which is what makes
  // it the interesting one: the controls must not be offered here.
  writable: false,
}

/** What `/web/libraries` answers. A test that needs a group to switch to widens it. */
let libraries: unknown[] = [PERSONAL]

const ITEM = {
  key: 'AAAA2345',
  version: 1,
  data: { itemType: 'book', title: 'Structure and Interpretation' },
  meta: {},
}

/** What the item request answers. A test about the empty list empties it. */
let contents: unknown[] = [ITEM]

const COLLECTION = {
  key: 'CCCC2345',
  version: 1,
  data: { key: 'CCCC2345', name: 'Whales', parentCollection: false },
  meta: { numCollections: 0, numItems: 0 },
}

const NESTED = {
  key: 'DDDD2345',
  version: 1,
  data: { key: 'DDDD2345', name: 'Humpbacks', parentCollection: 'CCCC2345' },
  meta: { numCollections: 0, numItems: 0 },
}

const OTHER = {
  key: 'EEEE2345',
  version: 1,
  data: { key: 'EEEE2345', name: 'Dolphins', parentCollection: false },
  meta: { numCollections: 0, numItems: 0 },
}

const GERMAN_NAMES = {
  itemTypes: {},
  fields: { title: 'Titel', date: 'Datum' },
  creatorTypes: { creator: 'Ersteller' },
}

beforeEach(async () => {
  setActivePinia(createPinia())
  // The display names and the language in force outlive a component, so a test
  // that changes either would otherwise decide what the next one starts from.
  resetLabels()
  // Supersede a lazy catalogue switch still resolving from the previous test.
  await setLocale('en-US')
  libraries = [PERSONAL]
  contents = [ITEM]
  requestMock.mockReset()
  requestMock.mockImplementation((path: string) => {
    if (path === '/web/libraries') return Promise.resolve(libraries)
    if (path.startsWith('/web/schema')) {
      return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
    }
    if (path.includes('/collections')) return Promise.resolve({ collections: [] })
    if (path.includes('/tags')) return Promise.resolve({ tags: [] })
    if (path.includes('/children')) return Promise.resolve({ items: [] })
    return Promise.resolve({ total: contents.length, items: contents })
  })
})

/** Let the requests in flight answer, and the answers reach the screen. */
async function settle(wrapper: ReturnType<typeof mount>) {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await wrapper.vm.$nextTick()
}

async function open() {
  const wrapper = mount(LibraryView)
  await settle(wrapper)
  return wrapper
}

describe('the duplicates merge pane', () => {
  it.each([true, false])('keeps group review available with write permission %s', async (writable) => {
    libraries = [{ ...PERSONAL, writable }]
    contents = [ITEM, { ...ITEM, key: 'BBBB2345' }]
    const wrapper = mount(LibraryView, { global: { stubs: { MergePane: true } } })
    await settle(wrapper)
    const store = useLibraryStore()
    store.scope = 'duplicates'
    store.selection = ['AAAA2345', 'BBBB2345']
    await settle(wrapper)
    expect(wrapper.findComponent(MergePane).exists()).toBe(true)
    expect(wrapper.getComponent(MergePane).props('removable')).toBe(writable)
    wrapper.unmount()
  })

  it('opens a whole group from one row and returns after inspecting an individual item', async () => {
    const second = { ...ITEM, key: 'BBBB2345', data: { ...ITEM.data, title: 'Another version' } }
    contents = [ITEM, second]
    const usual = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string) => path.includes('grouped=true')
      ? Promise.resolve({ items: contents, groups: [[ITEM.key, second.key]], total: 2, totalGroups: 1, libraryVersion: 4 })
      : usual(path))
    const wrapper = mount(LibraryView, { global: { stubs: { MergePane: true } } })
    await settle(wrapper)
    await useLibraryStore().selectScope('duplicates')
    await settle(wrapper)
    await wrapper.get(`[data-row="${second.key}"]`).trigger('click')
    await settle(wrapper)
    expect(useLibraryStore().selection).toEqual([ITEM.key, second.key])
    expect(wrapper.findAll('.duplicate-group__row[aria-pressed="true"]')).toHaveLength(2)
    wrapper.getComponent(MergePane).vm.$emit('inspect', second.key)
    await settle(wrapper)
    expect(wrapper.findComponent(MergePane).exists()).toBe(false)
    expect(wrapper.get('.detail__title').text()).toBe('Another version')
    await wrapper.get('[aria-label="Back"]').trigger('click')
    await settle(wrapper)
    expect(wrapper.findComponent(MergePane).exists()).toBe(true)
    expect(useLibraryStore().selection).toEqual([ITEM.key, second.key])
    wrapper.unmount()
  })

  it('finishes the merge callback even when its refresh removes the pane', async () => {
    contents = [ITEM, { ...ITEM, key: 'BBBB2345' }]
    const wrapper = mount(LibraryView, { global: { stubs: { MergePane: true } } })
    await settle(wrapper)
    const store = useLibraryStore()
    store.scope = 'duplicates'
    store.selection = ['AAAA2345', 'BBBB2345']
    await settle(wrapper)
    const pane = wrapper.getComponent(MergePane)
    const merge = vi.spyOn(store, 'mergeItems').mockImplementation(async () => { store.selection = [] })
    const snapshot = { libraryId: 1, version: 4, items: [ITEM] }
    await pane.props('merge')(snapshot, ITEM.key, {})
    await settle(wrapper)
    expect(merge).toHaveBeenCalledWith(snapshot, ITEM.key, {}, 'en-US')
    expect(wrapper.findComponent(MergePane).exists()).toBe(false)
    wrapper.unmount()
  })
})

/**
 * The tools over the item list, which are glyphs and so are found by name.
 *
 * `aria-label` is what a screen reader announces and `title` is what a pointer
 * reveals; both carry the same words, and a test that goes by the label is
 * asking the question a reader without the picture asks.
 */
function labelled(wrapper: ReturnType<typeof mount>, selector: string): string[] {
  return wrapper.findAll(selector).map((entry) => entry.attributes('aria-label') ?? '')
}

async function press(wrapper: ReturnType<typeof mount>, selector: string, label: string) {
  const found = wrapper
    .findAll(selector)
    .find((entry) => entry.attributes('aria-label') === label)
  if (!found) throw new Error(`No ${selector} labelled ${label}`)
  await found.trigger('click')
  // Twice: the search waits a tick of its own before reaching for the field.
  await wrapper.vm.$nextTick()
  await wrapper.vm.$nextTick()
}

/** The tools over the item list. */
function tools(wrapper: ReturnType<typeof mount>): string[] {
  return labelled(wrapper, '.library__tool')
}

async function tool(wrapper: ReturnType<typeof mount>, label: string) {
  await press(wrapper, '.library__tool', label)
}

/** The glyphs beside the item in the detail pane, and beside a selection. */
function itemTools(wrapper: ReturnType<typeof mount>): string[] {
  return labelled(wrapper, '.detail__tools .icon-button')
}

async function itemTool(wrapper: ReturnType<typeof mount>, label: string) {
  await press(wrapper, '.detail__tools .icon-button', label)
}


/** Open the search, which is one more glyph until it is pressed. */
async function search(wrapper: ReturnType<typeof mount>) {
  if (!wrapper.find('.library__search-field').exists()) {
    await tool(wrapper, 'Search this library')
  }
  return wrapper.get('.library__search-field')
}

describe('the detail pane', () => {
  it('is absent until an item is selected', async () => {
    /* An empty third column would take a fifth of the width to say nothing,
       and the width is what the item list needs. */
    const wrapper = await open()

    expect(wrapper.find('.library__detail').exists()).toBe(false)
    expect(wrapper.get('.library').classes()).not.toContain('library--detail')
  })

  it('appears once something is selected', async () => {
    const wrapper = await open()

    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await wrapper.vm.$nextTick()

    expect(wrapper.find('.library__detail').exists()).toBe(true)
    expect(wrapper.get('.library').classes()).toContain('library--detail')
  })

  it('can be closed again, which is the only way back to the wider list', async () => {
    const wrapper = await open()
    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await wrapper.vm.$nextTick()

    await wrapper.get('.detail__close').trigger('click')
    await wrapper.vm.$nextTick()

    expect(wrapper.find('.library__detail').exists()).toBe(false)
    expect(useLibraryStore().selected).toBeNull()
  })
})

describe('the item list', () => {
  it('shows the title of each item', async () => {
    const wrapper = await open()

    expect(wrapper.get('.library__cell--title').text()).toBe('Structure and Interpretation')
  })

  it('is drawn in the shape of its columns while the items load', async () => {
    /* The same row and cells as an item, so the bars sit under the headings
       and a narrow screen drops the same columns. */
    const answer = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string) =>
      /\/items(\?|$)/.test(path) ? new Promise(() => {}) : answer(path),
    )

    const wrapper = mount(LibraryView)
    await settle(wrapper)

    const skeleton = wrapper.get('.library__skeleton')
    expect(skeleton.attributes('aria-hidden')).toBe('true')
    for (const row of skeleton.findAll('.library__row')) {
      expect(row.findAll('.library__cell')).toHaveLength(4)
      expect(row.findAll('.skeleton')).toHaveLength(4)
    }
    // Said to a screen reader, which cannot see the shapes; on screen the
    // shapes say it.
    const status = wrapper.get('.library__state')
    expect(status.text()).toBe('Loading…')
    expect(status.attributes('role')).toBe('status')
    expect(status.classes()).toContain('visually-hidden')
  })
})

/**
 * What the list says when it has nothing to show.
 *
 * The empty state is the one place the interface volunteers advice, and the
 * advice is only right for one of the several reasons a list can be empty.
 */
describe('an empty list', () => {
  const SYNC = 'Nothing here yet. Point the Zotero desktop app at this server and sync.'

  function state(wrapper: ReturnType<typeof mount>): string {
    return wrapper.get('.library__state').text()
  }

  it('tells an untouched library how to get something into it', async () => {
    contents = []

    const wrapper = await open()

    expect(state(wrapper)).toBe(SYNC)
  })

  it('empties the search field when another library is opened', async () => {
    libraries = [PERSONAL, GROUP]
    const wrapper = await open()
    await (await search(wrapper)).setValue('whales')
    const store = useLibraryStore()

    await store.openLibrary(GROUP.id)
    await settle(wrapper)
    // Past the pause a search waits for: the term must not follow.
    await new Promise((resolve) => setTimeout(resolve, 300))

    expect(wrapper.find('.library__search-field').exists()).toBe(false)
    expect(store.search).toBe('')
    expect(requestMock.mock.calls.some(([path]) => String(path).includes('q=whales'))).toBe(false)
  })

  it('does not tell somebody whose search found nothing to go and sync', async () => {
    /* The library has been synced -- that is why there is something to search
       -- so the advice reads as though the sync had not worked. */
    const wrapper = await open()
    contents = []

    await useLibraryStore().setSearch('narwhal')
    await settle(wrapper)

    expect(state(wrapper)).toBe('No items match this search.')
  })

  it('blames the tags when the tags are what emptied it', async () => {
    const wrapper = await open()
    contents = []

    await useLibraryStore().toggleTag('cetacea')
    await settle(wrapper)

    expect(state(wrapper)).toBe('No items carry the selected tags.')
  })

  it('names both when a search and a tag are in force', async () => {
    /* Clearing either one on its own may still leave the list empty, so a
       message naming only one of them sends the reader the wrong way. */
    const wrapper = await open()
    contents = []
    const store = useLibraryStore()

    await store.setSearch('narwhal')
    await store.toggleTag('cetacea')
    await settle(wrapper)

    expect(state(wrapper)).toBe('No items match this search and the selected tags.')
  })

  it('says an empty collection is empty', async () => {
    const usual = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string) =>
      path.includes('/collections') ? Promise.resolve({ collections: [COLLECTION] }) : usual(path),
    )
    const wrapper = await open()
    contents = []

    await wrapper.get('.tree__name').trigger('click')
    await settle(wrapper)

    expect(state(wrapper)).toBe('This collection is empty.')
  })

  it('says the trash is empty', async () => {
    const wrapper = await open()
    contents = []

    await useLibraryStore().selectScope('trash')
    await settle(wrapper)

    expect(state(wrapper)).toBe('The trash is empty.')
  })

  it('does not send a group’s members off to sync their own libraries', async () => {
    /* A group fills up when a member syncs into it, which may well be somebody
       other than whoever is reading this, and may be nobody who can. */
    libraries = [PERSONAL, GROUP]
    contents = []
    const wrapper = await open()

    await wrapper.findAll('.library__library')[1].trigger('click')
    await settle(wrapper)

    expect(state(wrapper)).toBe('Nothing has been added to this group yet.')
  })
})

describe('the column headings', () => {
  function headings(wrapper: ReturnType<typeof mount>): string[] {
    return wrapper.findAll('.library__cell--head').map((cell) => cell.text())
  }

  /** Answer the schema request with the German names, everything else as usual. */
  function speakGerman(): void {
    const usual = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string) =>
      path.startsWith('/web/schema') ? Promise.resolve(GERMAN_NAMES) : usual(path),
    )
  }

  it('are the schema’s own names, so a column reads as the field it holds', async () => {
    /* `creator` is the one that is not a field: the schema names it as a
       creator type, which is what the column shows. */
    useLocaleStore().adopt({ language: 'de', timeZone: null })
    speakGerman()

    const wrapper = await open()

    expect(requestMock).toHaveBeenCalledWith('/web/schema?locale=de')
    expect(headings(wrapper).map((text) => text.split(' ')[0])).toEqual([
      'Titel',
      'Ersteller',
      'Datum',
    ])
  })

  it('follow a change of language without the page being reloaded', async () => {
    const wrapper = await open()
    expect(headings(wrapper)[0]).toContain('Title')

    speakGerman()
    useLocaleStore().adopt({ language: 'de', timeZone: null })
    await settle(wrapper)

    expect(headings(wrapper)[0]).toContain('Titel')
  })
})

/** Every row of the library nav, in the order the column shows them. */
function sidebar(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('.library__library, .library__scope').map((row) => row.text())
}

/**
 * The library the views are drawn inside, by name, or null if they stand on
 * their own. Order alone cannot tell the two arrangements apart -- a flat list
 * ending in the views looks the same as the views nested under the last
 * library -- so this asks the DOM which row they hang from.
 */
function viewsBelongTo(wrapper: ReturnType<typeof mount>): string | null {
  const scopes = wrapper.find('.library__scopes--nested')
  if (!scopes.exists()) return null
  const above = scopes.element.previousElementSibling
  const current = above?.querySelector('.library__library--current')
  if (!current) return null
  return (current.textContent ?? '').replace(/\s+/g, ' ').trim()
}

/**
 * The shape of the sidebar, which is the Zotero web library's shape.
 *
 * Somebody arriving from zotero.org should not have to learn a second
 * arrangement of the same library: "My Library" whatever the account is
 * called, its collections under it, then My Publications and the trash, and
 * groups alongside the personal library on the same level.
 */
describe('the library nav', () => {
  it('can collapse every library without changing the current view or selection', async () => {
    libraries = [PERSONAL, GROUP]
    const wrapper = await open()
    const store = useLibraryStore()
    store.collectionKey = COLLECTION.key
    await store.select(ITEM)
    await settle(wrapper)
    requestMock.mockClear()

    const twisty = wrapper.findAll('.library__twisty-button')[0]
    await twisty.trigger('click')
    await settle(wrapper)

    expect(wrapper.find('.library__scopes--nested').exists()).toBe(false)
    expect(wrapper.findAll('.library__twisty-button').map((button) => button.attributes('aria-expanded'))).toEqual(['false', 'false'])
    expect(store.libraryId).toBe(1)
    expect(store.collectionKey).toBe(COLLECTION.key)
    expect(store.selected?.key).toBe(ITEM.key)
    expect(requestMock).not.toHaveBeenCalled()

    await twisty.trigger('click')
    await settle(wrapper)
    expect(twisty.attributes('aria-expanded')).toBe('true')
    expect(store.collectionKey).toBe(COLLECTION.key)
    expect(store.selected?.key).toBe(ITEM.key)
    expect(requestMock).not.toHaveBeenCalled()
  })

  it('expands only one library, and its name reopens a collapsed library at the top level', async () => {
    libraries = [PERSONAL, GROUP]
    const wrapper = await open()
    const twisties = wrapper.findAll('.library__twisty-button')
    await twisties[1].trigger('click')
    await settle(wrapper)
    expect(twisties.map((button) => button.attributes('aria-expanded'))).toEqual(['false', 'true'])
    expect(viewsBelongTo(wrapper)).toBe('Whale Watchers')
    await twisties[1].trigger('click')
    await settle(wrapper)
    expect(wrapper.find('.library__scopes--nested').exists()).toBe(false)
    await wrapper.findAll('.library__library')[1].trigger('click')
    await settle(wrapper)
    expect(twisties.map((button) => button.attributes('aria-expanded'))).toEqual(['false', 'true'])
    await wrapper.findAll('.library__library')[0].trigger('click')
    await settle(wrapper)
    expect(twisties.map((button) => button.attributes('aria-expanded'))).toEqual(['true', 'false'])
    expect(viewsBelongTo(wrapper)).toBe('My Library')
  })

  it('calls the personal library "My Library", not what the account is called', async () => {
    /* The row is the library, not its owner. The account's own name is on the
       menu at the top of the page, where Zotero puts it too. */
    const wrapper = await open()

    expect(sidebar(wrapper)).toEqual([
      'My Library',
      'Recently Read',
      'My Publications',
      'Duplicate Items',
      'Unfiled Items',
      'Trash',
    ])
    expect(viewsBelongTo(wrapper)).toBe('My Library')
  })

  it('holds nothing else under it — no second row for the library itself', async () => {
    /* "Everything" was altero's own invention and appears in neither the
       desktop client nor the web library; the library row *is* the whole
       library. */
    const wrapper = await open()

    expect(sidebar(wrapper).join(' ')).not.toContain('Everything')
  })

  it('puts the collections where the desktop client puts them', async () => {
    const collections = [COLLECTION, OTHER]
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })

    const wrapper = await open()

    const rows = wrapper
      .findAll('.library__library, .tree__name, .library__scope')
      .map((row) => row.text())
    /* Recently Read above the collections, and the views of the whole library
       below them: the order the desktop client's sidebar has. */
    expect(rows).toEqual([
      'My Library',
      'Recently Read',
      'Dolphins',
      'Whales',
      'My Publications',
      'Duplicate Items',
      'Unfiled Items',
      'Trash',
    ])
  })

  it('keeps personal and group libraries on one level without a group heading', async () => {
    const alone = await open()
    expect(alone.find('.library__heading-group').exists()).toBe(false)

    libraries = [PERSONAL, GROUP]
    const wrapper = await open()

    expect(wrapper.find('.library__heading-group').exists()).toBe(false)
    const roots = wrapper.findAll('.library__nav-row')
    expect(roots).toHaveLength(2)
    expect(roots[0].element.parentElement).toBe(roots[1].element.parentElement)
  })

  it('gives a group its own name, and no My Publications', async () => {
    /* Publishing is something an account does with its own library. */
    libraries = [PERSONAL, GROUP]
    const wrapper = await open()

    await wrapper.findAll('.library__library')[1].trigger('click')
    await settle(wrapper)

    expect(sidebar(wrapper)).toEqual([
      'My Library',
      'Whale Watchers',
      'Recently Read',
      'Duplicate Items',
      'Unfiled Items',
      'Trash',
    ])
    expect(viewsBelongTo(wrapper)).toBe('Whale Watchers')
  })

  it('asks the server for each of the views the client offers', async () => {
    const wrapper = await open()

    for (const [row, scope] of [
      ['Recently Read', 'recentlyread'],
      ['Duplicate Items', 'duplicates'],
      ['Unfiled Items', 'unfiled'],
    ]) {
      requestMock.mockClear()
      await wrapper.findAll('.library__scope').find((e) => e.text() === row)!.trigger('click')
      await settle(wrapper)
      const asked = requestMock.mock.calls.map(([path]) => String(path))
      expect(asked.some((path) => path.includes(`scope=${scope}`))).toBe(true)
    }
  })

  it('asks the server for the publications of the library', async () => {
    const wrapper = await open()

    await wrapper.findAll('.library__scope').find((e) => e.text() === 'My Publications')!.trigger('click')
    await settle(wrapper)

    const asked = requestMock.mock.calls.map(([path]) => String(path))
    expect(asked.some((path) => path.includes('scope=publications'))).toBe(true)
  })

  it('goes back to the whole library when its row is pressed again', async () => {
    /* Otherwise somebody who has walked into a collection has no way back to
       the library except the browser's back button. */
    const collections = [COLLECTION]
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
    const wrapper = await open()
    await wrapper.get('.tree__name').trigger('click')
    await settle(wrapper)
    expect(useLibraryStore().collectionKey).toBe('CCCC2345')

    await wrapper.get('.library__library').trigger('click')
    await settle(wrapper)

    expect(useLibraryStore().collectionKey).toBeNull()
    expect(useLibraryStore().scope).toBe('top')
  })
})

describe('the search field', () => {
  it('is a glyph until it is asked for, and a field after', async () => {
    /* A library is read far more often than it is searched, and a field that
       is always open holds eighteen rems the heading and the tools do not
       have. */
    const wrapper = await open()

    expect(wrapper.find('.library__search-field').exists()).toBe(false)
    expect(tools(wrapper)).toContain('Search this library')

    await search(wrapper)

    expect(wrapper.find('.library__search-field').exists()).toBe(true)
  })

  it('folds away again when it is left with nothing in it', async () => {
    const wrapper = await open()
    const field = await search(wrapper)

    await field.trigger('blur')

    expect(wrapper.find('.library__search-field').exists()).toBe(false)
  })

  it('stays open while it holds a term, whatever the focus does', async () => {
    /* The term is the only thing on screen that says why the list is short. */
    const wrapper = await open()
    const field = await search(wrapper)
    await field.setValue('whales')

    await field.trigger('blur')

    expect(wrapper.find('.library__search-field').exists()).toBe(true)
  })

  it('empties on Escape, and closes on a second one', async () => {
    const wrapper = await open()
    const field = await search(wrapper)
    await field.setValue('whales')

    await field.trigger('keydown.esc')

    expect(useLibraryStore().search).toBe('')
    expect(wrapper.find('.library__search-field').exists()).toBe(true)

    await wrapper.get('.library__search-field').trigger('keydown.esc')

    expect(wrapper.find('.library__search-field').exists()).toBe(false)
  })

  it('offers nothing to clear while it is empty', async () => {
    const wrapper = await open()

    await search(wrapper)

    expect(wrapper.find('.library__search-clear').exists()).toBe(false)
  })

  it('offers a clear once something has been typed', async () => {
    const wrapper = await open()

    await (await search(wrapper)).setValue('whales')

    expect(wrapper.find('.library__search-clear').exists()).toBe(true)
  })

  it('empties the field and the query when it is used', async () => {
    const wrapper = await open()
    await (await search(wrapper)).setValue('whales')

    await wrapper.get('.library__search-clear').trigger('click')

    expect((wrapper.get('.library__search-field').element as HTMLInputElement).value).toBe('')
    expect(useLibraryStore().search).toBe('')
  })

  it('clears at once rather than waiting out the typing pause', async () => {
    /* The pause exists so that typing is one query per phrase. Pressing a
       button is not typing, and a list that keeps its old results for another
       quarter of a second reads as a click that did not register. */
    const wrapper = await open()
    const store = useLibraryStore()
    const field = await search(wrapper)

    vi.useFakeTimers()
    try {
      // Typed under fake timers, so the pause it starts is ours to advance.
      await field.setValue('whales')
      await vi.advanceTimersByTimeAsync(300)
      expect(store.search).toBe('whales')

      await wrapper.get('.library__search-clear').trigger('click')

      // Asserted without letting any timer run: the query is already gone.
      expect(store.search).toBe('')
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('making and removing collections', () => {
  /** Answer the tree with `collections`, and let a write succeed. */
  function withCollections(collections: unknown[], write?: (path: string) => Promise<unknown>) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') {
        return write ? write(path) : Promise.resolve(COLLECTION)
      }
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  /**
   * Click the sidebar row for `name`.
   *
   * Driven through the interface rather than by reaching for the store: the
   * component holds a store of its own, and a test that calls `useStore()`
   * halfway through can be handed a different one -- an earlier test's Pinia
   * can still be the active one when a leftover request of its own resolves.
   * Clicking the row is what a reader does anyway.
   */
  function openCollection(wrapper: ReturnType<typeof mount>, name: string) {
    const row = wrapper.findAll('.tree__name').find((entry) => entry.text().includes(name))
    if (!row) throw new Error(`No collection row for ${name}`)
    return row.trigger('click')
  }

  /** The library's own plus, on the row that stands for its top level. */
  function libraryAction(wrapper: ReturnType<typeof mount>) {
    return wrapper.get('.library__action')
  }

  /** The plus or the pencil on the row for `name`. */
  function rowAction(
    wrapper: ReturnType<typeof mount>,
    name: string,
    action: 'add' | 'settings',
  ) {
    const label =
      action === 'add' ? `New subcollection inside “${name}”` : `Settings for “${name}”`
    return wrapper.get(`[aria-label="${label}"]`)
  }

  /** Open the settings of `name`, and press Delete in them. */
  async function askToDelete(wrapper: ReturnType<typeof mount>, name: string) {
    await rowAction(wrapper, name, 'settings').trigger('click')
    await wrapper.findAll('.dialog__actions button')[0].trigger('click')
    await wrapper.vm.$nextTick()
  }

  /** The calls that changed something. */
  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  it('offers to make one in a library with none, which is where it is needed most', async () => {
    const wrapper = await open()

    expect(wrapper.find('.library__action').exists()).toBe(true)
    expect(wrapper.find('.tree').exists()).toBe(false)
  })

  it('puts the plus on the row naming the library, not on a view below it', async () => {
    /* That row is what the collections hang from, so it is the row a
       collection is added on. */
    withCollections([COLLECTION])
    const wrapper = await open()

    const row = libraryAction(wrapper).element.closest('.library__nav-row')
    expect(row?.querySelector('.library__library')?.textContent).toContain('My Library')
  })

  it('offers it only on the library being read', async () => {
    /* The tree below belongs to that one; a plus on another library would
       write to something nothing on screen is showing. */
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withCollections([COLLECTION])
    const wrapper = await open()

    expect(wrapper.findAll('.library__action')).toHaveLength(1)
    const row = wrapper.get('.library__action').element.closest('.library__nav-row')
    expect(row?.querySelector('.library__library')?.textContent).toContain('My Library')
  })

  it('puts the library’s plus where a collection’s is, and calls it the same', async () => {
    /* Two controls that do the same thing at two levels of one list. */
    withCollections([COLLECTION])
    const wrapper = await open()

    expect(libraryAction(wrapper).attributes('aria-label')).toBe('New collection')
    expect(rowAction(wrapper, 'Whales', 'add').attributes('aria-label')).toBe(
      'New subcollection inside “Whales”',
    )
  })

  it('offers nothing of the sort in a library that may only be read', async () => {
    /* Whether this account may write is the server's answer, and a control the
       server will refuse is a control not to draw. */
    libraries = [PERSONAL, GROUP]
    withCollections([COLLECTION])
    const wrapper = await open()
    await wrapper.findAll('.library__library')[1].trigger('click')
    await settle(wrapper)

    expect(wrapper.find('.library__action').exists()).toBe(false)
    expect(wrapper.findAll('.tree__action')).toHaveLength(0)
  })

  it('lists the collections with the views, as one hierarchy under the library', async () => {
    /* A collection is another thing the library can be narrowed to, not a
       separate kind of place, and there is no heading saying otherwise. The
       collections come first, as they do in Zotero's own web library. */
    withCollections([COLLECTION])
    const wrapper = await open()

    const rows = wrapper.get('.library__scopes').findAll('.library__label, .tree__label')
    expect(rows.map((row) => row.text())).toEqual([
      'Recently Read',
      'Whales',
      'My Publications',
      'Duplicate Items',
      'Unfiled Items',
      'Trash',
    ])
  })

  it('opens a dialog rather than a field on its own', async () => {
    /* Where it goes is half of what making one takes, and a field alone says
       nothing about that. */
    withCollections([])
    const wrapper = await open()

    await libraryAction(wrapper).trigger('click')

    expect(wrapper.get('dialog').element.open).toBe(true)
    expect(wrapper.get('.dialog__where').text()).toContain('Created in')
  })

  it('names the library it will be made in', async () => {
    withCollections([])
    const wrapper = await open()

    await libraryAction(wrapper).trigger('click')

    expect(wrapper.get('.dialog__path').text()).toContain('My Library')
  })

  it('shows the path down to the row the plus was pressed on', async () => {
    /* This is the whole point of the dialog: "here" is a place in a tree, and
       the tree is where it has to be shown. */
    withCollections([COLLECTION, NESTED])
    const wrapper = await open()
    await wrapper.get('.tree__twisty').trigger('click')

    await rowAction(wrapper, 'Humpbacks', 'add').trigger('click')

    const steps = wrapper.findAll('.dialog__step-name').map((step) => step.text())
    expect(steps).toEqual(['My Library', 'Whales', 'Humpbacks'])
  })

  it('sends the name that was typed', async () => {
    withCollections([])
    const wrapper = await open()

    await libraryAction(wrapper).trigger('click')
    await wrapper.get('.dialog .control').setValue('Papers')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      ['/web/libraries/1/collections', { method: 'POST', body: { name: 'Papers' } }],
    ])
  })

  it('makes one at the top level whatever is open, because the row says so', async () => {
    /* The plus belongs to the library's row, so it means that row -- not
       wherever the reader happens to have clicked. */
    withCollections([COLLECTION])
    const wrapper = await open()
    await openCollection(wrapper, 'Whales')
    await settle(wrapper)

    await libraryAction(wrapper).trigger('click')
    await wrapper.get('.dialog .control').setValue('Papers')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()[0][1]).toEqual({ method: 'POST', body: { name: 'Papers' } })
  })

  it('sends the parent when the row asked for a subcollection', async () => {
    /* The plus on a row acts on that row, whether or not it is the selected
       one -- otherwise it would be the same control twice. */
    withCollections([COLLECTION, OTHER])
    const wrapper = await open()
    await openCollection(wrapper, 'Dolphins')
    await settle(wrapper)

    await rowAction(wrapper, 'Whales', 'add').trigger('click')
    await wrapper.get('.dialog .control').setValue('Drafts')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()[0][1]).toEqual({
      method: 'POST',
      body: { name: 'Drafts', parentCollection: 'CCCC2345' },
    })
  })

  it('says which collection it is about to make one inside', async () => {
    withCollections([COLLECTION])
    const wrapper = await open()

    await rowAction(wrapper, 'Whales', 'add').trigger('click')

    expect(wrapper.get('.dialog__path').text()).toContain('Whales')
  })

  it('closes without writing when the dialog is dismissed', async () => {
    withCollections([])
    const wrapper = await open()
    await libraryAction(wrapper).trigger('click')

    await wrapper.findAll('.dialog__actions button')[0].trigger('click')
    await settle(wrapper)

    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('refuses an empty name without asking the server', async () => {
    withCollections([])
    const wrapper = await open()

    await libraryAction(wrapper).trigger('click')
    await wrapper.get('.dialog .control').setValue('   ')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([])
    expect(wrapper.get('.dialog__error').text()).toContain('A collection needs a name.')
  })

  it('asks before removing one, and does nothing until answered', async () => {
    withCollections([COLLECTION])
    const wrapper = await open()

    await askToDelete(wrapper, 'Whales')

    expect(wrapper.get('.confirm').text()).toContain('Whales')
    expect(writes()).toEqual([])
  })

  it('asks under the tree rather than in the dialog, where the collection can be seen', async () => {
    withCollections([COLLECTION])
    const wrapper = await open()

    await askToDelete(wrapper, 'Whales')

    expect(wrapper.find('dialog').exists()).toBe(false)
    expect(wrapper.get('.confirm').text()).toContain('stay in the library')
  })

  it('removes it once that is confirmed', async () => {
    withCollections([COLLECTION], () => Promise.resolve(null))
    const wrapper = await open()
    await askToDelete(wrapper, 'Whales')

    await wrapper.findAll('.confirm button')[1].trigger('click')
    await settle(wrapper)

    expect(writes()).toEqual([
      ['/web/libraries/1/collections/CCCC2345', { method: 'DELETE' }],
    ])
  })

  it('leaves it alone when the question is dismissed', async () => {
    withCollections([COLLECTION])
    const wrapper = await open()
    await askToDelete(wrapper, 'Whales')

    await wrapper.findAll('.confirm button')[0].trigger('click')
    await settle(wrapper)

    expect(writes()).toEqual([])
    expect(wrapper.find('.confirm').exists()).toBe(false)
  })

  it('drops the question when another library is opened', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withCollections([COLLECTION])
    const wrapper = await open()
    await askToDelete(wrapper, 'Whales')

    await useLibraryStore().openLibrary(GROUP.id)
    await settle(wrapper)

    expect(wrapper.find('.confirm').exists()).toBe(false)
  })

  it('reports a refusal in the dialog, which stays open with the name in it', async () => {
    withCollections([], () => Promise.reject(new Error('You cannot change this library')))
    const wrapper = await open()

    await libraryAction(wrapper).trigger('click')
    await wrapper.get('.dialog .control').setValue('Papers')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(wrapper.get('.dialog__error').text()).toContain('You cannot change this library')
    expect((wrapper.get('.dialog .control').element as HTMLInputElement).value).toBe('Papers')
    expect(wrapper.find('.library__state--error').exists()).toBe(false)
  })
})

/**
 * The settings of one collection: its name, where it sits, and its removal.
 *
 * One dialog for the three because they are one thought, and because a sidebar
 * row has space for a pair of icons rather than a menu of them.
 */
describe('collection settings', () => {
  const NESTED_TREE = [COLLECTION, NESTED, OTHER]

  function withCollections(collections: unknown[], write?: (path: string) => Promise<unknown>) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') {
        return write ? write(path) : Promise.resolve(COLLECTION)
      }
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  /** Open the settings of the collection called `name`, expanding to reach it. */
  async function settings(wrapper: ReturnType<typeof mount>, name: string) {
    const pencil = `[aria-label="Settings for “${name}”"]`
    if (!wrapper.find(pencil).exists()) {
      await wrapper.get('button.tree__twisty').trigger('click')
    }
    await wrapper.get(pencil).trigger('click')
    await wrapper.vm.$nextTick()
  }

  /** What the "Inside" picker offers, in order. */
  function places(wrapper: ReturnType<typeof mount>) {
    return wrapper.findAll('#collection-settings-parent option').map((option) => option.text())
  }

  it('opens with the collection as it stands', async () => {
    withCollections(NESTED_TREE)
    const wrapper = await open()

    await settings(wrapper, 'Whales')

    expect((wrapper.get('#collection-settings-name').element as HTMLInputElement).value).toBe(
      'Whales',
    )
    expect(writes()).toEqual([])
  })

  it('sends the name and the parent together, because it is one save', async () => {
    withCollections(NESTED_TREE, () => Promise.resolve(COLLECTION))
    const wrapper = await open()
    await settings(wrapper, 'Whales')

    await wrapper.get('#collection-settings-name').setValue('Cetaceans')
    await wrapper.get('#collection-settings-parent').setValue('EEEE2345')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/collections/CCCC2345',
        { method: 'PATCH', body: { name: 'Cetaceans', parentCollection: 'EEEE2345' } },
      ],
    ])
    expect(wrapper.find('dialog').exists()).toBe(false)
  })

  it('offers the library itself as the place with no parent', async () => {
    /* "No parent" is not an absence to a reader: it is the library, which is
       the row the top-level collections hang from. */
    withCollections(NESTED_TREE)
    const wrapper = await open()

    await settings(wrapper, 'Humpbacks')

    expect(places(wrapper)[0]).toBe('My Library')
  })

  it('never offers to put a collection inside itself', async () => {
    /* A loop takes the branch out of the tree: it still exists and nothing
       reaches it. The server refuses it; this is why nobody is asked. */
    withCollections(NESTED_TREE)
    const wrapper = await open()

    await settings(wrapper, 'Whales')

    expect(places(wrapper).map((label) => label.trim())).toEqual(['My Library', 'Dolphins'])
  })

  it('moves a collection back to the top level', async () => {
    withCollections(NESTED_TREE, () => Promise.resolve(NESTED))
    const wrapper = await open()
    await settings(wrapper, 'Humpbacks')

    /* The library's option carries `null` rather than a string, so it is
       selected by index and the change is announced by hand. */
    const parent = wrapper.get('#collection-settings-parent')
    ;(parent.element as HTMLSelectElement).selectedIndex = 0
    await parent.trigger('change')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/collections/DDDD2345',
        { method: 'PATCH', body: { name: 'Humpbacks', parentCollection: null } },
      ],
    ])
  })

  it('refuses an empty name without asking the server', async () => {
    withCollections(NESTED_TREE)
    const wrapper = await open()
    await settings(wrapper, 'Whales')

    await wrapper.get('#collection-settings-name').setValue('   ')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([])
    expect(wrapper.get('.dialog__error').text()).toContain('A collection needs a name.')
  })

  it('reports a refusal in the dialog, which stays open with what was typed', async () => {
    withCollections(NESTED_TREE, () => Promise.reject(new Error('You cannot change this library')))
    const wrapper = await open()
    await settings(wrapper, 'Whales')

    await wrapper.get('#collection-settings-name').setValue('Cetaceans')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(wrapper.get('.dialog__error').text()).toContain('You cannot change this library')
    expect((wrapper.get('#collection-settings-name').element as HTMLInputElement).value).toBe(
      'Cetaceans',
    )
  })

  it('is not offered at all in a library this account may only read', async () => {
    libraries = [GROUP]
    withCollections(NESTED_TREE)
    const wrapper = await open()

    expect(wrapper.find('[aria-label="Settings for “Whales”"]').exists()).toBe(false)
  })
})

/**
 * Moving items about, by pointer and by keyboard.
 *
 * A drag is quick and some readers cannot do it at all, so everything here has
 * to work twice: dropping a row on a sidebar row, and saying the same thing
 * with a key or a button. The tests come in pairs for that reason.
 */
/**
 * The width of the detail pane.
 *
 * The same decision as the sidebar's and the same machinery, with one
 * difference that is easy to get backwards: the pane is on the *right* of its
 * grip, so it grows as the grip goes left. The keys move the grip, not the
 * pane, so `ArrowRight` still moves the divide rightwards -- which makes the
 * pane narrower.
 */
describe('the detail width', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  function width(wrapper: ReturnType<typeof mount>): number {
    const style = wrapper.get('.library').attributes('style') ?? ''
    return Number(/--detail-width:\s*(\d+)px/.exec(style)?.[1])
  }

  function grip(wrapper: ReturnType<typeof mount>) {
    return wrapper.get('.library__grip--detail')
  }

  /** Open the library with an item selected, which is what draws the pane. */
  async function opened() {
    const wrapper = await open()
    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await settle(wrapper)
    return wrapper
  }

  it('has no grip while there is no pane to size', async () => {
    const wrapper = await open()

    expect(wrapper.find('.library__grip--detail').exists()).toBe(false)
  })

  it('starts at the remembered width', async () => {
    localStorage.setItem(DETAIL_STORAGE_KEY, '500')

    const wrapper = await opened()

    expect(width(wrapper)).toBe(500)
  })

  it('grows as the grip is dragged towards the list', async () => {
    const wrapper = await opened()

    grip(wrapper).element.dispatchEvent(
      new MouseEvent('pointerdown', { clientX: 800, bubbles: true }),
    )
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 700 }))
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 700 }))
    await wrapper.vm.$nextTick()

    expect(width(wrapper)).toBe(DETAIL_DEFAULT + 100)
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(localStorage.getItem(DETAIL_STORAGE_KEY)).toBe(String(DETAIL_DEFAULT + 100))
  })

  it('moves the divide, not the pane, under the arrow keys', async () => {
    const wrapper = await opened()

    await grip(wrapper).trigger('keydown', { key: 'ArrowRight' })

    expect(width(wrapper)).toBe(DETAIL_DEFAULT - 16)
  })

  it('goes no narrower than prose can be read in, and no wider than the list allows', async () => {
    const wrapper = await opened()

    await grip(wrapper).trigger('keydown', { key: 'Home' })
    expect(width(wrapper)).toBe(DETAIL_MAX)

    await grip(wrapper).trigger('keydown', { key: 'End' })
    expect(width(wrapper)).toBe(DETAIL_MIN)
  })

  it('is a separator of its own, named apart from the one beside the tree', async () => {
    const wrapper = await opened()

    expect(grip(wrapper).attributes('aria-label')).toBe('Detail width')
    expect(wrapper.findAll('[role="separator"]')).toHaveLength(2)
  })
})

describe('filing, trashing and copying items', () => {
  const TRASHED = {
    key: 'BBBB2345',
    version: 2,
    data: { itemType: 'book', title: 'Thrown away', deleted: 1 },
    meta: {},
  }

  function withLibrary(
    collections: unknown[],
    write?: (path: string, options?: { method?: string }) => Promise<unknown>,
  ) {
    requestMock.mockImplementation(
      (path: string, options?: { method?: string; body?: unknown }) => {
        if (options?.method && options.method !== 'GET') {
          return write ? write(path, options) : Promise.resolve({ deleted: 1 })
        }
        if (path === '/web/libraries') return Promise.resolve(libraries)
        if (path.startsWith('/web/schema')) {
          return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
        }
        if (path.includes('/collections')) return Promise.resolve({ collections })
        if (path.includes('/tags')) return Promise.resolve({ tags: [] })
        if (path.includes('/children')) return Promise.resolve({ items: [] })
        if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(contents[0])
        return Promise.resolve({ total: contents.length, items: contents })
      },
    )
  }

  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  function row(wrapper: ReturnType<typeof mount>, title = 'Structure and Interpretation') {
    const found = wrapper
      .findAll('.library__row:not(.library__row--head)')
      .find((entry) => entry.text().includes(title))
    if (!found) throw new Error(`No item row for ${title}`)
    return found
  }

  /*
   * Carrying a row onto another one.
   *
   * Pointer events rather than the browser's drag and drop, which is what the
   * interface itself uses -- a touch never produces `dragstart`. What is under
   * the pointer is `elementFromPoint`, which jsdom does not implement, so the
   * answer is stated: the row being aimed at.
   */
  function fire(element: EventTarget, type: string, options: PointerEventInit = {}): void {
    element.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        pointerType: 'mouse',
        clientX: 10,
        clientY: 10,
        ...options,
      }),
    )
  }

  async function carry(
    wrapper: ReturnType<typeof mount>,
    from: Element,
    target: Element | null,
    { shift = false, touch = false } = {},
  ) {
    document.elementFromPoint = () => target
    fire(from, 'pointerdown', { pointerType: touch ? 'touch' : 'mouse' })
    if (touch) await new Promise((resolve) => setTimeout(resolve, 400))
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()
    fire(window, 'pointerup', { clientX: 200, clientY: 200, shiftKey: shift })
    await settle(wrapper)
  }

  /** Carry the item row for `title` onto `target`. */
  async function drag(
    wrapper: ReturnType<typeof mount>,
    target: Element | null,
    { shift = false, title = 'Structure and Interpretation' } = {},
  ) {
    await carry(wrapper, row(wrapper, title).element, target, { shift })
  }

  /** The sidebar row for a collection, which is what a drop lands on. */
  function collectionRow(wrapper: ReturnType<typeof mount>, name: string) {
    const found = wrapper.findAll('.tree__row').find((entry) => entry.text().includes(name))
    if (!found) throw new Error(`No collection row for ${name}`)
    return found.element
  }

  function libraryRow(wrapper: ReturnType<typeof mount>, name: string) {
    const found = wrapper.findAll('.library__nav-row').find((entry) => entry.text().includes(name))
    if (!found) throw new Error(`No library row for ${name}`)
    return found.element
  }

  function trashRow(wrapper: ReturnType<typeof mount>) {
    const found = wrapper
      .findAll('.library__scope-row')
      .find((entry) => entry.text().includes('Trash'))
    if (!found) throw new Error('No trash row')
    return found.element
  }

  it('files an item in the collection it was dropped on', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()

    await drag(wrapper, collectionRow(wrapper, 'Whales'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], addCollections: ['CCCC2345'] } },
      ],
    ])
  })

  it('does not offer a collection to a note under an item', async () => {
    /* Filed with its parent, never alone: the server refuses it as the
       desktop refuses the drop. */
    contents = [
      {
        key: 'NNNN2345',
        version: 1,
        data: { itemType: 'note', note: '<p>A passing thought</p>', parentItem: 'AAAA2345' },
        meta: {},
      },
    ]
    withLibrary([COLLECTION])
    const wrapper = await open()

    await drag(wrapper, collectionRow(wrapper, 'Whales'), { title: 'A passing thought' })

    expect(writes()).toEqual([])
  })

  it.each([true, false])('confirms a drop after the write only when successful: %s', async (success) => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    let complete!: () => void
    let fail!: (error: Error) => void
    const pending = new Promise<void>((resolve, reject) => { complete = resolve; fail = reject })
    vi.spyOn(useLibraryStore(), 'fileItems').mockReturnValue(pending)
    const target = collectionRow(wrapper, 'Whales')
    await drag(wrapper, target)
    expect(target.classList.contains('drop-confirmed')).toBe(false)
    if (success) complete()
    else fail(new Error('Write refused'))
    await settle(wrapper)
    expect(target.classList.contains('drop-confirmed')).toBe(success)
    if (!success) expect(wrapper.text()).toContain('Write refused')
    wrapper.unmount()
  })

  it('adds rather than moves, which is what a collection is', async () => {
    /* An item can be in several collections, so dropping it in one does not
       take it out of another. Holding Shift is how you say otherwise. */
    withLibrary([COLLECTION, OTHER])
    const wrapper = await open()
    await wrapper
      .findAll('.tree__name')
      .find((entry) => entry.text().includes('Dolphins'))!
      .trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await drag(wrapper, collectionRow(wrapper, 'Whales'))

    expect(writes()[0][1].body).toEqual({ items: ['AAAA2345'], addCollections: ['CCCC2345'] })
  })

  it('moves it when Shift is held, in one request', async () => {
    withLibrary([COLLECTION, OTHER])
    const wrapper = await open()
    await wrapper
      .findAll('.tree__name')
      .find((entry) => entry.text().includes('Dolphins'))!
      .trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await drag(wrapper, collectionRow(wrapper, 'Whales'), { shift: true })

    expect(writes()).toHaveLength(1)
    expect(writes()[0][1].body).toEqual({
      items: ['AAAA2345'],
      addCollections: ['CCCC2345'],
      removeCollections: ['EEEE2345'],
    })
  })

  it('trashes an item dropped on the trash', async () => {
    withLibrary([])
    const wrapper = await open()

    await drag(wrapper, trashRow(wrapper))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], deleted: true } },
      ],
    ])
  })

  it('takes it out of the collection being shown when dropped on the library', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await wrapper.findAll('.tree__name')[0].trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await drag(wrapper, libraryRow(wrapper, 'My Library'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], removeCollections: ['CCCC2345'] } },
      ],
    ])
  })

  it('writes nothing when it is dropped on the library outside a collection', async () => {
    /* There is nothing to take it out of, and "put it where it already is" is
       not a request worth a library version. */
    withLibrary([COLLECTION])
    const wrapper = await open()

    await drag(wrapper, libraryRow(wrapper, 'My Library'))

    expect(writes()).toEqual([])
  })

  it('copies it into another library it was dropped on', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withLibrary([])
    const wrapper = await open()

    await drag(wrapper, libraryRow(wrapper, 'Whale Watchers'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items/copy',
        { method: 'POST', body: { items: ['AAAA2345'], library: 7 } },
      ],
    ])
  })

  it('carries nothing at all in a library this account may only read', async () => {
    libraries = [GROUP]
    withLibrary([COLLECTION])
    const wrapper = await open()

    await drag(wrapper, collectionRow(wrapper, 'Whales'))

    expect(wrapper.find('.library__cargo').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('shows what is being carried, since the browser no longer does', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()

    document.elementFromPoint = () => collectionRow(wrapper, 'Whales')
    fire(row(wrapper).element, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.library__cargo-label').text()).toBe('Structure and Interpretation')
    expect(wrapper.get('.library__cargo .count-badge').text()).toBe('1')
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    await settle(wrapper)
    expect(wrapper.find('.library__cargo').exists()).toBe(false)
  })

  it('does not also select the row it was carried from', async () => {
    /* The carry ends on the row it began on as far as the browser is
       concerned, so a click follows it. */
    withLibrary([COLLECTION])
    const wrapper = mount(LibraryView, { attachTo: document.body })
    await settle(wrapper)

    const from = row(wrapper).element
    document.elementFromPoint = () => collectionRow(wrapper, 'Whales')
    fire(from, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    /* Dispatched where the browser dispatches it: straight after the pointer
       is released, in the same turn. */
    from.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }))
    await settle(wrapper)

    expect(wrapper.find('.library__detail').exists()).toBe(false)
  })

  it('waits for a finger to stay put, so a scroll is not a drag', async () => {
    /* A mouse has nothing else it could be doing; a finger that moves is
       usually scrolling the list it is touching. */
    withLibrary([COLLECTION])
    const wrapper = await open()

    document.elementFromPoint = () => collectionRow(wrapper, 'Whales')
    fire(row(wrapper).element, 'pointerdown', { pointerType: 'touch' })
    fire(window, 'pointermove', { clientX: 10, clientY: 120, pointerType: 'touch' })
    fire(window, 'pointerup', { clientX: 10, clientY: 120, pointerType: 'touch' })
    await settle(wrapper)

    expect(writes()).toEqual([])
  })

  it('carries from a finger that holds still first', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()

    await carry(wrapper, row(wrapper).element, collectionRow(wrapper, 'Whales'), { touch: true })

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], addCollections: ['CCCC2345'] } },
      ],
    ])
  })

  it('trashes with the Delete key, so a pointer is not the only way', async () => {
    withLibrary([])
    const wrapper = await open()

    await row(wrapper).trigger('keydown', { key: 'Delete' })
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], deleted: true } },
      ],
    ])
  })

  it('asks first when Delete would remove something for good', async () => {
    /* Out of the trash there is nowhere further to put it, so this is the one
       action in the interface that cannot be undone. */
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await row(wrapper, 'Thrown away').trigger('keydown', { key: 'Delete' })
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.confirm').text()).toContain('cannot be undone')
    expect(writes()).toEqual([])
  })

  it('deletes it once that is answered', async () => {
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    requestMock.mockClear()
    await row(wrapper, 'Thrown away').trigger('keydown', { key: 'Delete' })
    await wrapper.vm.$nextTick()

    await wrapper.findAll('.confirm button')[1].trigger('click')
    await settle(wrapper)

    expect(writes()).toEqual([
      ['/web/libraries/1/items?itemKey=BBBB2345', { method: 'DELETE' }],
    ])
  })

  it('offers to empty the trash, but only in the trash', async () => {
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()

    expect(tools(wrapper)).not.toContain('Empty the trash')

    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)

    expect(tools(wrapper)).toContain('Empty the trash')
  })

  it('draws emptying the trash as the same act as deleting one item', async () => {
    /* Both are the deletion that cannot be undone, and a reader who has learnt
       the bin with a cross through it on one row must not meet the plain bin —
       which everywhere here means the trash — on all of them. */
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    await row(wrapper, 'Thrown away').trigger('click')
    await settle(wrapper)

    /* The paths themselves, not the markup: the two are drawn by the same
       component under different parents, so the scope attributes differ. */
    const glyph = (selector: string, label: string) =>
      wrapper
        .findAll(selector)
        .find((entry) => entry.attributes('aria-label') === label)!
        .findAll('path')
        .map((path) => path.attributes('d'))

    expect(glyph('.library__tools .icon-button', 'Empty the trash')).toEqual(glyph('.detail__tools .icon-button', 'Delete'))
    expect(glyph('.library__tools .icon-button', 'Empty the trash')).not.toEqual(
      glyph('.detail__tools .icon-button', 'Move or copy…'),
    )
  })

  it('empties it once that is answered', async () => {
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await tool(wrapper, 'Empty the trash')
    await wrapper.findAll('.confirm button')[1].trigger('click')
    await settle(wrapper)

    expect(writes()).toEqual([['/web/libraries/1/trash', { method: 'DELETE' }]])
  })

  it('drops the question when another library is opened', async () => {
    /* It was asked about this library's trash and does not say so, and the
       answer would have emptied the other one's. */
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    contents = [TRASHED]
    withLibrary([])
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    await tool(wrapper, 'Empty the trash')
    expect(wrapper.get('.confirm').text()).toContain('Delete everything in the trash?')

    await wrapper.findAll('.library__library').find((e) => e.text().includes(GROUP.name))!.trigger('click')
    await settle(wrapper)

    expect(useLibraryStore().libraryId).toBe(GROUP.id)
    expect(wrapper.find('.confirm').exists()).toBe(false)
  })

  it('says what went wrong rather than doing nothing visible', async () => {
    withLibrary([COLLECTION], () => Promise.reject(new Error('You cannot change this library')))
    const wrapper = await open()

    await drag(wrapper, collectionRow(wrapper, 'Whales'))

    expect(wrapper.get('.library__state--error').text()).toContain('You cannot change this library')
  })

  it('carries the same errands in the detail pane, in words', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await itemTool(wrapper, 'Move to trash')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], deleted: true } },
      ],
    ])
  })

  it('files from the dialog what a drop would have filed', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await itemTool(wrapper, 'Move or copy…')
    await wrapper.vm.$nextTick()
    await wrapper.get('#item-destination').setValue('place:CCCC2345')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        { method: 'PATCH', body: { items: ['AAAA2345'], addCollections: ['CCCC2345'] } },
      ],
    ])
    expect(wrapper.find('dialog').exists()).toBe(false)
  })

  it('copies from the dialog into another library', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withLibrary([])
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await itemTool(wrapper, 'Move or copy…')
    await wrapper.vm.$nextTick()
    await wrapper.get('#item-destination').setValue('library:7')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()[0]).toEqual([
      '/web/libraries/1/items/copy',
      { method: 'POST', body: { items: ['AAAA2345'], library: 7 } },
    ])
  })

  it('offers no such buttons in a library this account may only read', async () => {
    libraries = [GROUP]
    withLibrary([])
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)

    /* Export… is the exception and belongs here: it writes nothing to the
       library, so a member who may read a group may take a copy of its
       bibliography. Every button that does change something is gone. */
    expect(itemTools(wrapper)).toEqual(['Export…'])
  })
})

/**
 * Picking out more than one row, and doing something to all of them.
 *
 * The point of every one of these is that the interface sends *one* request:
 * the reader who picked out three rows and dragged them onto a collection did
 * one thing, and three requests would be three library versions for it. So most
 * of what is asserted here is the shape and the count of what went out.
 */
describe('picking out several items', () => {
  const SECOND = {
    key: 'BBBB2345',
    version: 1,
    data: { itemType: 'book', title: 'The Dispossessed' },
    meta: {},
  }
  const THIRD = {
    key: 'CCCC9999',
    version: 1,
    data: { itemType: 'journalArticle', title: 'On whales' },
    meta: {},
  }

  function withLibrary(collections: unknown[] = []) {
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(contents[0])
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  function rows(wrapper: ReturnType<typeof mount>) {
    return wrapper.findAll('.library__row:not(.library__row--head)')
  }

  function picked(wrapper: ReturnType<typeof mount>) {
    return wrapper.findAll('.library__row--selected').map((entry) => entry.text())
  }

  /* The same carry the block above uses: pointer events rather than the
     browser's drag and drop, and `elementFromPoint` stated rather than
     implemented, which jsdom does not do. */
  function fire(element: EventTarget, type: string, options: PointerEventInit = {}): void {
    element.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        pointerType: 'mouse',
        clientX: 10,
        clientY: 10,
        ...options,
      }),
    )
  }

  async function carry(
    wrapper: ReturnType<typeof mount>,
    from: Element,
    target: Element | null,
  ) {
    document.elementFromPoint = () => target
    fire(from, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    await settle(wrapper)
  }

  function collectionRow(wrapper: ReturnType<typeof mount>, name: string) {
    const found = wrapper.findAll('.tree__row').find((entry) => entry.text().includes(name))
    if (!found) throw new Error(`No collection row for ${name}`)
    return found.element
  }

  function libraryRow(wrapper: ReturnType<typeof mount>, name: string) {
    const found = wrapper.findAll('.library__nav-row').find((entry) => entry.text().includes(name))
    if (!found) throw new Error(`No library row for ${name}`)
    return found.element
  }

  function trashRow(wrapper: ReturnType<typeof mount>) {
    const found = wrapper
      .findAll('.library__scope-row')
      .find((entry) => entry.text().includes('Trash'))
    if (!found) throw new Error('No trash row')
    return found.element
  }

  beforeEach(() => {
    contents = [ITEM, SECOND, THIRD]
  })

  it('adds a row to the selection when Ctrl is held', async () => {
    withLibrary()
    const wrapper = await open()

    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[2].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345', 'CCCC9999'])
  })

  it('takes one out again the same way', async () => {
    withLibrary()
    const wrapper = await open()

    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345'])
  })

  it('takes everything between when Shift is held', async () => {
    withLibrary()
    const wrapper = await open()

    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[2].trigger('click', { shiftKey: true })
    await settle(wrapper)

    expect(picked(wrapper)).toHaveLength(3)
  })

  it('shrinks the range when the second click is nearer than the last', async () => {
    /* A range is replaced rather than added to, or clicking back would leave
       rows picked out with nothing on screen saying why. */
    withLibrary()
    const wrapper = await open()

    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[2].trigger('click', { shiftKey: true })
    await rows(wrapper)[1].trigger('click', { shiftKey: true })
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345', 'BBBB2345'])
  })

  it('goes back to one row on an ordinary click', async () => {
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[2].trigger('click', { ctrlKey: true })

    await rows(wrapper)[1].trigger('click')
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual(['BBBB2345'])
  })

  it('files the whole selection in one request', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await carry(wrapper, rows(wrapper)[0].element, collectionRow(wrapper, 'Whales'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        {
          method: 'PATCH',
          body: { items: ['AAAA2345', 'BBBB2345'], addCollections: ['CCCC2345'] },
        },
      ],
    ])
  })

  it('carries one row alone when it was not picked out', async () => {
    /* A drag does not change the selection, so it says what it holds instead:
       the row under the pointer, and nothing that was lit up elsewhere. */
    withLibrary([COLLECTION])
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await carry(wrapper, rows(wrapper)[2].element, collectionRow(wrapper, 'Whales'))

    expect(writes()[0][1].body.items).toEqual(['CCCC9999'])
  })

  it('names how many are being carried rather than one of their titles', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    document.elementFromPoint = () => collectionRow(wrapper, 'Whales')
    fire(rows(wrapper)[0].element, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.library__cargo-label').text()).toBe('2 items')
    expect(wrapper.get('.library__cargo .count-badge').text()).toBe('2')

    // Put it down on nothing: the carry listens on the window, and one left
    // open would be released by the next test's pointer.
    document.elementFromPoint = () => null
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    await settle(wrapper)
  })

  it('trashes the whole selection in one request', async () => {
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[2].trigger('click', { shiftKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await carry(wrapper, rows(wrapper)[0].element, trashRow(wrapper))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items',
        {
          method: 'PATCH',
          body: { items: ['AAAA2345', 'BBBB2345', 'CCCC9999'], deleted: true },
        },
      ],
    ])
  })

  it('trashes the whole selection with the Delete key too', async () => {
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await rows(wrapper)[0].trigger('keydown', { key: 'Delete' })
    await settle(wrapper)

    expect(writes()[0][1].body.items).toEqual(['AAAA2345', 'BBBB2345'])
  })

  it('copies the whole selection into another library in one request', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await carry(wrapper, rows(wrapper)[0].element, libraryRow(wrapper, 'Whale Watchers'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items/copy',
        { method: 'POST', body: { items: ['AAAA2345', 'BBBB2345'], library: 7 } },
      ],
    ])
  })

  it('refuses to publish a selection, since the wizard asks about one work', async () => {
    /* The questions depend on the item in front of them -- which of its files
       go, what its Rights field says -- so several have no one set of answers.
       The row does not light up rather than the wizard opening on a question it
       cannot ask. */
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    const publications = wrapper
      .findAll('.library__scope-row')
      .find((entry) => entry.text().includes('My Publications'))!.element
    await carry(wrapper, rows(wrapper)[0].element, publications)

    expect(wrapper.find('.publications').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('says how many are picked out instead of one item’s fields', async () => {
    withLibrary()
    const wrapper = await open()

    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    expect(wrapper.get('.selection__count').text()).toBe('2 items selected')
    expect(wrapper.find('.detail__title').exists()).toBe(false)
  })

  it('offers the same errands there as the detail pane does for one', async () => {
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    const trash = wrapper
      .findAll('.selection__tools .icon-button')
      .find((e) => e.attributes('aria-label') === 'Move to trash')!
    await trash.trigger('click')
    await settle(wrapper)

    expect(writes()[0][1].body.items).toEqual(['AAAA2345', 'BBBB2345'])
  })

  it('counts them rather than naming them when Delete asks in the trash', async () => {
    contents = [
      { ...ITEM, data: { ...ITEM.data, deleted: 1 } },
      { ...SECOND, data: { ...SECOND.data, deleted: 1 } },
    ]
    withLibrary()
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text().includes('Trash'))!.trigger('click')
    await settle(wrapper)
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)
    requestMock.mockClear()

    await rows(wrapper)[0].trigger('keydown', { key: 'Delete' })
    await wrapper.vm.$nextTick()
    expect(wrapper.get('.confirm').text()).toContain('Delete 2 items for good?')

    await wrapper.findAll('.confirm button')[1].trigger('click')
    await settle(wrapper)

    expect(writes()).toEqual([
      ['/web/libraries/1/items?itemKey=AAAA2345%2CBBBB2345', { method: 'DELETE' }],
    ])
  })

  it('picks rows out by checkbox once Select is on', async () => {
    /* The way in for a finger, which has no modifier keys, and for a keyboard,
       which cannot press a row with one held. */
    withLibrary()
    const wrapper = await open()

    expect(wrapper.find('.library__cell--check').exists()).toBe(false)
    await tool(wrapper, 'Select')

    const boxes = wrapper.findAll('.library__cell--check input')
    // One for the heading line, and one for each row.
    expect(boxes).toHaveLength(4)
    await boxes[1].setValue(true)
    await boxes[3].setValue(true)
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345', 'CCCC9999'])
  })

  it('says that Select is on, which is all a glyph has to say it with', async () => {
    /* The mode has to be switched off again, and a control drawn as a picture
       has no room for a second word to say so. */
    withLibrary()
    const wrapper = await open()
    const glyph = () => wrapper.findAll('.library__tool')[0]

    expect(glyph().attributes('aria-pressed')).toBe('false')

    await tool(wrapper, 'Select')

    expect(glyph().attributes('aria-pressed')).toBe('true')
    expect(glyph().attributes('aria-label')).toBe('Done selecting')
    expect(glyph().classes()).toContain('icon-button--on')
  })

  it('takes the whole page from the box on the heading line', async () => {
    withLibrary()
    const wrapper = await open()
    await tool(wrapper, 'Select')

    await wrapper.findAll('.library__cell--check input')[0].setValue(true)
    await settle(wrapper)

    expect(picked(wrapper)).toHaveLength(3)
  })

  it('takes the whole page from Ctrl-A as well', async () => {
    withLibrary()
    const wrapper = await open()

    await wrapper.get('.library__items').trigger('keydown', { key: 'a', ctrlKey: true })
    await settle(wrapper)

    expect(picked(wrapper)).toHaveLength(3)
  })

  it('forgets rows that have left the list', async () => {
    /* Asserted on the count the pane shows rather than on the store: a count
       including items nothing on screen holds is a count the reader cannot
       check, and that is the thing that must not happen. */
    contents = [ITEM, SECOND, THIRD, { ...THIRD, key: 'DDDD9999', data: { ...THIRD.data } }]
    withLibrary()
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[3].trigger('click', { shiftKey: true })
    await settle(wrapper)
    expect(wrapper.get('.selection__count').text()).toBe('4 items selected')

    // Two of the four are gone from the list the next read answers with.
    contents = [ITEM, SECOND]
    await carry(wrapper, rows(wrapper)[0].element, trashRow(wrapper))

    expect(wrapper.get('.selection__count').text()).toBe('2 items selected')
    expect(useLibraryStore().selection).toEqual(['AAAA2345', 'BBBB2345'])
  })

  it('lets go of the selection when the sidebar moves elsewhere', async () => {
    withLibrary([COLLECTION])
    const wrapper = await open()
    await rows(wrapper)[0].trigger('click')
    await rows(wrapper)[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    await wrapper.findAll('.tree__name')[0].trigger('click')
    await settle(wrapper)

    expect(useLibraryStore().selectionKeys).toEqual([])
  })
})

/**
 * Carrying a collection rather than an item.
 *
 * The same gesture and the same rows, so the sidebar means one thing: what you
 * drop onto a collection goes inside it. What differs is what a drop cannot
 * do — a collection cannot go inside itself or anything under it, and it
 * cannot cross into another library, which would be a copy of everything filed
 * in it.
 */
describe('carrying a collection', () => {
  const DEEP = {
    key: 'FFFF2345',
    version: 1,
    data: { key: 'FFFF2345', name: 'Fins', parentCollection: 'DDDD2345' },
    meta: { numCollections: 0, numItems: 0 },
  }

  function withCollections(collections: unknown[], write?: () => Promise<unknown>) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') {
        return write ? write() : Promise.resolve(COLLECTION)
      }
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  function fire(element: EventTarget, type: string, options: PointerEventInit = {}): void {
    element.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        pointerType: 'mouse',
        clientX: 10,
        clientY: 10,
        ...options,
      }),
    )
  }

  async function carry(
    wrapper: ReturnType<typeof mount>,
    from: Element,
    target: Element | null,
  ) {
    document.elementFromPoint = () => target
    fire(from, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    await settle(wrapper)
  }

  function name(wrapper: ReturnType<typeof mount>, label: string) {
    const found = wrapper.findAll('.tree__name').find((entry) => entry.text().includes(label))
    if (!found) throw new Error(`No collection row for ${label}`)
    return found.element
  }

  function row(wrapper: ReturnType<typeof mount>, label: string) {
    const found = wrapper.findAll('.tree__row').find((entry) => entry.text().includes(label))
    if (!found) throw new Error(`No collection row for ${label}`)
    return found.element
  }

  function libraryRow(wrapper: ReturnType<typeof mount>, label: string) {
    const found = wrapper.findAll('.library__nav-row').find((e) => e.text().includes(label))
    if (!found) throw new Error(`No library row for ${label}`)
    return found.element
  }

  function trashRow(wrapper: ReturnType<typeof mount>) {
    const found = wrapper.findAll('.library__scope-row').find((e) => e.text().includes('Trash'))
    if (!found) throw new Error('No trash row')
    return found.element
  }

  /** Open every branch, so a nested row can be aimed at. */
  async function expand(wrapper: ReturnType<typeof mount>) {
    for (let level = 0; level < 4; level += 1) {
      const shut = wrapper
        .findAll('button.tree__twisty')
        .filter((twisty) => twisty.attributes('aria-expanded') === 'false')
      if (!shut.length) return
      for (const twisty of shut) await twisty.trigger('click')
      await wrapper.vm.$nextTick()
    }
  }

  it('moves a collection inside the one it was dropped on', async () => {
    withCollections([COLLECTION, OTHER])
    const wrapper = await open()

    await carry(wrapper, name(wrapper, 'Dolphins'), row(wrapper, 'Whales'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/collections/EEEE2345',
        { method: 'PATCH', body: { parentCollection: 'CCCC2345' } },
      ],
    ])
  })

  it('brings it back to the top level on the library row', async () => {
    withCollections([COLLECTION, NESTED])
    const wrapper = await open()
    await expand(wrapper)

    await carry(wrapper, name(wrapper, 'Humpbacks'), libraryRow(wrapper, 'My Library'))

    expect(writes()).toEqual([
      [
        '/web/libraries/1/collections/DDDD2345',
        { method: 'PATCH', body: { parentCollection: null } },
      ],
    ])
  })

  it('refuses to put a collection inside itself', async () => {
    withCollections([COLLECTION, OTHER])
    const wrapper = await open()

    await carry(wrapper, name(wrapper, 'Whales'), row(wrapper, 'Whales'))

    expect(writes()).toEqual([])
  })

  it('refuses to put one inside its own descendant', async () => {
    /* The loop that takes a branch out of the tree: it still exists and
       nothing reaches it. The server refuses it too. */
    withCollections([COLLECTION, NESTED, DEEP])
    const wrapper = await open()
    await expand(wrapper)

    await carry(wrapper, name(wrapper, 'Whales'), row(wrapper, 'Fins'))

    expect(writes()).toEqual([])
  })

  it('asks before deleting one dropped on the trash', async () => {
    /* A collection carries subcollections, and a finger that landed on the
       wrong row should not be able to remove one. */
    withCollections([COLLECTION])
    const wrapper = await open()

    await carry(wrapper, name(wrapper, 'Whales'), trashRow(wrapper))

    expect(wrapper.get('.confirm').text()).toContain('Whales')
    expect(writes()).toEqual([])
  })

  it('does not carry a collection into another library', async () => {
    /* Which would be a copy of the collection and everything filed in it, on
       the far side of a gesture that can start by accident. */
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    withCollections([COLLECTION])
    const wrapper = await open()

    await carry(wrapper, name(wrapper, 'Whales'), libraryRow(wrapper, 'Whale Watchers'))

    expect(writes()).toEqual([])
  })

  it('carries nothing in a library this account may only read', async () => {
    libraries = [GROUP]
    withCollections([COLLECTION, OTHER])
    const wrapper = await open()

    await carry(wrapper, name(wrapper, 'Dolphins'), row(wrapper, 'Whales'))

    expect(writes()).toEqual([])
  })
})

describe('renaming a tag', () => {
  const TAGS = [
    { tag: 'ficton', type: 0, numItems: 2 },
    { tag: 'whales', type: 0, numItems: 1 },
  ]

  /** Answer the tag panel with `tags`, and let the rename do `write`. */
  function withTags(tags: unknown[], write?: (path: string) => Promise<unknown>, colors: { name: string; color: string }[] = []) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') {
        return write
          ? write(path)
          : Promise.resolve({ tag: 'fiction', type: 0, numItems: 2, itemsChanged: 2 })
      }
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags, colors })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  /** The pencil on the pill for `name`. */
  function pencil(wrapper: ReturnType<typeof mount>, name: string) {
    return wrapper.get(`[aria-label="Rename “${name}”"]`)
  }

  /** The calls that changed something. */
  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  it('orders global tags by color position, emoji and locale without reordering the API data', async () => {
    const names = ['apple', 'a colored', 'éclair', 'reading 📚 z', 'Zebra', 'z urgent', 'reading 📚 a']
    const tags = names.map((tag, index) => ({ tag, type: 0, numItems: index + 1 }))
    withTags(tags, undefined, [
      { name: 'z urgent', color: '#FF6666' },
      { name: 'a colored', color: '#5FB236' },
    ])
    const wrapper = await open()
    const shown = () => wrapper.findAll('.library__tag').map((pill) => pill.attributes('data-tag-name'))

    expect(shown()).toEqual(['z urgent', 'a colored', 'reading 📚 a', 'reading 📚 z', 'apple', 'éclair', 'Zebra'])
    expect(useLibraryStore().tags.map((tag) => tag.tag)).toEqual(names)
    expect(tags.map((tag) => tag.tag)).toEqual(names)

    useLibraryStore().tagColors.reverse()
    await settle(wrapper)
    expect(shown().slice(0, 2)).toEqual(['a colored', 'z urgent'])
  })

  it('updates global tag collation when the account language changes', async () => {
    withTags(['Öland', 'Zebra', 'apple'].map((tag) => ({ tag, type: 0, numItems: 1 })))
    const wrapper = await open()
    const shown = () => wrapper.findAll('.library__tag').map((pill) => pill.attributes('data-tag-name'))
    expect(shown()).toEqual(['apple', 'Öland', 'Zebra'])

    await useLocaleStore().adopt({ language: 'sv', timeZone: null })
    await settle(wrapper)
    expect(shown()).toEqual(['apple', 'Zebra', 'Öland'])
  })

  it('offers a rename on every tag', async () => {
    withTags(TAGS)
    const wrapper = await open()

    expect(wrapper.findAll('.library__tag .tag-pill__edit')).toHaveLength(2)
  })

  it('offers nothing of the sort in a library that may only be read', async () => {
    libraries = [GROUP]
    withTags(TAGS)
    const wrapper = await open()

    expect(wrapper.findAll('.library__tag')).toHaveLength(2)
    expect(wrapper.find('.library__tag .tag-pill__edit').exists()).toBe(false)
  })

  it('opens an inline field holding the name the tag has', async () => {
    withTags(TAGS)
    const wrapper = await open()

    await pencil(wrapper, 'ficton').trigger('click')

    expect((wrapper.get('.tag-pill__input').element as HTMLInputElement).value).toBe('ficton')
    expect(writes()).toEqual([])
  })

  it('leaves an inline draft behind when the active library changes', async () => {
    withTags(TAGS)
    const wrapper = await open()
    await pencil(wrapper, 'ficton').trigger('click')
    await wrapper.get('.tag-pill__input').setValue('fiction')

    useLibraryStore().libraryId = 7
    await settle(wrapper)

    expect(wrapper.find('.tag-pill__input').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('shows item counts in the pills, retaining them during editing without a notice', async () => {
    withTags(TAGS)
    const wrapper = await open()
    expect(wrapper.findAll('.library__tag .tag-pill__count').map((count) => count.text())).toEqual(['2', '1'])

    await pencil(wrapper, 'ficton').trigger('click')

    expect(wrapper.findAll('.library__tag .tag-pill__count').map((count) => count.text())).toEqual(['2', '1'])
    expect(wrapper.find('.tag-pill__hint').exists()).toBe(false)
  })

  it('sends the name that was typed', async () => {
    withTags(TAGS)
    const wrapper = await open()
    await pencil(wrapper, 'ficton').trigger('click')

    await wrapper.get('.tag-pill__input').setValue('fiction')
    await wrapper.get('.tag-pill__input').trigger('keydown', { key: 'Enter' })
    await settle(wrapper)

    expect(writes()).toEqual([
      ['/web/libraries/1/tags/ficton', { method: 'PATCH', body: { tag: 'fiction' } }],
    ])
    expect(wrapper.find('dialog, .tag-pill__input').exists()).toBe(false)
  })

  it('refuses an empty name without asking the server', async () => {
    withTags(TAGS)
    const wrapper = await open()
    await pencil(wrapper, 'ficton').trigger('click')

    await wrapper.get('.tag-pill__input').setValue('   ')
    await wrapper.get('.tag-pill__input').trigger('keydown', { key: 'Enter' })
    await settle(wrapper)

    expect(writes()).toEqual([])
    expect(wrapper.get('.tag-pill__error').text()).toContain('A tag needs a name.')
  })

  it('closes without writing when the inline edit is canceled', async () => {
    withTags(TAGS)
    const wrapper = await open()
    await pencil(wrapper, 'ficton').trigger('click')

    await wrapper.get('.tag-pill__input').trigger('keydown', { key: 'Escape' })
    await settle(wrapper)

    expect(wrapper.find('dialog, .tag-pill__input').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('reports a refusal inline, preserving the draft', async () => {
    withTags(TAGS, () => Promise.reject(new Error('You cannot change this library')))
    const wrapper = await open()
    await pencil(wrapper, 'ficton').trigger('click')

    await wrapper.get('.tag-pill__input').setValue('fiction')
    await wrapper.get('.tag-pill__input').trigger('keydown', { key: 'Enter' })
    await settle(wrapper)

    expect(wrapper.get('.tag-pill__error').text()).toContain('You cannot change this library')
    expect((wrapper.get('.tag-pill__input').element as HTMLInputElement).value).toBe('fiction')
    expect(wrapper.find('.library__state--error').exists()).toBe(false)
  })
})

/**
 * The width of the sidebar.
 *
 * A tree is as wide as whoever built it made it, so the column has to be the
 * reader's to set -- and having set it, they should not have to set it again
 * on the next visit. Everything here also has to work without a pointer,
 * which is what the arrow keys are for.
 */
describe('the sidebar width', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  /** The width the grid is currently laid out at, in pixels. */
  function width(wrapper: ReturnType<typeof mount>): number {
    const style = wrapper.get('.library').attributes('style') ?? ''
    return Number(/--sidebar-width:\s*(\d+)px/.exec(style)?.[1])
  }

  function grip(wrapper: ReturnType<typeof mount>) {
    return wrapper.get('.library__grip--sidebar')
  }

  /* Dispatched rather than triggered: the wrapper's `trigger` assigns the
     properties after constructing the event, and `clientX` is read-only. */
  function drag(wrapper: ReturnType<typeof mount>, from: number, to: number): void {
    grip(wrapper).element.dispatchEvent(
      new MouseEvent('pointerdown', { clientX: from, bubbles: true }),
    )
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: to }))
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: to }))
  }

  /** Let the pause the writing waits out expire. */
  async function stored(): Promise<string | null> {
    await new Promise((resolve) => setTimeout(resolve, 300))
    return localStorage.getItem(SIDEBAR_STORAGE_KEY)
  }

  it('starts at the default when nothing has been chosen', async () => {
    const wrapper = await open()

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT)
  })

  it('starts at the remembered width', async () => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, '320')

    const wrapper = await open()

    expect(width(wrapper)).toBe(320)
  })

  it('falls back to the default rather than failing on nonsense', async () => {
    /* A convenience must not be able to stop the library from being drawn. */
    localStorage.setItem(SIDEBAR_STORAGE_KEY, 'as wide as a barn')

    const wrapper = await open()

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT)
  })

  it('follows a drag, and remembers where it was let go', async () => {
    const wrapper = await open()

    drag(wrapper, 300, 360)
    await wrapper.vm.$nextTick()

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT + 60)
    expect(await stored()).toBe(String(SIDEBAR_DEFAULT + 60))
  })

  it('stops following once the pointer is let go', async () => {
    const wrapper = await open()

    grip(wrapper).element.dispatchEvent(
      new MouseEvent('pointerdown', { clientX: 300, bubbles: true }),
    )
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 300 }))
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 900 }))
    await wrapper.vm.$nextTick()

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT)
  })

  it('moves with the arrow keys, so a pointer is not the only way', async () => {
    const wrapper = await open()

    await grip(wrapper).trigger('keydown', { key: 'ArrowRight' })
    await grip(wrapper).trigger('keydown', { key: 'ArrowRight' })
    await grip(wrapper).trigger('keydown', { key: 'ArrowLeft' })

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT + 16)
    expect(await stored()).toBe(String(SIDEBAR_DEFAULT + 16))
  })

  it('goes no narrower than the tree can be read in, and no wider than the window', async () => {
    const wrapper = await open()

    await grip(wrapper).trigger('keydown', { key: 'Home' })
    expect(width(wrapper)).toBe(SIDEBAR_MIN)

    drag(wrapper, 300, -400)
    await wrapper.vm.$nextTick()
    expect(width(wrapper)).toBe(SIDEBAR_MIN)

    await grip(wrapper).trigger('keydown', { key: 'End' })
    expect(width(wrapper)).toBe(SIDEBAR_MAX)
  })

  it('goes back to the default on a double-click', async () => {
    localStorage.setItem(SIDEBAR_STORAGE_KEY, '400')
    const wrapper = await open()

    await grip(wrapper).trigger('dblclick')

    expect(width(wrapper)).toBe(SIDEBAR_DEFAULT)
    expect(await stored()).toBe(String(SIDEBAR_DEFAULT))
  })

  it('says what it is and where it stands, for anything that cannot see it', async () => {
    const wrapper = await open()

    expect(grip(wrapper).attributes('role')).toBe('separator')
    expect(grip(wrapper).attributes('aria-orientation')).toBe('vertical')
    expect(grip(wrapper).attributes('aria-label')).toBe('Sidebar width')
    expect(grip(wrapper).attributes('aria-valuenow')).toBe(String(SIDEBAR_DEFAULT))
    expect(grip(wrapper).attributes('aria-valuemin')).toBe(String(SIDEBAR_MIN))
    expect(grip(wrapper).attributes('aria-valuemax')).toBe(String(SIDEBAR_MAX))
  })
})

/**
 * Putting an item into My Publications, and taking it out.
 *
 * The interesting part is that the drop does not publish: it asks, the way the
 * desktop client's does, because what goes along and under what licence are
 * not things a gesture can say. What the wizard itself asks is
 * `publications-dialog.spec.ts`; what is here is the wiring — that the row
 * accepts the drop, that the answers reach the server as one request, and that
 * taking something out again asks first.
 */
describe('publishing an item', () => {
  const PUBLISHED = {
    key: 'BBBB2345',
    version: 3,
    data: { itemType: 'book', title: 'Already out there', inPublications: true },
    meta: {},
  }

  function withServer(write?: (path: string, options?: { method?: string }) => Promise<unknown>) {
    requestMock.mockImplementation(
      (path: string, options?: { method?: string; body?: unknown }) => {
        if (options?.method && options.method !== 'GET') {
          return write ? write(path, options) : Promise.resolve(contents[0])
        }
        if (path === '/web/libraries') return Promise.resolve(libraries)
        if (path.startsWith('/web/schema')) {
          return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
        }
        if (path.includes('/collections')) return Promise.resolve({ collections: [] })
        if (path.includes('/tags')) return Promise.resolve({ tags: [] })
        if (path.includes('/children')) return Promise.resolve({ items: CHILDREN })
        if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(contents[0])
        return Promise.resolve({ total: contents.length, items: contents })
      },
    )
  }

  /** What `/children` answers. A test about the checkboxes fills it. */
  let CHILDREN: unknown[] = []

  function writes() {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    )
  }

  function row(wrapper: ReturnType<typeof mount>, title = 'Structure and Interpretation') {
    const found = wrapper
      .findAll('.library__row:not(.library__row--head)')
      .find((entry) => entry.text().includes(title))
    if (!found) throw new Error(`No item row for ${title}`)
    return found
  }

  function publicationsRow(wrapper: ReturnType<typeof mount>) {
    const found = wrapper
      .findAll('.library__scope-row')
      .find((entry) => entry.text().includes('My Publications'))
    if (!found) throw new Error('No My Publications row')
    return found.element
  }

  function fire(element: EventTarget, type: string, options: PointerEventInit = {}): void {
    element.dispatchEvent(
      new PointerEvent(type, {
        bubbles: true,
        cancelable: true,
        pointerType: 'mouse',
        clientX: 10,
        clientY: 10,
        ...options,
      }),
    )
  }

  async function drag(wrapper: ReturnType<typeof mount>, target: Element | null, title?: string) {
    document.elementFromPoint = () => target
    fire(row(wrapper, title).element, 'pointerdown')
    fire(window, 'pointermove', { clientX: 200, clientY: 200 })
    await wrapper.vm.$nextTick()
    fire(window, 'pointerup', { clientX: 200, clientY: 200 })
    await settle(wrapper)
  }

  /** Tick the control whose label says `label`, wherever it is. */
  async function choose(wrapper: ReturnType<typeof mount>, label: string) {
    const found = wrapper.findAll('.dialog .check').find((entry) => entry.text().includes(label))
    if (!found) throw new Error(`No control labelled ${label}`)
    await found.get('input').setValue(true)
  }

  async function press(wrapper: ReturnType<typeof mount>, label: string) {
    const found = wrapper.findAll('button').find((entry) => entry.text() === label)
    if (!found) throw new Error(`No button called ${label}`)
    await found.trigger('click')
    await settle(wrapper)
  }

  beforeEach(() => {
    CHILDREN = []
    withServer()
  })

  it('asks before it publishes anything', async () => {
    const wrapper = await open()

    await drag(wrapper, publicationsRow(wrapper))

    expect(wrapper.find('.dialog').exists()).toBe(true)
    expect(wrapper.text()).toContain('Add to My Publications')
    expect(writes()).toEqual([])
  })

  it('sends the answers as one request', async () => {
    const wrapper = await open()
    await drag(wrapper, publicationsRow(wrapper))

    await choose(wrapper, 'I created this work')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/publications/items/AAAA2345',
        {
          method: 'PUT',
          body: { includeFiles: false, includeNotes: false, license: null, keepRights: false },
        },
      ],
    ])
  })

  it('offers the files and notes the item actually has', async () => {
    CHILDREN = [
      {
        key: 'CHILD123',
        version: 1,
        data: { itemType: 'attachment', linkMode: 'imported_file', parentItem: 'AAAA2345' },
        meta: {},
      },
    ]
    const wrapper = await open()

    await drag(wrapper, publicationsRow(wrapper))

    const boxes = wrapper.findAll('.dialog .check input')
    expect(boxes[0].attributes('disabled')).toBeUndefined()
    expect(boxes[1].attributes('disabled')).toBeDefined()
  })

  it('opens the wizard only once it knows what the item has', async () => {
    /* The checkboxes are about the item's files and notes, so a dialog that
       opens before the children have arrived offers two disabled boxes and
       enables them a moment later — a race the reader loses by ticking early,
       and the files are left behind on a page that has already moved on. */
    CHILDREN = [
      {
        key: 'CHILD123',
        version: 1,
        data: { itemType: 'note', parentItem: 'AAAA2345', note: '<p>x</p>' },
        meta: {},
      },
    ]
    let answerChildren: (value: unknown) => void = () => {}
    const held = new Promise((resolve) => {
      answerChildren = resolve
    })
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') return Promise.resolve(contents[0])
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return held.then(() => ({ items: CHILDREN }))
      if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(contents[0])
      return Promise.resolve({ total: contents.length, items: contents })
    })
    const wrapper = await open()

    await drag(wrapper, publicationsRow(wrapper))

    expect(wrapper.find('.dialog').exists()).toBe(false)

    answerChildren(null)
    await settle(wrapper)

    expect(wrapper.find('.dialog').exists()).toBe(true)
    const boxes = wrapper.findAll('.dialog .check input')
    expect(boxes[1].attributes('disabled')).toBeUndefined()
  })

  it('does not take a work that is already published', async () => {
    /* The row does not light up, which is how every other refusal is said
       here: it is easier not to offer than to explain afterwards. */
    contents = [PUBLISHED]
    const wrapper = await open()

    await drag(wrapper, publicationsRow(wrapper), 'Already out there')

    expect(wrapper.find('.dialog').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('does not take a work out of the trash, which the published list hides', async () => {
    contents = [
      {
        key: 'CCCC2345',
        version: 2,
        data: { itemType: 'book', title: 'Thrown away', deleted: 1 },
        meta: {},
      },
    ]
    const wrapper = await open()

    await drag(wrapper, publicationsRow(wrapper), 'Thrown away')

    expect(wrapper.find('.dialog').exists()).toBe(false)
    expect(writes()).toEqual([])
  })

  it('asks before taking one out again, and says what stays behind', async () => {
    contents = [PUBLISHED]
    const wrapper = await open()
    await wrapper.findAll('.library__scope').find((e) => e.text() === 'My Publications')!.trigger('click')
    await settle(wrapper)

    await row(wrapper, 'Already out there').trigger('keydown', { key: 'Delete' })
    await settle(wrapper)

    expect(wrapper.get('.confirm').text()).toContain(
      'Remove “Already out there” from My Publications?',
    )
    expect(wrapper.get('.confirm').text()).toContain('stays in your library')
    expect(writes()).toEqual([])

    await press(wrapper, 'Remove')

    expect(writes()).toEqual([
      ['/web/libraries/1/publications/items/BBBB2345', { method: 'DELETE' }],
    ])
  })

  it('offers to change the rights, which is how a licence is corrected', async () => {
    /* The wizard sets a licence once and the desktop client's own wizard will
       not run twice on the same item, so this is the way back to it — the same
       way the client offers, which is the Rights field itself. */
    contents = [
      {
        key: 'AAAA2345',
        version: 4,
        data: {
          itemType: 'book',
          title: 'Structure and Interpretation',
          inPublications: true,
          rights: 'All rights reserved',
        },
        meta: {},
      },
    ]
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)

    await wrapper.get('button[aria-label="Change the rights"]').trigger('click')
    await settle(wrapper)

    expect(wrapper.find('dialog.dialog').exists()).toBe(true)
    await wrapper.get('.dialog select').setValue('cc-by')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)

    expect(writes()).toEqual([
      [
        '/web/libraries/1/items/AAAA2345',
        {
          method: 'PATCH',
          body: {
            fields: { rights: 'Creative Commons Attribution 4.0 International License' },
            version: 4,
          },
        },
      ],
    ])
  })

  it('does not write over rights somebody else set while the dialog was open', async () => {
    const work = (version: number, rights: string) => ({
      key: 'AAAA2345',
      version,
      data: { itemType: 'book', title: 'Structure and Interpretation', rights },
      meta: {},
    })
    contents = [work(4, 'All rights reserved')]
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)
    await wrapper.get('button[aria-label="Change the rights"]').trigger('click')
    await settle(wrapper)
    // A colleague saves, and the live feed brings it to the page.
    const theirs = work(9, 'Ask the publisher')
    const usual = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string, options?: { method?: string; body?: { version: number } }) => {
      if (options?.method === 'PATCH') {
        usual(path, options)
        return options.body!.version < 9
          ? Promise.reject(new ApiError('Item has been modified', 412))
          : Promise.resolve(theirs)
      }
      return path.endsWith('/items/AAAA2345') ? Promise.resolve(theirs) : usual(path, options)
    })
    useLibraryStore().selected = theirs as never
    await settle(wrapper)

    await wrapper.get('.dialog select').setValue('cc-by')
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)
    await settle(wrapper)

    const versions = () => requestMock.mock.calls
      .filter(([, options]) => options?.method === 'PATCH')
      .map(([, options]) => options.body.version)
    expect(versions()).toEqual([4])
    expect(wrapper.get('.dialog').text()).toContain('Changed elsewhere while you were editing.')

    // Told so, and saving all the same.
    await wrapper.get('.dialog__body').trigger('submit')
    await settle(wrapper)
    expect(versions()).toEqual([4, 9])
    expect(wrapper.find('.dialog').exists()).toBe(false)
  })

  it('puts the rights dialog away when another library is opened', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)
    await wrapper.get('.info__offer').trigger('click')
    await settle(wrapper)
    expect(wrapper.find('dialog.dialog').exists()).toBe(true)

    await useLibraryStore().openLibrary(GROUP.id)
    await settle(wrapper)

    expect(wrapper.find('dialog.dialog').exists()).toBe(false)
  })

  it('offers to fill the rights of an item that states none', async () => {
    const wrapper = await open()
    await row(wrapper).trigger('click')
    await settle(wrapper)

    const offer = wrapper.get('.info__offer')
    expect(offer.text()).toBe('Not stated — say what it is')

    await offer.trigger('click')
    await settle(wrapper)

    expect(wrapper.find('dialog.dialog').exists()).toBe(true)
  })

  it('offers the same two errands in the detail pane, for readers who do not drag', async () => {
    const wrapper = await open()

    await row(wrapper).trigger('click')
    await settle(wrapper)

    const tools = itemTools(wrapper)
    expect(tools).toContain('Add to My Publications…')
  })

  it('offers to take a published one out from the detail pane', async () => {
    contents = [PUBLISHED]
    const wrapper = await open()

    await row(wrapper, 'Already out there').trigger('click')
    await settle(wrapper)

    const tools = itemTools(wrapper)
    expect(tools).toContain('Remove from My Publications')
  })

  it('offers none of it in a group, which has no My Publications', async () => {
    libraries = [PERSONAL, { ...GROUP, writable: true }]
    const wrapper = await open()
    await wrapper.findAll('.library__library').find((e) => e.text().includes('Whale'))!.trigger('click')
    await settle(wrapper)

    await row(wrapper).trigger('click')
    await settle(wrapper)

    const tools = itemTools(wrapper)
    expect(tools).not.toContain('Add to My Publications…')
    expect(wrapper.text()).not.toContain('My Publications')
  })
})

/**
 * Writing items out as a file.
 *
 * The desktop client has three gestures for this — Export Library…, Export
 * Collection… and Export Items… — and the interface has the same three: the
 * list's header for what is on screen, and the two right-hand panes for what
 * has been picked out. What is checked is which of them is offered when, and
 * that the link the dialog hands over asks for those items and no others.
 */
describe('exporting', () => {
  const NOTE = {
    key: 'NNNN2345',
    version: 1,
    data: { itemType: 'note', note: '<p>A thought</p>' },
    meta: {},
  }

  async function openExport(wrapper: ReturnType<typeof mount>, from = '.library__tool') {
    await press(wrapper, from, 'Export…')
  }

  function link(wrapper: ReturnType<typeof mount>): string {
    return wrapper.get('.dialog__download').attributes('href') ?? ''
  }

  /** What the dialog says it can export, in the order it offers them. */
  function choices(wrapper: ReturnType<typeof mount>): string[] {
    const radios = wrapper.findAll('.dialog .check')
    return radios.length ? radios.map((entry) => entry.text()) : [wrapper.get('.dialog__what').text()]
  }

  it('offers the whole view from the header', async () => {
    const wrapper = await open()

    await openExport(wrapper)

    expect(wrapper.get('.dialog__what').text()).toBe('My Library')
    expect(link(wrapper)).toContain('/web/libraries/1/items/export?')
    expect(link(wrapper)).toContain('name=My+Library')
    expect(link(wrapper)).not.toContain('itemKey')
  })

  it('offers the rows picked out first, and the library behind them', async () => {
    /* Rows picked out are a decision somebody has just made; an export that
       went on writing the whole library would be answering another question.
       The way back out to all of it is one radio button, not a trip back to
       clear the selection. */
    contents = [ITEM, { ...ITEM, key: 'BBBB2345', data: { ...ITEM.data, title: 'Another' } }]
    const wrapper = await open()
    const rows = wrapper.findAll('.library__row:not(.library__row--head)')
    await rows[0].trigger('click')
    await rows[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    await openExport(wrapper)

    expect(choices(wrapper)).toEqual(['2 items selected', 'My Library'])
    expect(link(wrapper)).toContain('itemKey=AAAA2345%2CBBBB2345')
  })

  it('exports all of it once the wider answer is chosen', async () => {
    contents = [ITEM, { ...ITEM, key: 'BBBB2345', data: { ...ITEM.data, title: 'Another' } }]
    const wrapper = await open()
    await wrapper.findAll('.library__row:not(.library__row--head)')[0].trigger('click')
    await settle(wrapper)
    await openExport(wrapper)

    await wrapper.findAll('input[type="radio"]')[1].setValue(true)

    expect(link(wrapper)).not.toContain('itemKey')
    expect(link(wrapper)).toContain('name=My+Library')
  })

  it('names the collection when the sidebar has one open', async () => {
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections: [COLLECTION] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: contents.length, items: contents })
    })
    const wrapper = await open()

    await wrapper.findAll('.tree__label').find((e) => e.text() === 'Whales')!.trigger('click')
    await settle(wrapper)
    await openExport(wrapper)

    /* A collection is narrower than the library, so both are offered -- and
       the collection, which is what is on screen, comes first. */
    expect(choices(wrapper)).toEqual(['Whales', 'My Library'])
    expect(link(wrapper)).toContain('collection=CCCC2345')
    expect(link(wrapper)).toContain('name=Whales')

    await wrapper.findAll('input[type="radio"]')[1].setValue(true)

    expect(link(wrapper)).not.toContain('collection=')
  })

  it('is not offered over a list with nothing in it', async () => {
    /* The client greys its own menu item out for the same reason: a file with
       no entries in it is not what anybody pressed the button for. */
    contents = []

    const wrapper = await open()

    expect(tools(wrapper)).not.toContain('Export…')
  })

  it('is not offered over a list holding nothing but notes', async () => {
    contents = [NOTE]

    const wrapper = await open()

    expect(tools(wrapper)).not.toContain('Export…')
  })

  it('writes out the one item the detail pane is describing', async () => {
    const wrapper = await open()
    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await settle(wrapper)

    await openExport(wrapper, '.detail__tools .icon-button')

    /* One item, and so no question: a radio offering the whole library beside
       a single work is a question nobody standing in front of one is asking. */
    expect(wrapper.get('.dialog__what').text()).toBe('Structure and Interpretation')
    expect(wrapper.findAll('input[type="radio"]')).toHaveLength(0)
    expect(link(wrapper)).toContain('itemKey=AAAA2345')
  })

  it('offers nothing to write out for a note, which has no entry', async () => {
    contents = [ITEM, NOTE]
    const wrapper = await open()

    await wrapper.findAll('.library__row:not(.library__row--head)')[1].trigger('click')
    await settle(wrapper)

    expect(itemTools(wrapper)).not.toContain('Export…')
  })

  it('offers it in a library this account may only read', async () => {
    /* Exporting is a read. Everything else in these panes is a write, and a
       group that reserves editing for its administrators hides those. */
    libraries = [PERSONAL, GROUP]
    const wrapper = await open()
    await wrapper.findAll('.library__library').find((e) => e.text().includes('Whale'))!.trigger('click')
    await settle(wrapper)
    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await settle(wrapper)

    const tools = itemTools(wrapper)
    expect(tools).toEqual(['Export…'])
  })

  it('writes out the rows picked out, and only those', async () => {
    contents = [ITEM, NOTE, { ...ITEM, key: 'BBBB2345', data: { ...ITEM.data, title: 'Another' } }]
    const wrapper = await open()
    const rows = wrapper.findAll('.library__row:not(.library__row--head)')
    await rows[0].trigger('click')
    await rows[2].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    await openExport(wrapper, '.selection__tools .icon-button')

    expect(choices(wrapper)).toEqual(['2 items selected', 'My Library'])
    expect(link(wrapper)).toContain('itemKey=AAAA2345%2CBBBB2345')
    expect(link(wrapper)).toContain('name=Exported+Items')
  })

  it('leaves the notes out of a selection that also holds a work', async () => {
    contents = [ITEM, NOTE]
    const wrapper = await open()
    const rows = wrapper.findAll('.library__row:not(.library__row--head)')
    await rows[0].trigger('click')
    await rows[1].trigger('click', { ctrlKey: true })
    await settle(wrapper)

    await openExport(wrapper, '.selection__tools .icon-button')

    expect(link(wrapper)).toContain('itemKey=AAAA2345')
    expect(link(wrapper)).not.toContain('NNNN2345')
  })
})

describe('drawing the list again', () => {
  it('leaves the rows alone when only a pane width changes', async () => {
    /* A splitter drag re-renders the view on every frame. The rows do not
       depend on the width, and at five hundred of them drawing each again was
       most of the frame. */
    let reads = 0
    contents = [
      {
        ...ITEM,
        meta: {
          get creatorSummary() {
            reads += 1
            return 'Abelson and Sussman'
          },
        },
      },
    ]
    const wrapper = await open()
    const drawn = reads
    expect(drawn).toBeGreaterThan(0)

    wrapper
      .get('.library__grip--sidebar')
      .element.dispatchEvent(new MouseEvent('pointerdown', { clientX: 300, bubbles: true }))
    window.dispatchEvent(new MouseEvent('pointermove', { clientX: 340 }))
    window.dispatchEvent(new MouseEvent('pointerup', { clientX: 340 }))
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.library').attributes('style')).toMatch(/--sidebar-width/)
    expect(reads).toBe(drawn)
  })
})

describe('the keyboard in the item list', () => {
  const SECOND = { key: 'BBBB2345', version: 1, data: { itemType: 'book', title: 'The Dispossessed' }, meta: {} }
  const THIRD = { key: 'CCCC9999', version: 1, data: { itemType: 'book', title: 'On whales' }, meta: {} }

  beforeEach(() => {
    contents = [ITEM, SECOND, THIRD]
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(contents[0])
      return Promise.resolve({ total: contents.length, items: contents })
    })
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  async function opened() {
    const wrapper = mount(LibraryView, { attachTo: document.body })
    await settle(wrapper)
    return wrapper
  }

  function rows(wrapper: ReturnType<typeof mount>) {
    return wrapper.findAll('.library__row:not(.library__row--head)')
  }

  async function key(wrapper: ReturnType<typeof mount>, name: string, options: KeyboardEventInit = {}) {
    const focused = document.activeElement as HTMLElement
    focused.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true, ...options }))
    await settle(wrapper)
  }

  function focusedTitle(): string {
    return (document.activeElement as HTMLElement).textContent?.trim() ?? ''
  }

  it('is one stop for Tab, at the first row until another is moved to', async () => {
    const wrapper = await opened()

    expect(rows(wrapper).map((row) => row.attributes('tabindex'))).toEqual(['0', '-1', '-1'])
  })

  it('moves the selection with the arrows, and the pane follows', async () => {
    const wrapper = await opened()
    ;(rows(wrapper)[0].element as HTMLElement).focus()

    await key(wrapper, 'ArrowDown')

    expect(focusedTitle()).toContain('The Dispossessed')
    expect(useLibraryStore().selectionKeys).toEqual(['BBBB2345'])
    expect(useLibraryStore().selected?.key).toBe('BBBB2345')
    expect(rows(wrapper).map((row) => row.attributes('tabindex'))).toEqual(['-1', '0', '-1'])

    await key(wrapper, 'ArrowUp')
    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345'])
  })

  it('goes to either end with Home and End, and stops there', async () => {
    const wrapper = await opened()
    ;(rows(wrapper)[0].element as HTMLElement).focus()

    await key(wrapper, 'End')
    expect(focusedTitle()).toContain('On whales')
    await key(wrapper, 'ArrowDown')
    expect(focusedTitle()).toContain('On whales')
    await key(wrapper, 'Home')
    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345'])
  })

  it('extends the selection with Shift, from where it started', async () => {
    const wrapper = await opened()
    await rows(wrapper)[0].trigger('click')
    ;(rows(wrapper)[0].element as HTMLElement).focus()

    await key(wrapper, 'ArrowDown', { shiftKey: true })
    await key(wrapper, 'ArrowDown', { shiftKey: true })

    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345', 'BBBB2345', 'CCCC9999'])
  })

  it('moves without selecting with Ctrl, and picks a row out with Ctrl+Space', async () => {
    const wrapper = await opened()
    await rows(wrapper)[0].trigger('click')
    ;(rows(wrapper)[0].element as HTMLElement).focus()

    await key(wrapper, 'ArrowDown', { ctrlKey: true })
    await key(wrapper, 'ArrowDown', { ctrlKey: true })
    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345'])

    await key(wrapper, ' ', { ctrlKey: true })
    expect(useLibraryStore().selectionKeys).toEqual(['AAAA2345', 'CCCC9999'])
  })

  it('reads the next page when moving past the last row fetched', async () => {
    const store = useLibraryStore()
    const wrapper = await opened()
    ;(rows(wrapper)[2].element as HTMLElement).focus()
    const more = vi.spyOn(store, 'loadMore').mockResolvedValue()
    store.total = 10

    await key(wrapper, 'ArrowDown')

    expect(more).toHaveBeenCalledOnce()
  })

  it('opens the item and moves into its pane with Enter', async () => {
    const wrapper = await opened()
    ;(rows(wrapper)[1].element as HTMLElement).focus()

    await key(wrapper, 'Enter')

    expect(useLibraryStore().selected?.key).toBe('BBBB2345')
    expect(document.activeElement?.classList.contains('detail__title')).toBe(true)
  })

  it('shows the shortcuts on ?, and not while a field is being typed in', async () => {
    const wrapper = await opened()
    ;(rows(wrapper)[0].element as HTMLElement).focus()

    await key(wrapper, '?')
    expect(wrapper.find('.shortcuts').exists()).toBe(true)
    await wrapper.findAll('.dialog button').find((button) => button.text() === 'Close')!.trigger('click')
    expect(wrapper.find('.shortcuts').exists()).toBe(false)

    const field = await search(wrapper)
    ;(field.element as HTMLElement).focus()
    await key(wrapper, '?')
    expect(wrapper.find('.shortcuts').exists()).toBe(false)
  })
})

describe('a note or attachment under an item', () => {
  const NOTE = {
    key: 'NNNN2345',
    version: 1,
    data: { itemType: 'note', note: '<p>A passing thought</p>', parentItem: 'AAAA2345' },
    meta: {},
  }
  const ATTACHMENT = {
    key: 'FFFF2345',
    version: 1,
    data: {
      itemType: 'attachment',
      linkMode: 'imported_file',
      title: 'Full Text PDF',
      filename: 'sicp.pdf',
      parentItem: 'AAAA2345',
    },
    meta: {},
  }

  function withChildren(children: unknown[]) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method && options.method !== 'GET') return Promise.resolve({ items: [] })
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path.startsWith('/web/schema')) {
        return Promise.resolve({ itemTypes: {}, fields: {}, creatorTypes: {} })
      }
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/AAAA2345/children')) return Promise.resolve({ items: children })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (/\/items\/[A-Z0-9]+$/.test(path)) return Promise.resolve(ITEM)
      return Promise.resolve({ total: contents.length, items: contents })
    })
  }

  it.each([['note', NOTE], ['attachment', ATTACHMENT]])(
    'returns from %s details to the parent, then closes the parent normally',
    async (_, child) => {
      withChildren([child])
      const wrapper = await open()
      await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
      await settle(wrapper)
      await wrapper.get('.detail__child').trigger('click')
      await settle(wrapper)
      expect(useLibraryStore().selected?.key).toBe(child.key)

      await wrapper.get('.detail__back').trigger('click')
      await settle(wrapper)
      expect(useLibraryStore().selected?.key).toBe(ITEM.key)
      expect(wrapper.get('.detail__title').text()).toBe('Structure and Interpretation')

      await wrapper.get('.detail__close').trigger('click')
      await settle(wrapper)
      expect(wrapper.find('.library__detail').exists()).toBe(false)
    },
  )

  it('does not return to an earlier parent after selecting a different row', async () => {
    withChildren([NOTE])
    const wrapper = await open()
    await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
    await settle(wrapper)
    await wrapper.get('.detail__child').trigger('click')
    await settle(wrapper)
    await useLibraryStore().select(ITEM)
    await settle(wrapper)
    await wrapper.get('.detail__close').trigger('click')
    await settle(wrapper)
    expect(wrapper.find('.library__detail').exists()).toBe(false)
  })

  it.each([['note', NOTE], ['attachment', ATTACHMENT]])(
    'returns to the parent after trashing a %s when refresh no longer includes the parents page',
    async (_, child) => {
      withChildren([child])
      const wrapper = await open()
      await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
      await settle(wrapper)
      await wrapper.get('.detail__child').trigger('click')
      await settle(wrapper)
      // A write refreshes the first page. The parent may have been reached
      // through Show more, beyond that page, before its child was opened.
      contents = []

      await itemTool(wrapper, 'Move to trash')
      await settle(wrapper)

      expect(useLibraryStore().selected?.key).toBe(ITEM.key)
      expect(wrapper.get('.detail__title').text()).toBe('Structure and Interpretation')
    },
  )

  it.each(['scope', 'collection'])(
    'does not reopen a trashed childs parent after changing the %s while the write is pending',
    async (navigation) => {
      withChildren([NOTE])
      const wrapper = await open()
      await wrapper.get('.library__row:not(.library__row--head)').trigger('click')
      await settle(wrapper)
      await wrapper.get('.detail__child').trigger('click')
      await settle(wrapper)
      let finish!: (answer: unknown) => void
      const held = new Promise((resolve) => { finish = resolve })
      const answer = requestMock.getMockImplementation()!
      requestMock.mockImplementation((path, options) => options?.method === 'PATCH'
        ? held : answer(path, options))

      await itemTool(wrapper, 'Move to trash')
      await settle(wrapper)
      contents = []
      const library = useLibraryStore()
      if (navigation === 'scope') await library.selectScope('trash')
      else await library.selectCollection(COLLECTION.key)
      finish({ items: [] })
      await settle(wrapper)

      expect(library.selected).toBeNull()
      expect(wrapper.find('.library__detail').exists()).toBe(false)
    },
  )

  /* Opened from its parent's pane, it is no row of the list, so neither a drag
     nor the selection reaches it: the pane is the one way to throw it away.
     Afterwards the pane goes back to the parent it was opened from, rather than
     closing on the reader. */
  it.each([
    ['A note', NOTE],
    ['An attachment', ATTACHMENT],
  ])('%s is moved to the trash from its pane, and the parent is shown again', async (_, child) => {
    withChildren([child])
    const wrapper = await open()
    await wrapper.findAll('.library__row:not(.library__row--head)')[0]!.trigger('click')
    await settle(wrapper)
    await wrapper.get('.detail__child').trigger('click')
    await settle(wrapper)
    requestMock.mockClear()

    await itemTool(wrapper, 'Move to trash')
    await settle(wrapper)

    expect(
      requestMock.mock.calls.filter(([, options]) => options?.method === 'PATCH'),
    ).toEqual([
      ['/web/libraries/1/items', { method: 'PATCH', body: { items: [child.key], deleted: true } }],
    ])
    expect(wrapper.get('.detail__title').text()).toBe('Structure and Interpretation')
  })
})
