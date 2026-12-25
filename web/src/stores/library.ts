import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { ApiError, request, upload } from '@/api/client'
import { formatBytes } from '@/formats'
import { t } from '@/i18n'
import { attachmentTitles } from '@/items/attachments'
import { writeEdits } from '@/notes/unsaved'
import { useUploadStore } from '@/stores/uploads'
import { useToastStore } from '@/stores/toasts'

interface UndoSnapshot {
  version: number
  items: { key: string; collections?: string[]; deleted?: boolean }[]
}

interface MergeUndoSnapshot {
  version: number
  merge: true
}

/**
 * How far a change may go, when the library is writable at all.
 *
 * `inherit` is every personal library and every ordinary group membership.
 * The other two are the finer group roles: `add` may create and change and
 * remove nothing, `own` may touch only what this account added. A read-only
 * member never appears here -- the server has already answered
 * `writable: false` for them, which is the whole of that permission.
 */
export type LibraryPermission = 'inherit' | 'add' | 'own'

export interface LibrarySummary {
  id: number
  type: string
  ownerId: number
  name: string
  version: number
  prefix: string
  /** Whether this account may change the library. Resolved by the server: a
   *  group can reserve editing for its administrators, and deciding that here
   *  would be a second implementation of a rule that already exists. */
  writable: boolean
  /** How far a change may go. Resolved by the server for the same reason:
   *  `writable` alone cannot say "may add but not remove", so the trash button
   *  would be drawn, pressed, and refused. */
  permission: LibraryPermission
  /** Whether files may be put here. A group says who may upload separately
   *  from who may edit, and the server refuses an upload by that rule. */
  filesEditable: boolean
  /** The largest file the server takes, in bytes. */
  maxUploadBytes: number
}

export interface ItemEnvelope {
  key: string
  version: number
  data: Record<string, unknown> & {
    itemType: string
    title?: string
    parentItem?: string
    note?: string
    filename?: string
    contentType?: string
    linkMode?: string
    rights?: string
    /** Emitted only when true, as the API emits it. */
    inPublications?: boolean
    tags?: { tag: string; type?: number }[]
    collections?: string[]
    relations?: Record<string, string | string[]>
  }
  meta: {
    creatorSummary?: string
    parsedDate?: string
    numChildren?: number
    /** Who added the item. Group libraries only, as the API emits it. */
    createdByUser?: { id: number; username: string; name: string }
  }
}

/** One creator as the v3 API writes it: one name, or a first and a last. */
export interface CreatorEntry {
  creatorType: string
  firstName?: string
  lastName?: string
  name?: string
}

/** A separately read selection. Its version must never follow the live feed. */
export interface MergeSnapshot {
  readonly libraryId: number
  readonly version: number
  readonly items: readonly ItemEnvelope[]
}

export type MergeValues = Record<string, string | CreatorEntry[]>

/**
 * What an edit of one item can carry, each part as the v3 API spells it.
 *
 * A list sent empty clears what it names and one left out is left alone, as
 * the server reads them. `itemType` comes on its own, with `discard` naming
 * the fields the person agreed to lose.
 */
export interface ItemChanges {
  fields?: Record<string, string>
  creators?: CreatorEntry[]
  tags?: { tag: string; type?: number }[]
  relations?: Record<string, string | string[]>
  note?: string
  itemType?: string
  discard?: string[]
}

/**
 * How a save is carried over a change somebody else made meanwhile.
 *
 * `rebase` works the edit out again against the item as it now stands, for an
 * edit that is an errand rather than a value -- "add this tag" applies as well
 * to the new list as to the old. It answers `null` when nothing is left to do.
 */
export interface SaveOptions {
  rebase?: (fresh: ItemEnvelope) => ItemChanges | null
  /**
   * The item the edit was made to, as it stood then, and its library.
   *
   * Without it an edit goes to the open item at the version the page holds.
   * An editor that saves late needs it: by then the page may show another
   * item, or hold a newer version whose changes the edit has never seen.
   */
  on?: EditTarget
  /** Let the request go on once the page is gone, for an edit saved as it goes. */
  keepalive?: boolean
}

export interface EditTarget {
  library: number
  item: ItemEnvelope
}

/** What the item pane is handed to write an edit with. */
export type SaveItem = (
  changes: ItemChanges,
  options?: SaveOptions,
) => Promise<ItemEnvelope | null | void>

/**
 * A save refused because the item changed elsewhere, in what was being saved.
 *
 * By the time it is thrown the page holds the item as it now stands, so
 * `fresh` is what the screen shows; saving `changes` again writes over it,
 * which only the person who made both may choose to do.
 */
export class EditConflict extends Error {
  readonly fresh: ItemEnvelope
  readonly changes: ItemChanges

  constructor(fresh: ItemEnvelope, changes: ItemChanges) {
    super('The item was changed elsewhere while it was being edited')
    this.name = 'EditConflict'
    this.fresh = fresh
    this.changes = changes
  }
}

/** Whether what ``changes`` writes stands in ``after`` as it stood in ``before``. */
export function untouched(before: ItemEnvelope, after: ItemEnvelope, changes: ItemChanges): boolean {
  const text = (value: unknown) => (typeof value === 'string' ? value : '')
  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
  for (const name of Object.keys(changes.fields ?? {})) {
    if (text(before.data[name]) !== text(after.data[name])) return false
  }
  if (changes.creators && !same(before.data.creators ?? [], after.data.creators ?? [])) return false
  if (changes.tags && !same(before.data.tags ?? [], after.data.tags ?? [])) return false
  if (changes.relations && !same(before.data.relations ?? {}, after.data.relations ?? {})) return false
  if (changes.note !== undefined && text(before.data.note) !== text(after.data.note)) return false
  if (changes.itemType && before.data.itemType !== after.data.itemType) return false
  return true
}

export interface CollectionEnvelope {
  key: string
  version: number
  data: { key: string; name: string; parentCollection: string | false }
  meta: { numCollections: number; numItems: number }
}

export interface TagEntry {
  tag: string
  type: number
  numItems: number
}

/** One entry of the synced `tagColors` setting, as the desktop writes it. */
export interface TagColor {
  name: string
  color: string
}

/** A collection with its children, as the sidebar draws it. */
export interface CollectionNode extends CollectionEnvelope {
  children: CollectionNode[]
}

/**
 * What the sidebar can have selected.
 *
 * ``all`` is the whole library including child notes and attachments. The
 * sidebar has no row for it -- neither does Zotero's own web library -- but the
 * server takes it, and the store is the shape of what the server takes.
 */
export type Scope =
  | 'top'
  | 'all'
  | 'trash'
  | 'publications'
  | 'unfiled'
  | 'duplicates'
  | 'recentlyread'

/** How many items one page holds. */
export const PAGE_SIZE = 50

/** How many related items one request reads: the listing's own maximum. */
const RELATED_BATCH = 100

/** How long a change announced by the feed waits, so that a burst is read once
 *  and the page's own writes have answered before it is compared with them. */
const CATCH_UP_DELAY = 400

/**
 * The keys of the items ``item`` names in `dc:relation`, in the order named.
 *
 * Read the way `Zotero.Item.relatedItems` reads them: the key out of each
 * item URI, whichever library the URI names, to be looked up in this one.
 */
export function relatedKeys(item: ItemEnvelope): string[] {
  const named = item.data.relations?.['dc:relation']
  const uris = Array.isArray(named) ? named : named ? [named] : []
  const keys = uris
    .map((uri) => /\/items\/([A-Z0-9]{8})$/.exec(uri)?.[1])
    .filter((key): key is string => Boolean(key) && key !== item.key)
  return [...new Set(keys)]
}

function tree(collections: CollectionEnvelope[]): CollectionNode[] {
  const nodes = new Map<string, CollectionNode>(
    collections.map((entry) => [entry.key, { ...entry, children: [] }]),
  )

  const roots: CollectionNode[] = []
  for (const node of nodes.values()) {
    const parentKey = node.data.parentCollection
    const parent = parentKey ? nodes.get(parentKey) : undefined
    // A collection whose parent is missing -- filtered out, or not yet synced --
    // is shown at the top rather than dropped, so nothing becomes unreachable.
    if (parent) {
      parent.children.push(node)
    } else {
      roots.push(node)
    }
  }

  const byName = (a: CollectionNode, b: CollectionNode) =>
    a.data.name.localeCompare(b.data.name, undefined, { sensitivity: 'base' })
  const sort = (list: CollectionNode[]) => {
    list.sort(byName)
    list.forEach((node) => sort(node.children))
  }
  sort(roots)

  return roots
}

/**
 * The library being browsed, and what is selected in it.
 *
 * One store rather than several because the parts are not independent: picking
 * a collection resets the page, changing library invalidates the collections
 * and the tag list, and the detail pane follows the selection. Keeping that in
 * one place is what stops the three panes from disagreeing about what is being
 * looked at.
 *
 * Requests carry an `AbortController` for the same reason. Clicking through
 * collections faster than the server answers would otherwise leave whichever
 * response arrived last on screen, which is not necessarily the one asked for.
 */
export const useLibraryStore = defineStore('library', () => {
  const libraries = ref<LibrarySummary[]>([])
  const libraryId = ref<number | null>(null)

  const collections = ref<CollectionNode[]>([])
  const tags = ref<TagEntry[]>([])
  /** The library's coloured tags, in the order the desktop assigns them. */
  const tagColors = ref<TagColor[]>([])

  const items = ref<ItemEnvelope[]>([])
  const total = ref(0)
  const duplicateGroups = ref<string[][]>([])
  const totalGroups = ref<number | null>(null)
  let listingVersion: number | undefined
  const start = ref(0)

  const scope = ref<Scope>('top')
  const collectionKey = ref<string | null>(null)
  const selectedTags = ref<string[]>([])
  const search = ref('')
  const sort = ref('dateModified')
  const direction = ref<'asc' | 'desc'>('desc')

  /*
   * Two things, and they are not the same thing.
   *
   * `selection` is every row picked out, and is what the errands act on.
   * `selected` is the one row the detail pane describes, which exists only when
   * exactly one is picked out: a pane showing the fields of one item out of five
   * would be describing a row nobody singled out, and a pane showing five items'
   * fields at once is a field editor, which this is not.
   */
  const selection = ref<string[]>([])
  const selected = ref<ItemEnvelope | null>(null)
  const children = ref<ItemEnvelope[]>([])

  /** The row a Shift-click measures its range from. */
  const anchor = ref<string | null>(null)

  const loading = ref(false)
  const failure = ref<string | null>(null)

  /** How often an account has signed out, by which an answer knows its own. */
  let signOuts = 0
  let itemsRequest: AbortController | null = null
  /** The highest library version anything this page holds was read at. */
  const knownVersion = ref(0)
  let feed: EventSource | null = null
  let catchUpTimer: ReturnType<typeof setTimeout> | undefined
  let childrenRequest: AbortController | null = null

  const library = computed(
    () => libraries.value.find((entry) => entry.id === libraryId.value) ?? null,
  )
  const hasMore = computed(() => scope.value === 'duplicates' && totalGroups.value !== null
    ? duplicateGroups.value.length < totalGroups.value : items.value.length < total.value)
  const writable = computed(() => library.value?.writable === true)
  const permission = computed<LibraryPermission>(() => library.value?.permission ?? 'inherit')
  const filesEditable = computed(() => writable.value && library.value?.filesEditable === true)

  /** Whose account is reading. Set by the view, so the store stays free of it. */
  const viewerId = ref<number | null>(null)

  /**
   * Whether this account may change one particular item.
   *
   * Only ever narrower than `writable`, and only in a group whose membership
   * restricts this account to its own items. `createdByUser` is what the API
   * already reports for a group item; an item with none was added before
   * altero recorded who added anything, and is nobody's -- which the server
   * refuses to let an `own` member touch, so the button is not offered either.
   *
   * The server decides this again on every request. What this decides is
   * whether to draw a control that would be refused, which is a question about
   * the screen rather than about permission.
   */
  function changeable(item: ItemEnvelope): boolean {
    if (!writable.value) return false
    if (permission.value !== 'own') return true
    return item.meta.createdByUser?.id === viewerId.value
  }

  /** Whether this account may take that item out of the library. */
  function removable(item: ItemEnvelope): boolean {
    if (permission.value === 'add') return false
    return changeable(item)
  }


  /**
   * The rows picked out, in the order the list draws them.
   *
   * Derived from the list rather than stored in click order, because that is the
   * order everything downstream means: "these three" reads top to bottom, and a
   * key whose row has gone simply is not here.
   */
  const selectedItems = computed(() => {
    const chosen = new Set(selection.value)
    return items.value.filter((entry) => chosen.has(entry.key))
  })
  const selectionKeys = computed(() => selectedItems.value.map((entry) => entry.key))

  /* A selection is one errand, so it is offered only when every row in it may
     take that errand: half a selection moved, with nothing on screen to say
     which half, is the outcome the server already refuses to produce. */
  const selectionChangeable = computed(
    () => selectedItems.value.length > 0 && selectedItems.value.every(changeable),
  )
  const selectionRemovable = computed(
    () => selectedItems.value.length > 0 && selectedItems.value.every(removable),
  )
  /**
   * The collections from the top of the tree down to ``key``, ``key`` last.
   *
   * Empty for a key the tree does not hold, which is a collection that was
   * filtered out or has just gone: a caller that shows a path gets a shorter
   * one rather than a wrong one.
   */
  function pathTo(key: string | null): CollectionNode[] {
    if (!key) return []

    const walk = (nodes: CollectionNode[], trail: CollectionNode[]): CollectionNode[] | null => {
      for (const node of nodes) {
        const here = [...trail, node]
        if (node.key === key) return here
        const found = walk(node.children, here)
        if (found) return found
      }
      return null
    }
    return walk(collections.value, []) ?? []
  }

  /** The collection the sidebar has selected, if it has one. */
  const selectedCollection = computed<CollectionNode | null>(() => {
    /* Indexed rather than `.at(-1)`, which Safari learnt in 15.4 and the
       oldest browser this interface supports has not. */
    const trail = pathTo(collectionKey.value)
    return trail.length ? trail[trail.length - 1] : null
  })
  const collectionName = computed(() => selectedCollection.value?.data.name ?? null)

  /** What the list is showing: the scope, the collection, the search, the tags. */
  function viewParams(): URLSearchParams {
    const params = new URLSearchParams({
      scope: scope.value,
      sort: sort.value,
      direction: direction.value,
    })
    if (collectionKey.value) params.set('collection', collectionKey.value)
    if (search.value.trim()) params.set('q', search.value.trim())
    for (const tag of selectedTags.value) params.append('tag', tag)
    return params
  }

  function itemsUrl(): string {
    const params = viewParams()
    if (scope.value === 'duplicates') params.set('grouped', 'true')
    params.set('limit', String(PAGE_SIZE))
    params.set('start', String(start.value))
    return `/web/libraries/${libraryId.value}/items?${params}`
  }

  /**
   * Where the browser fetches an export of what is being looked at.
   *
   * The list's own query, so the file holds what the screen holds — narrowed to
   * `keys` when rows are picked out, which is the difference between the
   * client's Export Library… and its Export Items…. `name` is what to call the
   * file: the browser knows the view's name in the reader's language and the
   * server does not.
   *
   * A URL rather than a fetch, as the archive in settings is: the browser
   * streams it to disk and shows its own progress, and an export is as long as
   * the library it came from.
   */
  function exportUrl(
    format: string,
    { keys, name, whole = false }: { keys?: string[]; name?: string; whole?: boolean } = {},
  ): string {
    /* `whole` is the library rather than the view: the top level of it, with
       no collection, no search and no tags. It is what somebody means by "all
       of it" while standing in a collection, and it cannot be expressed by
       leaving parameters off, since the view supplies them. */
    const explicitGroupMembers = scope.value === 'duplicates' && Boolean(keys?.length)
    const params = whole || explicitGroupMembers
      ? new URLSearchParams({ scope: whole ? 'top' : 'all', sort: sort.value, direction: direction.value })
      : viewParams()
    if (scope.value === 'duplicates' && !whole && !keys?.length) params.set('grouped', 'true')
    params.set('format', format)
    if (keys?.length) params.set('itemKey', keys.join(','))
    if (name) params.set('name', name)
    return `/web/libraries/${libraryId.value}/items/export?${params}`
  }

  async function loadLibraries(): Promise<void> {
    const asked = signOuts
    try {
      await refreshLibraries()
      if (asked === signOuts && libraries.value.length > 0 && libraryId.value === null) {
        await openLibrary(libraries.value[0].id)
      }
    } catch (thrown) {
      // Refused because its account has signed out, which is no news to anybody.
      if (asked === signOuts) throw thrown
    }
  }

  /** Read counts and permissions without navigating to the first library. */
  async function refreshLibraries(): Promise<void> {
    const asked = signOuts
    const answer = await request<LibrarySummary[]>('/web/libraries')
    if (asked === signOuts) libraries.value = answer
  }

  /** Switch libraries, discarding everything that described the previous one. */
  async function openLibrary(id: number): Promise<void> {
    libraryId.value = id
    items.value = []
    total.value = 0
    duplicateGroups.value = []
    totalGroups.value = null
    collections.value = []
    tags.value = []
    tagColors.value = []
    collectionKey.value = null
    selectedTags.value = []
    scope.value = 'top'
    search.value = ''
    selection.value = []
    anchor.value = null
    selected.value = null
    children.value = []
    start.value = 0
    knownVersion.value = 0

    await Promise.all([loadCollections(), loadTags(), loadItems()])
  }

  async function loadCollections(): Promise<void> {
    const id = libraryId.value
    if (id === null) return
    const payload = await request<{ collections: CollectionEnvelope[] }>(
      `/web/libraries/${id}/collections`,
    )
    // Another library may have been opened while this was on its way.
    if (libraryId.value !== id) return
    collections.value = tree(payload.collections)
  }

  /**
   * Make a collection, and open it.
   *
   * The tree is fetched again rather than patched: a new subcollection changes
   * how many its parent reports, and a count that disagrees with the tree under
   * it is worse than one extra request. Opening it afterwards is what the
   * desktop client does, and is almost always what was wanted next.
   *
   * Always in the library being browsed: the sidebar shows one library's
   * collections at a time, so the row this was reached from is in that library
   * and there is nowhere else for it to go.
   */
  async function createCollection(name: string, parentCollection?: string | null): Promise<void> {
    const id = libraryId.value
    if (id === null) return

    const created = await request<CollectionEnvelope>(
      `/web/libraries/${id}/collections`,
      { method: 'POST', body: parentCollection ? { name, parentCollection } : { name } },
    )
    if (libraryId.value !== id) return
    await loadCollections()
    // Left while the tree was being read: it is a collection of the other one.
    if (libraryId.value !== id) return
    await selectCollection(created.key)
  }

  /**
   * Rename a collection, move it, or both.
   *
   * A patch: whatever is not sent keeps what is stored. The tree is read again
   * rather than edited in place, because a move changes how many collections
   * two parents report and a name changes where the collection sorts among its
   * siblings, and neither is worth reproducing here.
   */
  async function updateCollection(
    key: string,
    changes: { name?: string; parentCollection?: string | null },
  ): Promise<void> {
    if (libraryId.value === null) return
    await request(`/web/libraries/${libraryId.value}/collections/${key}`, {
      method: 'PATCH',
      body: changes,
    })
    await loadCollections()
  }

  /**
   * Remove a collection. Its subcollections move up; its items stay.
   *
   * If it was the one being shown, the view falls back to the whole library —
   * leaving the selection on a key the server no longer knows would list
   * nothing and say the collection was empty.
   */
  async function deleteCollection(key: string): Promise<void> {
    if (libraryId.value === null) return
    await request(`/web/libraries/${libraryId.value}/collections/${key}`, { method: 'DELETE' })
    await loadCollections()
    if (collectionKey.value === key) await selectCollection(null)
  }

  async function loadTags(): Promise<void> {
    const id = libraryId.value
    if (id === null) return
    const payload = await request<{ tags: TagEntry[]; colors?: TagColor[] }>(
      `/web/libraries/${id}/tags`,
    )
    if (libraryId.value !== id) return
    tags.value = payload.tags
    tagColors.value = payload.colors ?? []
  }

  /** The library's tags containing ``text``, for completing one being typed. */
  async function findTags(text: string): Promise<TagEntry[]> {
    if (libraryId.value === null || !text.trim()) return []
    const params = new URLSearchParams({ q: text.trim(), limit: '50' })
    const payload = await request<{ tags: TagEntry[] }>(
      `/web/libraries/${libraryId.value}/tags?${params}`,
    )
    return payload.tags
  }

  /**
   * Rename a tag throughout the library, and return how many items changed.
   *
   * The panel is always read again: a rename onto a name already in use leaves
   * one tag where there were two, and every count on it can have moved, which
   * no amount of editing the list in place arrives at.
   *
   * A tag that was narrowing the list keeps its selection under the new name,
   * and the list is re-run because the filter has changed. The alternative is a
   * list filtered by a tag that no longer exists, which shows nothing and says
   * the library is empty. Otherwise the middle pane is untouched — it lists
   * titles, creators and dates, and none of those is a tag — and only the open
   * item, which does print its tags, is fetched again.
   */
  async function renameTag(oldName: string, newName: string): Promise<number> {
    const id = libraryId.value
    if (id === null) return 0

    const renamed = await request<TagEntry & { itemsChanged: number }>(
      `/web/libraries/${libraryId.value}/tags/${encodeURIComponent(oldName)}`,
      { method: 'PATCH', body: { tag: newName } },
    )
    if (libraryId.value !== id) return renamed.itemsChanged

    const filtering = selectedTags.value.includes(oldName)
    if (filtering) {
      const kept = selectedTags.value.filter((entry) => entry !== oldName)
      selectedTags.value = kept.includes(renamed.tag) ? kept : [...kept, renamed.tag]
    }

    await loadTags()
    if (filtering) {
      await refresh()
    } else {
      await reloadSelected()
    }
    return renamed.itemsChanged
  }

  /**
   * Writes to one item: where it is filed, whether it is in the trash, and
   * whether it exists at all.
   *
   * Every one of them re-runs the query rather than editing the list in place.
   * A trashed item leaves the list it was in, a filed one may leave the
   * collection being shown, and both change the counts beside the collections
   * in the sidebar -- there is no version of "patch what is on screen" that
   * gets all of that right, and a list that disagrees with the library is
   * worse than a request.
   */
  async function afterItemWrite(): Promise<void> {
    await Promise.all([refresh(), loadCollections()])
    /* Rows that have left the list leave the selection with them: a count in
       the pane that includes items nothing on screen shows is a count the
       reader cannot check, and the next errand would act on them regardless. */
    selection.value = selectionKeys.value
    if (!selection.value.includes(anchor.value ?? '')) anchor.value = null
    /* The open item may have gone, or moved out of what is being shown. If it
       is still in the list, it is read again; if it is not, the pane closes,
       because a detail pane describing something the list no longer holds is
       the one pane that can lie. */
    const key = selected.value?.key
    if (!key) return
    if (items.value.some((entry) => entry.key === key)) {
      await reloadSelected()
    } else {
      selected.value = null
      children.value = []
    }
  }

  /** Read every selected item at one watermark, apart from the live list. */
  async function prepareMerge(keys: string[], signal?: AbortSignal): Promise<MergeSnapshot> {
    const id = libraryId.value
    if (id === null || new Set(keys).size !== keys.length || keys.length < 2) {
      throw new ApiError('Choose at least two distinct items', 400)
    }
    const found = new Map<string, ItemEnvelope>()
    let version: number | undefined
    for (let at = 0; at < keys.length; at += RELATED_BATCH) {
      const batch = keys.slice(at, at + RELATED_BATCH)
      const params = new URLSearchParams({ scope: 'all', itemKey: batch.join(','), limit: '100' })
      const page = await request<{ items: ItemEnvelope[]; libraryVersion: number }>(
        `/web/libraries/${id}/items?${params}`, { signal },
      )
      if (libraryId.value !== id || !Number.isSafeInteger(page.libraryVersion)
        || (version !== undefined && version !== page.libraryVersion)) {
        throw new ApiError(t('Changed elsewhere while you were editing.'), 412)
      }
      version = page.libraryVersion
      for (const item of page.items) found.set(item.key, item)
    }
    if (keys.some((key) => !found.has(key))) {
      throw new ApiError(t('Changed elsewhere while you were editing.'), 412)
    }
    return { libraryId: id, version: version!, items: keys.map((key) => found.get(key)!) }
  }

  /** Confirm this snapshot once. A 412 belongs to the person reviewing it. */
  async function mergeItems(
    snapshot: MergeSnapshot, master: string, fields: MergeValues, locale: string,
  ): Promise<void> {
    if (snapshot.libraryId !== libraryId.value) {
      throw new ApiError(t('Changed elsewhere while you were editing.'), 412)
    }
    if (!snapshot.items.some((item) => item.key === master)) {
      throw new ApiError('The master must belong to the reviewed selection', 400)
    }
    const answer = await request<{ items: ItemEnvelope[]; undo?: MergeUndoSnapshot }>(
      `/web/libraries/${snapshot.libraryId}/items/merge?locale=${encodeURIComponent(locale)}`, {
        method: 'POST', headers: { 'If-Unmodified-Since-Version': String(snapshot.version) },
        body: { master, others: snapshot.items.filter((item) => item.key !== master).map((item) => item.key), fields },
      },
    )
    offerUndo(snapshot.libraryId, answer.undo, t('Items merged.'))
    if (libraryId.value !== snapshot.libraryId) return
    for (const item of answer.items) seen(item.version)
    const keys = new Set(snapshot.items.map((item) => item.key))
    if (selection.value.length === keys.size && selection.value.every((key) => keys.has(key))) {
      await clearSelection()
    }
    // The write has committed. A failed refresh must not report it as a
    // failed merge or invite a second POST. The list retains its error state.
    await Promise.allSettled([afterItemWrite(), loadTags()])
  }

  /**
   * Put ``keys`` into collections, take them out of others, or both.
   *
   * One request however many rows, because that is one new library version and
   * one thing the reader did. The same call carries a selection of one, so
   * there is no second path for the ordinary case to drift away from.
   */
  async function fileItems(
    keys: string[],
    changes: { add?: string[]; remove?: string[] },
  ): Promise<void> {
    const id = libraryId.value
    if (id === null || !keys.length) return
    const body: Record<string, unknown> = { items: keys }
    if (changes.add?.length) body.addCollections = changes.add
    if (changes.remove?.length) body.removeCollections = changes.remove
    if (Object.keys(body).length === 1) return

    const answer = await request<{ undo: UndoSnapshot }>(`/web/libraries/${id}/items`, { method: 'PATCH', body })
    offerUndo(id, answer.undo, t('Items filed.'))
    if (libraryId.value === id) await Promise.allSettled([afterItemWrite()])
  }

  /** Move ``keys`` to the trash, or bring them back out. */
  async function trashItems(keys: string[], deleted = true): Promise<void> {
    const id = libraryId.value
    if (id === null || !keys.length) return
    // The trash is not edited, so what was just typed goes first.
    if (deleted) await writeEdits()
    const answer = await request<{ undo: UndoSnapshot }>(`/web/libraries/${id}/items`, {
      method: 'PATCH',
      body: { items: keys, deleted },
    })
    offerUndo(id, answer.undo, deleted ? t('Items moved to trash.') : t('Items restored.'))
    if (libraryId.value === id) await Promise.allSettled([afterItemWrite()])
  }

  /** The server's actual inverse, bound to the library and version it changed.
   *  A failed list refresh must never turn a committed write into a failed
   *  action or invite a repeat. Undo goes through the same rule after commit. */
  function offerUndo(
    id: number, snapshot: UndoSnapshot | MergeUndoSnapshot | null | undefined, message: string,
    afterUndo?: () => Promise<void>,
  ): void {
    if (!snapshot || (!('merge' in snapshot) && !snapshot.items.length)) return
    const toasts = useToastStore()
    toasts.show(message, {
      label: t('Undo'),
      run: async () => {
        try {
          await request(`/web/libraries/${id}/items/${'merge' in snapshot ? 'merge/undo' : 'undo'}`, {
            method: 'POST',
            headers: { 'If-Unmodified-Since-Version': String(snapshot.version) },
            ...('merge' in snapshot ? {} : { body: { items: snapshot.items } }),
          })
        } catch (thrown) {
          toasts.show(thrown instanceof ApiError && thrown.status === 412
            ? t('Undo is no longer available because the library changed.')
            : t('Could not undo the change.'))
          return
        }
        toasts.show(t('Change undone.'))
        const updates: Promise<void>[] = []
        if (libraryId.value === id) updates.push(afterItemWrite(), reloadChildren())
        if (afterUndo) updates.push(afterUndo())
        await Promise.allSettled(updates)
      },
    })
  }

  /** Remove ``keys`` for good. The server refuses this outside the trash, and
   *  refuses the whole selection if any one of them is outside it. */
  async function deleteItems(keys: string[]): Promise<void> {
    if (libraryId.value === null || !keys.length) return
    const named = new URLSearchParams({ itemKey: keys.join(',') })
    await request(`/web/libraries/${libraryId.value}/items?${named}`, { method: 'DELETE' })
    await afterItemWrite()
  }

  /** Empty the trash, and return how many items went. */
  async function emptyTrash(): Promise<number> {
    if (libraryId.value === null) return 0
    const payload = await request<{ deleted: number }>(
      `/web/libraries/${libraryId.value}/trash`,
      { method: 'DELETE' },
    )
    await afterItemWrite()
    return payload.deleted
  }

  /**
   * Read one item's notes and attachments, without opening it.
   *
   * `select` fetches these for the item in the detail pane; this is for the
   * one being published, which is whichever row was carried and need not be
   * the one on screen. The wizard has to know what it is offering to include
   * before it asks — a checkbox for files on an item that has none is a
   * question with no answer.
   */
  async function childrenOf(key: string): Promise<ItemEnvelope[]> {
    if (libraryId.value === null) return []
    const payload = await request<{ items: ItemEnvelope[] }>(
      `/web/libraries/${libraryId.value}/items/${key}/children`,
    )
    return payload.items
  }

  /**
   * Write one edit of ``key``, stating the version it replaces.
   *
   * The answer is the item as it now stands, and it goes straight into the
   * pane, the row and the children rather than through a reload of the whole
   * list: a field saved on every blur would otherwise cost three requests and
   * a redraw for a change the reader can already see.
   *
   * A stale version is refused with 412, and then the item is read again and
   * put on the page. Where what this edit writes is as it was -- somebody else
   * changed another field -- the edit is sent again on the new version, and
   * an edit that is an errand is worked out again by ``rebase``. Otherwise it
   * would write over their change, and that is the reader's decision: an
   * {@link EditConflict} says so, and nothing is written.
   */
  async function saveItem(
    key: string,
    changes: ItemChanges,
    options: SaveOptions = {},
  ): Promise<ItemEnvelope | null> {
    const library = options.on?.library ?? libraryId.value
    if (library === null) return null
    const current =
      options.on?.item ??
      (selected.value?.key === key ? selected.value : undefined) ??
      items.value.find((entry) => entry.key === key) ??
      children.value.find((entry) => entry.key === key)
    const send = async (body: ItemChanges, version: number | undefined) => {
      const answer = await request<ItemEnvelope>(`/web/libraries/${library}/items/${key}`, {
        method: 'PATCH',
        body: { ...body, version },
        ...(options.keepalive && { keepalive: true }),
      })
      // The page may have gone to another library, whose versions are its own.
      if (libraryId.value === library) put(answer)
      return answer
    }

    try {
      return await send(changes, current?.version)
    } catch (thrown) {
      if (!(thrown instanceof ApiError && thrown.status === 412)) throw thrown
    }

    const fresh = await request<ItemEnvelope>(`/web/libraries/${library}/items/${key}`)
    if (libraryId.value === library) put(fresh)
    if (options.rebase) {
      const again = options.rebase(fresh)
      return again ? send(again, fresh.version) : fresh
    }
    if (current && untouched(current, fresh, changes)) return send(changes, fresh.version)
    throw new EditConflict(fresh, changes)
  }

  /** Note that the page has read the library at ``version``. */
  function seen(version: number | undefined): void {
    if (version !== undefined && version > knownVersion.value) knownVersion.value = version
  }

  /** Replace every copy of an item the page holds with ``fresh``. */
  function put(fresh: ItemEnvelope): void {
    // An item's version is the library's at the write that last changed it,
    // so the page's own writes need no catching up with.
    seen(fresh.version)
    if (selected.value?.key === fresh.key) selected.value = fresh
    const row = items.value.findIndex((entry) => entry.key === fresh.key)
    if (row >= 0) items.value[row] = fresh
    const child = children.value.findIndex((entry) => entry.key === fresh.key)
    if (child >= 0) children.value[child] = fresh
  }

  /**
   * Read the items ``item`` names as related, in this library.
   *
   * The desktop's rules: a key is taken from each `dc:relation` and looked up
   * here, one that is not found is passed over, and a related item in the
   * trash is left out unless ``item`` is in the trash itself.
   */
  async function relatedOf(item: ItemEnvelope): Promise<ItemEnvelope[]> {
    const keys = relatedKeys(item)
    if (libraryId.value === null || !keys.length) return []
    const scopes = item.data.deleted ? ['all', 'trash'] : ['all']
    const found: ItemEnvelope[] = []
    for (let start = 0; start < keys.length; start += RELATED_BATCH) {
      const itemKey = keys.slice(start, start + RELATED_BATCH).join(',')
      for (const scope of scopes) {
        const params = new URLSearchParams({ scope, itemKey, limit: String(RELATED_BATCH) })
        const payload = await request<{ items: ItemEnvelope[] }>(
          `/web/libraries/${libraryId.value}/items?${params}`,
        )
        found.push(...payload.items)
      }
    }
    return found
  }

  /** Items whose title, creators or text match ``text``, for the Related
   *  section's search. Children too, since a note can be related. */
  async function findItems(text: string): Promise<ItemEnvelope[]> {
    if (libraryId.value === null || !text.trim()) return []
    const params = new URLSearchParams({ scope: 'all', q: text.trim(), sort: 'title', limit: '20' })
    const payload = await request<{ items: ItemEnvelope[] }>(
      `/web/libraries/${libraryId.value}/items?${params}`,
    )
    return payload.items
  }

  /**
   * Relate ``key`` to ``others``, or take one such link off again.
   *
   * Both sides are written by the server in one version, as the desktop's
   * related box writes both; each item comes back and replaces the page's copy.
   */
  async function relateItems(key: string, others: string[]): Promise<void> {
    const id = libraryId.value
    if (id === null || !others.length) return
    const payload = await request<{ items: ItemEnvelope[] }>(
      `/web/libraries/${libraryId.value}/items/${key}/related`,
      { method: 'POST', body: { items: others } },
    )
    if (libraryId.value === id) payload.items.forEach(put)
  }

  async function unrelateItems(key: string, other: string): Promise<void> {
    const id = libraryId.value
    if (id === null) return
    const payload = await request<{ items: ItemEnvelope[] }>(
      `/web/libraries/${id}/items/${key}/related/${other}`,
      { method: 'DELETE' },
    )
    if (libraryId.value === id) payload.items.forEach(put)
  }

  /**
   * Make an empty item of ``itemType`` and open it.
   *
   * Filed into the collection being shown, as the desktop files a new item
   * into the selected collection. The list is read again, since that is where
   * the new item has to appear, and the item opens in the pane even where the
   * view would not list it.
   */
  async function createItem(
    itemType: string,
    options: { parentItem?: string; link?: { url: string; title: string } } = {},
  ): Promise<ItemEnvelope | null> {
    const id = libraryId.value
    if (id === null) return null
    const body: Record<string, unknown> = { itemType }
    // A web link is the one attachment made here, and comes with its address.
    if (options.link) Object.assign(body, { linkMode: 'linked_url', ...options.link })
    // A child is filed by its parent, so only an item on its own goes into
    // the collection being shown.
    if (options.parentItem) body.parentItem = options.parentItem
    else if (collectionKey.value) body.collections = [collectionKey.value]
    const fresh = await request<ItemEnvelope>(`/web/libraries/${libraryId.value}/items`, {
      method: 'POST',
      body,
    })
    if (libraryId.value !== id) return fresh
    await Promise.all([refresh(), loadCollections()])
    // Left while the list was being read: opened now, it would be edited there.
    if (libraryId.value !== id) return fresh
    await select(items.value.find((entry) => entry.key === fresh.key) ?? fresh)
    return fresh
  }

  /**
   * Put ``files`` into the library as attachments, one after another.
   *
   * Under ``parentItem`` when one is named, otherwise on their own in
   * ``collection``. Each is its own request and its own new version, because
   * each is a file on its own way up: one that fails or is cancelled leaves
   * the others standing, and the uploads panel says which. A file larger than
   * the server takes is not sent at all.
   *
   * The titles are the desktop's (see `attachmentTitles`), worked out against
   * the item's children as they stand. The list and the open item are read
   * again once, after the last, the way a change made elsewhere is: a file
   * goes up while the reader does something else, which stays as it is.
   */
  async function uploadFiles(
    files: File[],
    place: { parentItem?: string | null; collection?: string | null } = {},
  ): Promise<ItemEnvelope[]> {
    if (libraryId.value === null || !files.length) return []
    const id = libraryId.value
    const uploads = useUploadStore()
    const limit = library.value?.maxUploadBytes ?? Infinity
    const parent = place.parentItem ?? null
    const siblings = parent
      ? selected.value?.key === parent
        ? children.value
        : await childrenOf(parent)
      : null
    const titles = attachmentTitles(files, siblings, t)

    const made: ItemEnvelope[] = []
    for (const [index, file] of files.entries()) {
      if (file.size > limit) {
        uploads.refuse(
          file.name,
          t('Larger than the {size} this server accepts', { size: formatBytes(limit) }),
        )
        continue
      }
      const params = new URLSearchParams({ filename: file.name, mtime: String(file.lastModified) })
      const title = titles[index]
      if (title) params.set('title', title)
      if (parent) params.set('parentItem', parent)
      else if (place.collection) params.set('collections', place.collection)
      try {
        const answer = await uploads.track(file.name, file.size, (progress, signal) =>
          upload<ItemEnvelope>(`/web/libraries/${id}/attachments?${params}`, file, {
            onProgress: progress,
            signal,
          }),
        )
        if (answer) {
          if (libraryId.value === id) seen(answer.version)
          made.push(answer)
        }
      } catch {
        // Shown on the uploads panel, which keeps it until it is dismissed.
      }
    }
    if (made.length && libraryId.value === id) await catchUp(knownVersion.value)
    return made
  }

  /**
   * Put ``file`` on ``item`` in place of the file it holds.
   *
   * Stating the digest being replaced, as a syncing client does: if another
   * client replaced the file meanwhile, the server refuses rather than write
   * over it, and the item is read again so the reader sees the file that is
   * there now before deciding again.
   */
  async function replaceFile(item: ItemEnvelope, file: File): Promise<ItemEnvelope | null> {
    if (libraryId.value === null) return null
    const id = libraryId.value
    const limit = library.value?.maxUploadBytes ?? Infinity
    const uploads = useUploadStore()
    if (file.size > limit) {
      uploads.refuse(
        file.name,
        t('Larger than the {size} this server accepts', { size: formatBytes(limit) }),
      )
      return null
    }
    const md5 = typeof item.data.md5 === 'string' && item.data.md5 ? item.data.md5 : null
    const headers: Record<string, string> = md5 ? { 'If-Match': md5 } : { 'If-None-Match': '*' }
    const params = new URLSearchParams({ filename: file.name, mtime: String(file.lastModified) })
    try {
      const answer = await uploads.track(file.name, file.size, async (progress, signal) => {
        try {
          return await upload<ItemEnvelope>(
            `/web/libraries/${id}/items/${item.key}/file?${params}`,
            file,
            { method: 'PUT', headers, onProgress: progress, signal },
          )
        } catch (thrown) {
          if (thrown instanceof ApiError && thrown.status === 412) {
            const fresh = await request<ItemEnvelope>(`/web/libraries/${id}/items/${item.key}`)
            if (libraryId.value === id) put(fresh)
            throw new Error(t('The file was replaced elsewhere first. This is the new one.'))
          }
          throw thrown
        }
      })
      if (answer && libraryId.value === id) put(answer)
      return answer
    } catch {
      // Shown on the uploads panel.
      return null
    }
  }

  /** Read the open item's notes and attachments again, as they now stand. */
  async function reloadChildren(): Promise<void> {
    const key = selected.value?.key
    if (!key) return
    const fresh = await childrenOf(key)
    if (selected.value?.key === key) children.value = fresh
  }

  /** Put ``key`` into My Publications on the terms the wizard collected. */
  async function publishItem(
    key: string,
    terms: {
      includeFiles: boolean
      includeNotes: boolean
      license: string | null
      keepRights: boolean
    },
  ): Promise<void> {
    if (libraryId.value === null) return
    await request(`/web/libraries/${libraryId.value}/publications/items/${key}`, {
      method: 'PUT',
      body: terms,
    })
    await afterItemWrite()
  }

  /**
   * Take ``key`` out of My Publications, with its children.
   *
   * The item stays in the library and keeps everything it holds; only its
   * place in the published list goes. The list is read again all the same,
   * because in the My Publications view that place *is* the row.
   */
  async function unpublishItem(key: string): Promise<void> {
    if (libraryId.value === null) return
    await request(`/web/libraries/${libraryId.value}/publications/items/${key}`, {
      method: 'DELETE',
    })
    await afterItemWrite()
  }

  /**
   * Copy ``keys`` into another library, optionally into a collection there.
   *
   * Nothing on screen changes: the library being read is the one the items came
   * from, and it is untouched. Only its version in `libraries` is stale
   * afterwards, so that is read again.
   */
  async function copyItems(
    keys: string[],
    target: number,
    collection?: string | null,
  ): Promise<void> {
    const source = libraryId.value
    if (source === null || !keys.length) return
    const body: Record<string, unknown> = { items: keys, library: target }
    if (collection) body.collection = collection

    const answer = await request<{ undo: UndoSnapshot | null }>(
      `/web/libraries/${source}/items/copy`, { method: 'POST', body },
    )
    if (answer.undo?.items.length) offerUndo(target, answer.undo, t('Copied'), refreshLibraries)
    else useToastStore().show(t('Copied'))
    // The copy committed even if a subsequent read fails. If navigation
    // overtook it, refresh the destination the person has already opened.
    const updates = [refreshLibraries()]
    if (libraryId.value === target) updates.push(afterItemWrite(), reloadChildren())
    await Promise.allSettled(updates)
  }

  /** Read the open item again, so a pane showing the old name stops. */
  async function reloadSelected(): Promise<void> {
    const key = selected.value?.key
    const id = libraryId.value
    if (!key || id === null) return

    try {
      const fresh = await request<ItemEnvelope>(`/web/libraries/${id}/items/${key}`)
      if (libraryId.value !== id) return
      // The reader may have opened another item, which stays open.
      if (selected.value?.key === key) selected.value = fresh
      const index = items.value.findIndex((entry) => entry.key === key)
      if (index >= 0) items.value[index] = fresh
    } catch {
      // The pane keeps what it has. It is one stale line in a list of fields,
      // against a failure the reader can do nothing about.
    }
  }

  async function loadItems({ append = false } = {}): Promise<void> {
    if (libraryId.value === null) return

    itemsRequest?.abort()
    const controller = new AbortController()
    itemsRequest = controller

    loading.value = true
    try {
      const payload = await request<{
        total: number
        items: ItemEnvelope[]
        libraryVersion?: number
        groups?: string[][]
        totalGroups?: number
      }>(itemsUrl(), {
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      if (append && payload.groups && payload.libraryVersion !== listingVersion) {
        // Membership or ordering may have changed between pages. Start again
        // instead of appending an inconsistent slice or silently losing a group.
        await refresh()
        return
      }
      items.value = append ? [...items.value, ...payload.items] : payload.items
      duplicateGroups.value = append
        ? [...duplicateGroups.value, ...(payload.groups ?? [])] : payload.groups ?? []
      totalGroups.value = payload.totalGroups ?? null
      listingVersion = payload.libraryVersion
      total.value = payload.total
      seen(payload.libraryVersion)
      failure.value = null
    } catch (thrown) {
      if (controller.signal.aborted) return
      failure.value = thrown instanceof Error ? thrown.message : String(thrown)
    } finally {
      if (itemsRequest === controller) {
        itemsRequest = null
        loading.value = false
      }
    }
  }

  /** Re-run the query from the first page, which every filter change needs. */
  async function refresh(): Promise<void> {
    start.value = 0
    await loadItems()
  }

  async function loadMore(): Promise<void> {
    if (!hasMore.value || loading.value) return
    start.value = scope.value === 'duplicates' && totalGroups.value !== null
      ? duplicateGroups.value.length : items.value.length
    await loadItems({ append: true })
  }

  async function selectScope(next: Scope): Promise<void> {
    scope.value = next
    collectionKey.value = null
    selection.value = []
    anchor.value = null
    selected.value = null
    await refresh()
  }

  async function selectCollection(key: string | null): Promise<void> {
    collectionKey.value = key
    if (key) scope.value = 'top'
    selection.value = []
    anchor.value = null
    selected.value = null
    await refresh()
  }

  async function toggleTag(tag: string): Promise<void> {
    selectedTags.value = selectedTags.value.includes(tag)
      ? selectedTags.value.filter((entry) => entry !== tag)
      : [...selectedTags.value, tag]
    await refresh()
  }

  async function setSearch(text: string): Promise<void> {
    search.value = text
    await refresh()
  }

  /** Sort by a column, reversing it when it is already the one in use. */
  async function sortBy(field: string): Promise<void> {
    if (sort.value === field) {
      direction.value = direction.value === 'asc' ? 'desc' : 'asc'
    } else {
      sort.value = field
      direction.value = field.startsWith('date') ? 'desc' : 'asc'
    }
    await refresh()
  }

  /**
   * Pick out one row and nothing else, which is what an ordinary click means.
   *
   * The anchor moves here and only here: a range is measured from the last row
   * chosen outright, so Shift-clicking twice from the same starting row grows
   * and shrinks one range rather than walking the anchor along behind it.
   */
  async function select(item: ItemEnvelope | null): Promise<void> {
    const group = scope.value === 'duplicates' && item
      ? duplicateGroups.value.find((keys) => keys.includes(item.key)) : undefined
    if (group) {
      selection.value = [...group]
      anchor.value = item!.key
      await open(null)
      return
    }
    await inspectItem(item)
  }

  /** Explicit individual inspection, also available from a duplicate group. */
  async function inspectItem(item: ItemEnvelope | null): Promise<void> {
    selection.value = item ? [item.key] : []
    anchor.value = item?.key ?? null
    await open(item)
  }

  /**
   * Add a row to the selection, or take it out again.
   *
   * The detail pane follows: back to one row and it describes that row, more
   * than one and there is no single row to describe.
   */
  async function toggleSelected(item: ItemEnvelope): Promise<void> {
    if (scope.value === 'duplicates') {
      const group = duplicateGroups.value.find((keys) => keys.includes(item.key))
      if (group && !selection.value.some((key) => group.includes(key))) {
        await select(item)
        return
      }
    }
    selection.value = selection.value.includes(item.key)
      ? selection.value.filter((key) => key !== item.key)
      : [...selection.value, item.key]
    anchor.value = item.key
    await followSelection()
  }

  /**
   * Everything between the anchor and ``item``, inclusive.
   *
   * Replacing the selection rather than adding to it, which is what a range
   * means: Shift-clicking a nearer row shrinks the range instead of leaving the
   * rows beyond it picked out with nothing on screen saying why.
   */
  async function extendSelection(item: ItemEnvelope): Promise<void> {
    const from = items.value.findIndex((entry) => entry.key === anchor.value)
    const to = items.value.findIndex((entry) => entry.key === item.key)
    if (to < 0) return
    if (from < 0) {
      await select(item)
      return
    }

    const [first, last] = from <= to ? [from, to] : [to, from]
    selection.value = items.value.slice(first, last + 1).map((entry) => entry.key)
    await followSelection()
  }

  /** Every row loaded. Not every row there is: the list pages, and a promise to
   *  act on what has not been fetched is one the interface cannot keep. */
  async function selectAll(): Promise<void> {
    if (scope.value === 'duplicates' && duplicateGroups.value.length) {
      const group = duplicateGroups.value.find((keys) => selection.value.some((key) => keys.includes(key)))
        ?? duplicateGroups.value[0]!
      await select(items.value.find((item) => item.key === group[0])!)
      return
    }
    selection.value = items.value.map((entry) => entry.key)
    anchor.value = items.value.length ? items.value[0].key : null
    await followSelection()
  }

  async function clearSelection(): Promise<void> {
    selection.value = []
    anchor.value = null
    await open(null)
  }

  /** Open the one row picked out, or close the pane when there is not one. */
  async function followSelection(): Promise<void> {
    const keys = selectionKeys.value
    if (keys.length !== 1) {
      await open(null)
      return
    }
    if (selected.value?.key === keys[0]) return
    await open(items.value.find((entry) => entry.key === keys[0]) ?? null)
  }

  async function open(item: ItemEnvelope | null): Promise<void> {
    selected.value = item
    children.value = []
    if (!item || libraryId.value === null) return

    childrenRequest?.abort()
    const controller = new AbortController()
    childrenRequest = controller
    try {
      const payload = await request<{ items: ItemEnvelope[] }>(
        `/web/libraries/${libraryId.value}/items/${item.key}/children`,
        { signal: controller.signal },
      )
      // The selection may have moved on while this was in flight.
      if (selected.value?.key === item.key) {
        children.value = payload.items
      }
    } catch {
      // A detail pane without its child list is still useful; the list itself
      // reports anything that stops the library loading.
    } finally {
      if (childrenRequest === controller) childrenRequest = null
    }
  }

  function fileUrl(key: string, { download = false } = {}): string {
    const suffix = download ? '?download=true' : ''
    // Encoded: a note names its images by a key anybody in the group wrote, and
    // an unencoded one could point the reader's browser at any path here.
    return `/web/libraries/${libraryId.value}/items/${encodeURIComponent(key)}/file${suffix}`
  }

  /*
   * Following the library open on the page, so that a change made elsewhere
   * -- a desktop syncing, a colleague in the same group -- reaches it.
   *
   * The feed says only that the library has a new version; what changed is
   * read the ordinary way. A version the page has already seen is its own
   * write, or one it has read, and is passed over. A burst of them is read
   * once, a moment after the last.
   */
  function follow(): void {
    unfollow()
    if (libraryId.value === null || typeof EventSource === 'undefined') return
    const id = libraryId.value
    const source = new EventSource(`/web/libraries/${id}/events`)
    source.addEventListener('version', (event) => {
      const version = Number(JSON.parse((event as MessageEvent<string>).data).version)
      if (libraryId.value !== id || !(version > knownVersion.value)) return
      clearTimeout(catchUpTimer)
      catchUpTimer = setTimeout(() => {
        if (version > knownVersion.value) void catchUp(version)
      }, CATCH_UP_DELAY)
    })
    feed = source
  }

  function unfollow(): void {
    clearTimeout(catchUpTimer)
    feed?.close()
    feed = null
  }

  /**
   * Read again what the page shows, after the library moved to ``version``.
   *
   * As many rows as are shown, not the first page: a list somebody has paged
   * through should not fold back to fifty because a colleague saved. The open
   * item is read again and stays open even if it has left the list -- it was
   * changed under the reader, not by them, and closing it would lose their
   * place; only an item that no longer exists closes. What is being typed is
   * not touched: the panes keep their drafts and compare on saving.
   */
  async function catchUp(version: number): Promise<void> {
    if (libraryId.value === null) return
    const id = libraryId.value
    const view = viewParams().toString()
    // The duplicates are paged by group, so that none is cut in two.
    const grouped = scope.value === 'duplicates'
    const wanted = Math.max(grouped ? duplicateGroups.value.length : items.value.length, PAGE_SIZE)
    const rows: ItemEnvelope[] = []
    const groups: string[][] = []
    let count = total.value
    let groupCount: number | null = null
    let read: number | undefined
    try {
      for (let at = 0; at < wanted; at += RELATED_BATCH) {
        const params = viewParams()
        if (grouped) params.set('grouped', 'true')
        params.set('limit', String(Math.min(RELATED_BATCH, wanted - at)))
        params.set('start', String(at))
        const payload = await request<{
          total: number
          items: ItemEnvelope[]
          libraryVersion?: number
          groups?: string[][]
          totalGroups?: number
        }>(`/web/libraries/${id}/items?${params}`)
        rows.push(...payload.items)
        groups.push(...(payload.groups ?? []))
        count = payload.total
        groupCount = payload.totalGroups ?? null
        read = payload.libraryVersion
        if ((grouped ? (payload.groups ?? []) : payload.items).length < RELATED_BATCH) break
      }
      // The reader may have moved on meanwhile, and what they asked for since
      // is newer than this.
      if (libraryId.value !== id || viewParams().toString() !== view) return
      seen(version)
      items.value = rows
      total.value = count
      duplicateGroups.value = groups
      totalGroups.value = groupCount
      listingVersion = read
      start.value = Math.max(0, rows.length - PAGE_SIZE)
      // A note or attachment is open without being a row, and a row may have
      // moved past the last one shown; the pane is there while its item is
      // picked out.
      selection.value = selected.value ? [selected.value.key] : selectionKeys.value
      await Promise.all([loadCollections(), loadTags(), catchUpSelected()])
    } catch {
      // The next change, or the next action, reads it again.
    }
  }

  async function catchUpSelected(): Promise<void> {
    const key = selected.value?.key
    if (!key || libraryId.value === null) return
    const id = libraryId.value
    try {
      const [fresh, kids] = await Promise.all([
        request<ItemEnvelope>(`/web/libraries/${id}/items/${key}`),
        request<{ items: ItemEnvelope[] }>(`/web/libraries/${id}/items/${key}/children`),
      ])
      if (libraryId.value !== id || selected.value?.key !== key) return
      put(fresh)
      children.value = kids.items
    } catch (thrown) {
      if (thrown instanceof ApiError && thrown.status === 404 && selected.value?.key === key) {
        selection.value = selection.value.filter((entry) => entry !== key)
        selected.value = null
        children.value = []
      }
    }
  }

  function reset(): void {
    // What is still on its way was asked for by the account that has gone.
    signOuts += 1
    itemsRequest?.abort()
    childrenRequest?.abort()
    unfollow()
    knownVersion.value = 0
    libraries.value = []
    libraryId.value = null
    collections.value = []
    tags.value = []
    tagColors.value = []
    items.value = []
    selection.value = []
    anchor.value = null
    selected.value = null
    children.value = []
    total.value = 0
    start.value = 0
    failure.value = null
  }

  return {
    libraries,
    libraryId,
    library,
    collections,
    collectionKey,
    collectionName,
    selectedCollection,
    pathTo,
    tags,
    tagColors,
    selectedTags,
    items,
    duplicateGroups,
    total,
    scope,
    search,
    sort,
    direction,
    selection,
    selectedItems,
    selectionKeys,
    selected,
    children,
    loading,
    failure,
    hasMore,
    writable,
    permission,
    filesEditable,
    viewerId,
    changeable,
    removable,
    selectionChangeable,
    selectionRemovable,
    loadLibraries,
    openLibrary,
    loadCollections,
    createCollection,
    updateCollection,
    deleteCollection,
    loadTags,
    findTags,
    renameTag,
    loadItems,
    loadMore,
    fileItems,
    trashItems,
    deleteItems,
    emptyTrash,
    prepareMerge,
    mergeItems,
    copyItems,
    childrenOf,
    saveItem,
    createItem,
    uploadFiles,
    replaceFile,
    reloadChildren,
    relatedOf,
    findItems,
    relateItems,
    unrelateItems,
    publishItem,
    unpublishItem,
    refresh,
    selectScope,
    selectCollection,
    toggleTag,
    setSearch,
    sortBy,
    select,
    inspectItem,
    toggleSelected,
    extendSelection,
    selectAll,
    clearSelection,
    fileUrl,
    exportUrl,
    follow,
    unfollow,
    catchUp,
    knownVersion,
    reset,
  }
})
