import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'

import { EditConflict, useLibraryStore } from './library'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

const LIBRARIES = [
  {
    id: 1,
    type: 'user',
    ownerId: 1,
    name: 'Ada',
    version: 4,
    prefix: '/users/1',
    writable: true,
    permission: 'inherit',
  },
  {
    id: 2,
    type: 'group',
    ownerId: 100,
    name: 'Analytical Engine',
    version: 9,
    prefix: '/groups/100',
    writable: false,
    permission: 'inherit',
  },
]

function item(key: string, title: string) {
  return { key, version: 1, data: { itemType: 'book', title }, meta: {} }
}

function collection(key: string, name: string, parent: string | false = false) {
  return {
    key,
    version: 1,
    data: { key, name, parentCollection: parent },
    meta: { numCollections: 0, numItems: 0 },
  }
}

/** Answer each endpoint with something plausible, recording what was asked. */
function respond(overrides: Record<string, unknown> = {}) {
  requestMock.mockImplementation((path: string) => {
    for (const [fragment, payload] of Object.entries(overrides)) {
      if (path.includes(fragment)) return Promise.resolve(payload)
    }
    if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
    if (path.includes('/collections')) return Promise.resolve({ collections: [] })
    if (path.includes('/tags')) return Promise.resolve({ tags: [] })
    if (path.includes('/children')) return Promise.resolve({ items: [] })
    return Promise.resolve({ total: 0, items: [] })
  })
}

/** The item-listing URLs the store asked for, in order. */
function itemRequests(): string[] {
  return requestMock.mock.calls
    .map(([path]) => path as string)
    .filter((path) => path.includes('/items?'))
}

beforeEach(() => {
  setActivePinia(createPinia())
  requestMock.mockReset()
  respond()
})

describe('opening a library', () => {
  it('clears rows and counts before the next library answers', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()
    store.items = [item('AAAA2345', 'Old first'), item('BBBB2345', 'Old second')]
    store.total = 2
    store.duplicateGroups = [['AAAA2345', 'BBBB2345']]
    let answer!: (payload: unknown) => void
    const response = new Promise((resolve) => { answer = resolve })
    respond({ '/libraries/2/items?': response })
    const opening = store.openLibrary(2)
    try {
      expect(store.loading).toBe(true)
      expect(store.items).toEqual([])
      expect(store.total).toBe(0)
      expect(store.duplicateGroups).toEqual([])
    } finally {
      answer({ total: 1, items: [item('CCCC2345', 'New library')] })
      await opening
    }
    expect(store.items.map((row) => row.key)).toEqual(['CCCC2345'])
    expect(store.total).toBe(1)
  })

  it('opens the first one it is given', async () => {
    const store = useLibraryStore()

    await store.loadLibraries()

    expect(store.libraryId).toBe(1)
    expect(store.library?.name).toBe('Ada')
  })

  it('asks for the top level, which is what the client shows', async () => {
    const store = useLibraryStore()

    await store.loadLibraries()

    expect(itemRequests()[0]).toContain('scope=top')
  })

  it('discards the previous library when switching', async () => {
    /* A collection key belongs to one library. Carrying it across would filter
       the new library by a collection it does not have. */
    respond({ '/collections': { collections: [collection('CCCC2345', 'Papers')] } })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')
    await store.toggleTag('toread')

    await store.openLibrary(2)

    expect(store.collectionKey).toBeNull()
    expect(store.selectedTags).toEqual([])
    expect(store.scope).toBe('top')
  })
})

describe('file addresses', () => {
  it('keep a key from note markup inside its own path segment', () => {
    const library = useLibraryStore()
    library.libraryId = 1

    expect(library.fileUrl('../../../account/keys?x=')).toBe(
      '/web/libraries/1/items/..%2F..%2F..%2Faccount%2Fkeys%3Fx%3D/file',
    )
  })
})

describe('the collection tree', () => {
  it('nests children under their parent', async () => {
    respond({
      '/collections': {
        collections: [
          collection('PPPP2345', 'Papers'),
          collection('CCCC2345', 'Drafts', 'PPPP2345'),
        ],
      },
    })
    const store = useLibraryStore()

    await store.loadLibraries()

    expect(store.collections).toHaveLength(1)
    expect(store.collections[0].children[0].data.name).toBe('Drafts')
  })

  it('keeps a collection whose parent is missing at the top level', async () => {
    /* Otherwise it would be in the tree but drawn nowhere, and the items in it
       unreachable. */
    respond({
      '/collections': { collections: [collection('CCCC2345', 'Orphan', 'GONE2345')] },
    })
    const store = useLibraryStore()

    await store.loadLibraries()

    expect(store.collections.map((node) => node.data.name)).toEqual(['Orphan'])
  })

  it('names the selected collection for the heading', async () => {
    respond({ '/collections': { collections: [collection('CCCC2345', 'Papers')] } })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.selectCollection('CCCC2345')

    expect(store.collectionName).toBe('Papers')
  })
})

describe('filtering', () => {
  it('passes a collection, tags and a search to the server', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.selectCollection('CCCC2345')
    await store.toggleTag('toread')
    await store.setSearch('whales')

    const last = itemRequests().at(-1) ?? ''
    expect(last).toContain('collection=CCCC2345')
    expect(last).toContain('tag=toread')
    expect(last).toContain('q=whales')
  })

  it('turns a tag off again', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.toggleTag('toread')
    await store.toggleTag('toread')

    expect(store.selectedTags).toEqual([])
    expect(itemRequests().at(-1)).not.toContain('tag=')
  })

  it('goes back to the first page whenever the filter changes', async () => {
    /* Page four of the old query is not page four of the new one, and asking
       for it shows an empty list for a search that has results. */
    respond({ '/items?': { total: 100, items: [item('AAAA2345', 'One')] } })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.loadMore()

    await store.setSearch('whales')

    expect(itemRequests().at(-1)).toContain('start=0')
  })

  it('selects the trash as its own view', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.selectScope('trash')

    expect(itemRequests().at(-1)).toContain('scope=trash')
  })

  it('clears the collection when a scope is chosen', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')

    await store.selectScope('all')

    expect(store.collectionKey).toBeNull()
    expect(itemRequests().at(-1)).not.toContain('collection=')
  })
})

describe('sorting', () => {
  it('reverses a column that is already the sort', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.sortBy('title')
    expect(store.direction).toBe('asc')

    await store.sortBy('title')
    expect(store.direction).toBe('desc')
  })

  it('starts a date column at the newest', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.sortBy('date')

    expect(store.sort).toBe('date')
    expect(store.direction).toBe('desc')
  })
})

describe('paging', () => {
  it('appends the next page rather than replacing the list', async () => {
    respond({ '/items?': { total: 4, items: [item('AAAA2345', 'One')] } })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.loadMore()

    expect(store.items).toHaveLength(2)
    expect(itemRequests().at(-1)).toContain('start=1')
  })

  it('offers more until every row has been fetched, however many pages that takes', async () => {
    /* A page of one, three rows in all: after the second page one is left. */
    respond({ '/items?': { total: 3, items: [item('AAAA2345', 'One')] } })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.loadMore()

    expect(store.items).toHaveLength(2)
    expect(store.hasMore).toBe(true)
  })

  it('stops when everything has been fetched', async () => {
    respond({ '/items?': { total: 1, items: [item('AAAA2345', 'One')] } })
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.hasMore).toBe(false)
  })
})

describe('selection', () => {
  it('loads an item’s children when it is selected', async () => {
    const child = { key: 'BBBB2345', version: 1, data: { itemType: 'note', note: '<p>Hi</p>' }, meta: {} }
    respond({ '/children': { items: [child] } })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.select(item('AAAA2345', 'One'))

    expect(store.children).toHaveLength(1)
  })

  it('drops the children when the selection is cleared', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.select(item('AAAA2345', 'One'))

    await store.select(null)

    expect(store.selected).toBeNull()
    expect(store.children).toEqual([])
  })

  it('survives a failure to load the children', async () => {
    /* The detail pane is still worth showing without them. */
    requestMock.mockImplementation((path: string) => {
      if (path.includes('/children')) return Promise.reject(new Error('nope'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.select(item('AAAA2345', 'One'))

    expect(store.selected?.key).toBe('AAAA2345')
    expect(store.failure).toBeNull()
  })

  it('stops describing one item once a second is picked out', async () => {
    /* The detail pane's item and the selection are two different things. An
       item's fields belong to that item, so a pane describing one of five would
       be describing a row nobody singled out. */
    const items = [item('AAAA2345', 'One'), item('BBBB2345', 'Two')]
    respond({ '/items?': { total: 2, items } })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.select(items[0])

    await store.toggleSelected(items[1])

    expect(store.selectionKeys).toEqual(['AAAA2345', 'BBBB2345'])
    expect(store.selected).toBeNull()
    expect(store.children).toEqual([])
  })

  it('describes it again when the selection comes back to one', async () => {
    const items = [item('AAAA2345', 'One'), item('BBBB2345', 'Two')]
    respond({ '/items?': { total: 2, items } })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.select(items[0])
    await store.toggleSelected(items[1])

    await store.toggleSelected(items[0])

    expect(store.selectionKeys).toEqual(['BBBB2345'])
    expect(store.selected?.key).toBe('BBBB2345')
  })

  it('builds a file URL for the library it is in', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.fileUrl('AAAA2345')).toBe('/web/libraries/1/items/AAAA2345/file')
    expect(store.fileUrl('AAAA2345', { download: true })).toContain('download=true')
  })
})

describe('failures', () => {
  it('reports one rather than leaving the list blank', async () => {
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/items?')) return Promise.reject(new Error('The server answered 500'))
      return Promise.resolve({ collections: [], tags: [], items: [] })
    })
    const store = useLibraryStore()

    await store.loadLibraries()

    expect(store.failure).toBe('The server answered 500')
  })
})

describe('collections', () => {
  /** The calls that changed something, as [path, options] pairs. */
  function writes(): [string, { method?: string; body?: unknown }][] {
    return requestMock.mock.calls.filter(
      ([, options]) => options && options.method && options.method !== 'GET',
    ) as [string, { method?: string; body?: unknown }][]
  }

  it('says whether the library it has open may be changed', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()
    expect(store.writable).toBe(true)

    await store.openLibrary(2)

    expect(store.writable).toBe(false)
  })

  it('posts a new collection to the library that is open', async () => {
    respond({ '/collections': { collections: [] } })
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') return Promise.resolve(collection('DDDD2345', 'Papers'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.createCollection('Papers')

    expect(writes()).toEqual([
      ['/web/libraries/1/collections', { method: 'POST', body: { name: 'Papers' } }],
    ])
  })

  it('names the parent when one was given', async () => {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') return Promise.resolve(collection('DDDD2345', 'Drafts'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.createCollection('Drafts', 'CCCC2345')

    expect(writes()[0][1].body).toEqual({ name: 'Drafts', parentCollection: 'CCCC2345' })
  })

  it('opens what it just made, as the desktop client does', async () => {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') return Promise.resolve(collection('DDDD2345', 'Papers'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) {
        return Promise.resolve({ collections: [collection('DDDD2345', 'Papers')] })
      }
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.createCollection('Papers')

    expect(store.collectionKey).toBe('DDDD2345')
    expect(store.collectionName).toBe('Papers')
  })

  it('deletes one by key', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.deleteCollection('CCCC2345')

    expect(writes()).toEqual([['/web/libraries/1/collections/CCCC2345', { method: 'DELETE' }]])
  })

  it('falls back to the whole library when the open collection goes', async () => {
    /* The key is gone from the server; leaving it selected would list nothing
       and report that the collection is empty. */
    respond({ '/collections': { collections: [collection('CCCC2345', 'Papers')] } })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')

    await store.deleteCollection('CCCC2345')

    expect(store.collectionKey).toBeNull()
  })

  it('leaves a different open collection alone', async () => {
    respond({
      '/collections': {
        collections: [collection('CCCC2345', 'Papers'), collection('DDDD2345', 'Books')],
      },
    })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')

    await store.deleteCollection('DDDD2345')

    expect(store.collectionKey).toBe('CCCC2345')
  })

  it('lets a failure through rather than swallowing it', async () => {
    /* The view puts the message beside the control that was used. A store that
       reported success here would leave a collection that was never made. */
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') return Promise.reject(new Error('The server answered 403'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await expect(store.createCollection('Papers')).rejects.toThrow('The server answered 403')
  })
})

describe('renaming a tag', () => {
  const TAGS = [
    { tag: 'ficton', type: 0, numItems: 2 },
    { tag: 'whales', type: 0, numItems: 1 },
  ]

  /** Answer the rename with `renamed`, and every list with what it is given. */
  function renames(renamed: Record<string, unknown>, tags = TAGS) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'PATCH') return Promise.resolve(renamed)
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (path.includes('/items/')) return Promise.resolve(item('AAAA2345', 'Moby-Dick'))
      return Promise.resolve({ total: 1, items: [item('AAAA2345', 'Moby-Dick')] })
    })
  }

  it('patches the tag by name, escaped for the path', async () => {
    renames({ tag: 'a/b', type: 0, numItems: 2, itemsChanged: 2 })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.renameTag('a b', 'a/b')

    const patch = requestMock.mock.calls.find(([, options]) => options?.method === 'PATCH')
    expect(patch?.[0]).toBe('/web/libraries/1/tags/a%20b')
    expect(patch?.[1].body).toEqual({ tag: 'a/b' })
  })

  it('reads the panel again, because a merge changes every count', async () => {
    renames({ tag: 'fiction', type: 0, numItems: 3, itemsChanged: 2 }, [
      { tag: 'fiction', type: 0, numItems: 3 },
    ])
    const store = useLibraryStore()
    await store.loadLibraries()

    const changed = await store.renameTag('ficton', 'fiction')

    expect(changed).toBe(2)
    expect(store.tags).toEqual([{ tag: 'fiction', type: 0, numItems: 3 }])
  })

  it('keeps a tag that was narrowing the list selected under its new name', async () => {
    renames({ tag: 'fiction', type: 0, numItems: 2, itemsChanged: 2 })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.toggleTag('ficton')

    await store.renameTag('ficton', 'fiction')

    expect(store.selectedTags).toEqual(['fiction'])
    expect(itemRequests().at(-1)).toContain('tag=fiction')
  })

  it('does not select it twice when it was merged into another selected tag', async () => {
    renames({ tag: 'whales', type: 0, numItems: 3, itemsChanged: 2 })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.toggleTag('ficton')
    await store.toggleTag('whales')

    await store.renameTag('ficton', 'whales')

    expect(store.selectedTags).toEqual(['whales'])
  })

  it('leaves the list alone when the tag was not filtering it', async () => {
    renames({ tag: 'fiction', type: 0, numItems: 2, itemsChanged: 2 })
    const store = useLibraryStore()
    await store.loadLibraries()
    const before = itemRequests().length

    await store.renameTag('ficton', 'fiction')

    expect(itemRequests()).toHaveLength(before)
  })

  it('reads the open item again, since the pane prints its tags', async () => {
    renames({ tag: 'fiction', type: 0, numItems: 2, itemsChanged: 2 })
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.select(item('AAAA2345', 'Moby-Dick'))

    await store.renameTag('ficton', 'fiction')

    const paths = requestMock.mock.calls.map(([path]) => path as string)
    expect(paths.filter((path) => path === '/web/libraries/1/items/AAAA2345')).toHaveLength(1)
  })

  it('lets a failure through rather than swallowing it', async () => {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'PATCH') return Promise.reject(new Error('The server answered 403'))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: TAGS })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = useLibraryStore()
    await store.loadLibraries()

    await expect(store.renameTag('ficton', 'fiction')).rejects.toThrow('The server answered 403')
  })
})

describe('where a collection is', () => {
  const TREE = [
    collection('CCCC2345', 'Whales'),
    collection('DDDD2345', 'Humpbacks', 'CCCC2345'),
    collection('EEEE2345', 'Blue', 'DDDD2345'),
    collection('FFFF2345', 'Dolphins'),
  ]

  it('gives the path from the top down to a nested collection', async () => {
    respond({ '/collections': { collections: TREE } })
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.pathTo('EEEE2345').map((node) => node.data.name)).toEqual([
      'Whales',
      'Humpbacks',
      'Blue',
    ])
  })

  it('gives a top-level collection a path of one', async () => {
    respond({ '/collections': { collections: TREE } })
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.pathTo('FFFF2345').map((node) => node.data.name)).toEqual(['Dolphins'])
  })

  it('gives nothing for a collection the tree does not hold', async () => {
    /* A shorter path rather than a wrong one: the key may have just gone. */
    respond({ '/collections': { collections: TREE } })
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.pathTo('ZZZZ9999')).toEqual([])
    expect(store.pathTo(null)).toEqual([])
  })

  it('names the collection the sidebar has open', async () => {
    respond({ '/collections': { collections: TREE } })
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.selectCollection('DDDD2345')

    expect(store.selectedCollection?.key).toBe('DDDD2345')
    expect(store.collectionName).toBe('Humpbacks')
  })

  it('has none open when the sidebar is on the library itself', async () => {
    respond({ '/collections': { collections: TREE } })
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.selectedCollection).toBeNull()
  })
})

describe('the export address', () => {
  it('carries the query the list is showing', async () => {
    /* Whatever narrows the list narrows the file: an export that quietly held
       the whole library while the screen showed one collection is the one file
       nobody can check against what they were looking at. */
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')
    await store.toggleTag('toread')
    await store.setSearch('whales')

    const url = store.exportUrl('ris')

    expect(url).toContain('/web/libraries/1/items/export?')
    expect(url).toContain('format=ris')
    expect(url).toContain('collection=CCCC2345')
    expect(url).toContain('tag=toread')
    expect(url).toContain('q=whales')
  })

  it('names the rows picked out, when there are some', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.exportUrl('bibtex', { keys: ['AAAA2345', 'BBBB2345'] })).toContain(
      'itemKey=AAAA2345%2CBBBB2345',
    )
    expect(store.exportUrl('bibtex')).not.toContain('itemKey')
  })

  it('says what the file should be called', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.exportUrl('bibtex', { name: 'My Library' })).toContain('name=My+Library')
  })

  it('asks for no page, because an export is not one', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()

    expect(store.exportUrl('bibtex')).not.toContain('limit=')
    expect(store.exportUrl('bibtex')).not.toContain('start=')
  })
})

/**
 * What the errands may reach in a group that restricts this member.
 *
 * The server decides this again on every request; what these hold is that the
 * interface does not draw a control the server would refuse — which for `add`
 * and `own` is the only warning anybody gets, since neither has a way of saying
 * itself to a Zotero client.
 */
describe('a restricted membership', () => {
  function authored(key: string, by: number | null) {
    return {
      key,
      version: 1,
      data: { itemType: 'book', title: key },
      meta: by === null ? {} : { createdByUser: { id: by, username: 'x', name: 'X' } },
    }
  }

  /** One group library this account may write to, held to `permission`. */
  function restrictedTo(permission: 'add' | 'own', items: ReturnType<typeof authored>[] = []) {
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') {
        return Promise.resolve([{ ...LIBRARIES[1], writable: true, permission }])
      }
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: items.length, items })
    })
  }

  it('lets an add-only member change an item and not remove it', async () => {
    restrictedTo('add')
    const store = useLibraryStore()
    await store.loadLibraries()

    const item = authored('AAAA1111', 2)

    expect(store.changeable(item)).toBe(true)
    expect(store.removable(item)).toBe(false)
  })

  it('lets an own-items member touch only what they added', async () => {
    restrictedTo('own')
    const store = useLibraryStore()
    await store.loadLibraries()
    store.viewerId = 1

    expect(store.changeable(authored('MINE1111', 1))).toBe(true)
    expect(store.removable(authored('MINE1111', 1))).toBe(true)
    expect(store.changeable(authored('THEIRS11', 2))).toBe(false)
  })

  it("treats an item with no recorded author as nobody's", async () => {
    /* The safe direction for a restriction is to hold, and the server refuses
       it too. */
    restrictedTo('own')
    const store = useLibraryStore()
    await store.loadLibraries()
    store.viewerId = 1

    expect(store.changeable(authored('OLDITEM1', null))).toBe(false)
  })

  it('offers a selection an errand only when every row may take it', async () => {
    restrictedTo('own', [authored('MINE1111', 1), authored('THEIRS11', 2)])
    const store = useLibraryStore()
    await store.loadLibraries()
    store.viewerId = 1

    store.selection = ['MINE1111']
    expect(store.selectionRemovable).toBe(true)

    store.selection = ['MINE1111', 'THEIRS11']
    expect(store.selectionRemovable).toBe(false)
  })
})

describe('making an item', () => {
  function answerWith(created: ReturnType<typeof item>) {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') return Promise.resolve(created)
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (path.includes('/items?')) return Promise.resolve({ total: 1, items: [created] })
      return Promise.resolve({ tags: [] })
    })
  }

  function posted(): unknown[] {
    return requestMock.mock.calls.filter(([, options]) => options?.method === 'POST').map(([, options]) => options.body)
  }

  it('files the new item into the collection being shown, and opens it', async () => {
    const created = item('EEEE2345', '')
    answerWith(created)
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.selectCollection('CCCC2345')

    await store.createItem('book')

    expect(posted()).toEqual([{ itemType: 'book', collections: ['CCCC2345'] }])
    expect(store.selected?.key).toBe('EEEE2345')
    expect(store.selection).toEqual(['EEEE2345'])
  })

  it('files it nowhere at the top of the library', async () => {
    answerWith(item('EEEE2345', ''))
    const store = useLibraryStore()
    await store.loadLibraries()

    await store.createItem('film')

    expect(posted()).toEqual([{ itemType: 'film' }])
  })
})

describe('saving as the page goes', () => {
  it('asks for a request that outlives it', async () => {
    respond()
    const store = useLibraryStore()
    await store.loadLibraries()
    requestMock.mockResolvedValue(item('NOTE2345', 'A note'))

    await store.saveItem('NOTE2345', { note: '<p>typed</p>' }, { keepalive: true })

    expect(requestMock).toHaveBeenLastCalledWith(
      '/web/libraries/1/items/NOTE2345',
      expect.objectContaining({ method: 'PATCH', keepalive: true }),
    )
  })
})

describe('saving over a change made elsewhere', () => {
  const OPEN = { key: 'AAAA2345', version: 3, data: { itemType: 'book', title: 'Whales', place: 'London' }, meta: {} }

  /** The server: a stale version is refused, and the item reads back as ``stored``. */
  function server(stored: typeof OPEN & { data: Record<string, unknown> }) {
    requestMock.mockImplementation((path: string, options?: { method?: string; body?: { version?: number } }) => {
      if (options?.method === 'PATCH') {
        if (options.body?.version !== stored.version) {
          return Promise.reject(new ApiError('The item has changed since you read it', 412))
        }
        return Promise.resolve({ ...stored, version: stored.version + 1 })
      }
      if (path === `/web/libraries/1/items/${stored.key}`) return Promise.resolve(stored)
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
  }

  function patches(): { version?: number }[] {
    return requestMock.mock.calls.filter(([, options]) => options?.method === 'PATCH').map(([, options]) => options.body)
  }

  async function opened() {
    const store = useLibraryStore()
    await store.loadLibraries()
    await store.select(OPEN)
    return store
  }

  it('sends the edit again when somebody else changed another field', async () => {
    server({ ...OPEN, version: 5, data: { ...OPEN.data, place: 'Paris' } })
    const store = await opened()

    await store.saveItem(OPEN.key, { fields: { title: 'Squid' } })

    expect(patches()).toEqual([
      { fields: { title: 'Squid' }, version: 3 },
      { fields: { title: 'Squid' }, version: 5 },
    ])
  })

  it('writes nothing over a change to the same field, and shows what is stored', async () => {
    server({ ...OPEN, version: 5, data: { ...OPEN.data, title: 'Krill' } })
    const store = await opened()

    const saving = store.saveItem(OPEN.key, { fields: { title: 'Squid' } })

    await expect(saving).rejects.toBeInstanceOf(EditConflict)
    expect(patches()).toHaveLength(1)
    expect(store.selected?.data.title).toBe('Krill')
    expect(store.selected?.version).toBe(5)
  })

  it('counts a field filled in elsewhere as a change to it', async () => {
    server({ ...OPEN, version: 5, data: { ...OPEN.data, edition: '2' } })
    const store = await opened()

    await expect(store.saveItem(OPEN.key, { fields: { edition: '3' } })).rejects.toBeInstanceOf(EditConflict)
  })

  it('works an errand out again on the item as it now stands', async () => {
    server({ ...OPEN, version: 5, data: { ...OPEN.data, tags: [{ tag: 'theirs' }] } })
    const store = await opened()

    await store.saveItem(
      OPEN.key,
      { tags: [{ tag: 'mine' }] },
      { rebase: (fresh) => ({ tags: [...(fresh.data.tags ?? []), { tag: 'mine' }] }) },
    )

    expect(patches()[1]).toEqual({ tags: [{ tag: 'theirs' }, { tag: 'mine' }], version: 5 })
  })

  it('writes an edit to the item it was made to, whatever is open by now', async () => {
    const left = { ...OPEN, key: 'LEFT2345', version: 2 }
    server(OPEN)
    const store = await opened()
    requestMock.mockReset().mockResolvedValue({ ...left, version: 6 })

    await store.saveItem(left.key, { note: 'typed' }, { on: { library: 9, item: left } })

    const [path, options] = requestMock.mock.calls[0]!
    expect(path).toBe('/web/libraries/9/items/LEFT2345')
    expect(options).toMatchObject({ method: 'PATCH', body: { note: 'typed', version: 2 } })
    expect(store.selected?.key).toBe(OPEN.key)
  })

  it('passes any other refusal on as it came', async () => {
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'PATCH') return Promise.reject(new ApiError('Invalid field', 400))
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: 0, items: [] })
    })
    const store = await opened()

    await expect(store.saveItem(OPEN.key, { fields: { title: 'Squid' } })).rejects.toThrow('Invalid field')
    expect(patches()).toHaveLength(1)
  })
})

describe('following changes made elsewhere', () => {
  /** An `EventSource` the test speaks through; jsdom has none. */
  class FakeSource {
    static opened: FakeSource[] = []
    readonly listeners = new Map<string, (event: MessageEvent<string>) => void>()
    closed = false
    constructor(readonly url: string) {
      FakeSource.opened.push(this)
    }
    addEventListener(name: string, listener: (event: MessageEvent<string>) => void): void {
      this.listeners.set(name, listener)
    }
    close(): void {
      this.closed = true
    }
    announce(version: number): void {
      this.listeners.get('version')?.({ data: JSON.stringify({ version }) } as MessageEvent<string>)
    }
  }

  const ROWS = Array.from({ length: 120 }, (_, index) => item(`R${String(index).padStart(7, '0')}`, `Row ${index}`))

  /** A library of 120 rows at version 7, answered a page at a time. */
  function server(version = 7) {
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/libraries') return Promise.resolve(LIBRARIES)
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      if (path.includes('/items?')) {
        const params = new URL(path, 'http://x').searchParams
        const start = Number(params.get('start'))
        const limit = Number(params.get('limit'))
        return Promise.resolve({ total: ROWS.length, libraryVersion: version, items: ROWS.slice(start, start + limit) })
      }
      return Promise.resolve(ROWS[0])
    })
  }

  beforeEach(() => {
    vi.useFakeTimers()
    FakeSource.opened = []
    vi.stubGlobal('EventSource', FakeSource)
    server()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  async function following() {
    const store = useLibraryStore()
    await store.loadLibraries()
    store.follow()
    return { store, source: FakeSource.opened.at(-1)! }
  }

  it('listens to the library that is open, and only to that one', async () => {
    const { store, source } = await following()
    expect(source.url).toBe('/web/libraries/1/events')

    await store.openLibrary(2)
    store.follow()

    expect(source.closed).toBe(true)
    expect(FakeSource.opened.at(-1)!.url).toBe('/web/libraries/2/events')
  })

  it('passes over a version the page has already read', async () => {
    const { source } = await following()
    requestMock.mockClear()

    source.announce(7)
    await vi.advanceTimersByTimeAsync(1000)

    expect(itemRequests()).toEqual([])
  })

  it('reads the duplicates again by whole groups', async () => {
    const { store, source } = await following()
    const groups = Array.from({ length: 60 }, (_, index) => [`A${index}`, `B${index}`])
    requestMock.mockImplementation((path: string) => {
      if (!path.includes('/items?')) return Promise.resolve({ collections: [], tags: [], items: [] })
      const params = new URL(path, 'http://x').searchParams
      const start = Number(params.get('start'))
      const end = start + Number(params.get('limit'))
      const page = groups.slice(start, end)
      const rows = (keys: string[]) => keys.map((key) => item(key, key))
      // Without `grouped` the server sorts and cuts by item, whatever its group.
      return Promise.resolve(
        params.get('grouped') === 'true'
          ? { total: 120, totalGroups: 60, groups: page, items: rows(page.flat()), libraryVersion: 7 }
          : { total: 120, items: rows(groups.flat().sort().slice(start, end)), libraryVersion: 7 },
      )
    })
    await store.selectScope('duplicates')
    expect(store.items).toHaveLength(100)

    source.announce(8)
    await vi.advanceTimersByTimeAsync(1000)

    expect(store.items.map((entry) => entry.key)).toEqual(groups.slice(0, 50).flat())
    expect(store.duplicateGroups).toEqual(groups.slice(0, 50))
    expect(store.hasMore).toBe(true)
  })

  it('reads as many rows again as are shown, once for a burst of changes', async () => {
    const { store, source } = await following()
    await store.loadMore()
    await store.loadMore()
    expect(store.items).toHaveLength(120)
    requestMock.mockClear()

    source.announce(8)
    source.announce(9)
    await vi.advanceTimersByTimeAsync(1000)

    const pages = itemRequests().map((path) => {
      const params = new URL(path, 'http://x').searchParams
      return [params.get('start'), params.get('limit')]
    })
    expect(pages).toEqual([
      ['0', '100'],
      ['100', '20'],
    ])
    expect(store.items).toHaveLength(120)
    expect(store.knownVersion).toBe(9)
  })

  it('reads the open item and its children again', async () => {
    const { store, source } = await following()
    await store.select(ROWS[3])
    requestMock.mockClear()

    source.announce(8)
    await vi.advanceTimersByTimeAsync(1000)

    const paths = requestMock.mock.calls.map(([path]) => path as string)
    expect(paths).toContain(`/web/libraries/1/items/${ROWS[3].key}`)
    expect(paths).toContain(`/web/libraries/1/items/${ROWS[3].key}/children`)
  })

  it('keeps an open note open, which is no row of the list', async () => {
    const { store, source } = await following()
    const note = item('NOTE2345', 'A note under the first row')
    await store.select(note)

    source.announce(8)
    await vi.advanceTimersByTimeAsync(1000)

    // The pane is drawn while something is picked out.
    expect(store.selection).toEqual([note.key])
    expect(store.selected).not.toBeNull()
  })

  it('closes the pane on an item that no longer exists', async () => {
    const { store, source } = await following()
    await store.select(ROWS[3])
    requestMock.mockImplementation((path: string) => {
      if (path.endsWith(`/items/${ROWS[3].key}`)) return Promise.reject(new ApiError('Not found', 404))
      if (path.includes('/collections')) return Promise.resolve({ collections: [] })
      if (path.includes('/tags')) return Promise.resolve({ tags: [] })
      if (path.includes('/children')) return Promise.resolve({ items: [] })
      return Promise.resolve({ total: 0, items: [] })
    })

    source.announce(8)
    await vi.advanceTimersByTimeAsync(1000)

    expect(store.selected).toBeNull()
    expect(store.selection).toEqual([])
  })

  it('counts the page’s own write as read, and so reads nothing for it', async () => {
    const { store, source } = await following()
    requestMock.mockImplementation((_path: string, options?: { method?: string }) => {
      if (options?.method === 'PATCH') return Promise.resolve({ ...ROWS[0], version: 8 })
      return Promise.resolve({ total: 0, items: [] })
    })
    await store.saveItem(ROWS[0].key, { fields: { title: 'Mine' } })
    requestMock.mockClear()

    source.announce(8)
    await vi.advanceTimersByTimeAsync(1000)

    expect(itemRequests()).toEqual([])
  })
})

describe('an answer that comes after the reader has moved on', () => {
  /** Hold back the next request whose path ends in ``ending``. */
  function hold(ending: string) {
    const usual = requestMock.getMockImplementation()!
    let release: (payload: unknown) => void = () => undefined
    let held = false
    requestMock.mockImplementation((path: string, ...rest: unknown[]) => {
      if (held || !path.endsWith(ending)) return usual(path, ...rest)
      held = true
      return new Promise((resolve) => {
        release = resolve
      })
    })
    return (payload: unknown) => release(payload)
  }

  it.each([
    ['collections', '/web/libraries/1/collections', { collections: [collection('OLDC2345', 'Old')] }],
    ['tags', '/web/libraries/1/tags', { tags: [{ tag: 'old', type: 0, numItems: 1 }] }],
  ])('leaves the %s of the library opened since alone', async (what, ending, late) => {
    respond()
    const store = useLibraryStore()
    await store.loadLibraries()
    const release = hold(ending)
    const first = store.openLibrary(1)
    await store.openLibrary(2)

    release(late)
    await first

    expect(what === 'tags' ? store.tags : store.collections).toEqual([])
  })

  it('does not open the renamed tag’s item over the one picked since', async () => {
    respond({ '/tags/old': { tag: 'new', type: 0, numItems: 1, itemsChanged: 1 } })
    const store = useLibraryStore()
    await store.loadLibraries()
    const one = item('AAAA2345', 'One')
    const two = item('BBBB2345', 'Two')
    store.items = [one, two] as never
    await store.select(one as never)
    const release = hold('/items/AAAA2345')
    const renaming = store.renameTag('old', 'new')
    await vi.waitFor(() =>
      expect(requestMock.mock.calls.some(([path]) => path.endsWith('/items/AAAA2345'))).toBe(true),
    )
    await store.select(two as never)

    release(item('AAAA2345', 'One, read again'))
    await renaming

    expect(store.selected?.key).toBe('BBBB2345')
    expect(store.items[0].data.title).toBe('One, read again')
  })

  it.each(['item', 'collection'])('opens no %s where the library is left once it is made', async (what) => {
    respond()
    const store = useLibraryStore()
    await store.loadLibraries()
    // Made at once; the collections, which are read again next, take their time.
    const usual = requestMock.getMockImplementation()!
    const release: (() => void)[] = []
    requestMock.mockImplementation((path: string, options?: { method?: string }) => {
      if (options?.method === 'POST') {
        return Promise.resolve(what === 'item' ? item('AAAA2345', 'Made') : collection('CCCC2345', 'Made'))
      }
      if (path !== '/web/libraries/1/collections') return usual(path, options)
      return new Promise((resolve) => release.push(() => resolve({ collections: [] })))
    })
    const making = what === 'item' ? store.createItem('book') : store.createCollection('Made')
    await vi.waitFor(() => expect(release).toHaveLength(1))

    await store.openLibrary(2)
    release[0]()
    await making

    expect(store.selected).toBeNull()
    expect(store.collectionKey).toBeNull()
  })

  it('opens no item or collection made in the library left behind', async () => {
    respond()
    const store = useLibraryStore()
    await store.loadLibraries()
    const releaseItem = hold('/web/libraries/1/items')
    const making = store.createItem('book')
    await store.openLibrary(2)
    releaseItem(item('AAAA2345', 'Made'))
    await making
    expect(store.selected).toBeNull()

    await store.openLibrary(1)
    const releaseCollection = hold('/web/libraries/1/collections')
    const filing = store.createCollection('Made')
    await store.openLibrary(2)
    releaseCollection(collection('CCCC2345', 'Made'))
    await filing
    expect(store.collectionKey).toBeNull()
  })
})

/* The next account signs in on the same page, with the same store. */
describe('signing out while an answer is on its way', () => {
  function hold(held: RegExp) {
    const usual = requestMock.getMockImplementation()!
    const answer = { release: (_: unknown) => {}, refuse: (_: unknown) => {} }
    requestMock.mockImplementation((path: string, ...rest: unknown[]) =>
      held.test(path)
        ? new Promise((resolve, reject) => Object.assign(answer, { release: resolve, refuse: reject }))
        : usual(path, ...rest),
    )
    return answer
  }

  it('shows none of the rows it brings', async () => {
    const store = useLibraryStore()
    await store.loadLibraries()
    const answer = hold(/\/items\?/)
    const reading = store.setSearch('whales')

    store.reset()
    answer.release({ total: 1, items: [item('SECRET12', 'Private')] })
    await reading

    expect(store.items).toEqual([])
    expect(store.total).toBe(0)
    expect(store.loading).toBe(false)
  })

  it('opens none of the libraries it names', async () => {
    const store = useLibraryStore()
    const answer = hold(/\/web\/libraries$/)
    const loading = store.loadLibraries()

    store.reset()
    answer.release(LIBRARIES)
    await loading

    expect(store.libraries).toEqual([])
    expect(store.libraryId).toBeNull()
  })

  it('does not report to the next account that this one is signed out', async () => {
    const store = useLibraryStore()
    const answer = hold(/\/web\/libraries$/)
    const loading = store.loadLibraries()

    store.reset()
    answer.refuse(new ApiError('Not signed in', 401))

    await expect(loading).resolves.toBeUndefined()
  })
})
