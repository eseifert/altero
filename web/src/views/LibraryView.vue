<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import AppIcon from '@/components/AppIcon.vue'
import { placesFor } from '@/collectionplaces'
import AppButton from '@/components/AppButton.vue'
import CollectionDialog from '@/components/CollectionDialog.vue'
import CollectionSettingsDialog from '@/components/CollectionSettingsDialog.vue'
import ShareDialog from '@/components/ShareDialog.vue'
import CollectionTree from '@/components/CollectionTree.vue'
import ConfirmBox from '@/components/ConfirmBox.vue'
import ExportDialog from '@/components/ExportDialog.vue'
import ItemDestinationDialog from '@/components/ItemDestinationDialog.vue'
import ItemDetail from '@/components/ItemDetail.vue'
import ItemSelection from '@/components/ItemSelection.vue'
import DuplicateGroups from '@/components/DuplicateGroups.vue'
import MergePane from '@/components/MergePane.vue'
import ModalTransition from '@/components/ModalTransition.vue'
import ItemTypeIcon from '@/components/ItemTypeIcon.vue'
import NewItemMenu from '@/components/NewItemMenu.vue'
import AppMenu, { type MenuEntry } from '@/components/AppMenu.vue'
import PublicationsDialog from '@/components/PublicationsDialog.vue'
import ShortcutSheet from '@/components/ShortcutSheet.vue'
import RightsDialog from '@/components/RightsDialog.vue'
import SidebarIcon from '@/components/SidebarIcon.vue'
import PaneSplitter from '@/components/PaneSplitter.vue'
import TagPill from '@/components/TagPill.vue'
import UploadProgress from '@/components/UploadProgress.vue'
import WebLinkDialog from '@/components/WebLinkDialog.vue'
import { useCarry } from '@/dragging'
import { useFileDrop } from '@/filedrop'
import { useRowTransitions } from '@/rowtransitions'
import { exportable } from '@/exportformats'
import { COMPACT, NARROW, useBackCloses, useDrawer, useMedia } from '@/layout'
import { fieldLabel, loadLabels, titleField } from '@/items/labels'
import { getItemTitle } from '@/items/titles'
import { colorIndex, compareTags } from '@/items/tags'
import { libraryLabel } from '@/librarylabel'
import { DETAIL, readWidth, SIDEBAR, storeWidth, type PaneWidth } from '@/panewidths'
import { useAuthStore } from '@/stores/auth'
import {
  EditConflict,
  useLibraryStore,
  type CollectionNode,
  type ItemChanges,
  type ItemEnvelope,
  type MergeSnapshot,
  type MergeValues,
  type SaveOptions,
  type TagEntry,
} from '@/stores/library'
import { useLocaleStore } from '@/stores/locale'
import { useShareStore } from '@/stores/shares'

const { t, locale } = useI18n()

const library = useLibraryStore()
const locales = useLocaleStore()
const shares = useShareStore()
const itemsHeading = useTemplateRef<HTMLHeadingElement>('itemsHeading')
const { leaving: leavingRows, beforeLeave: retireRow, afterLeave: releaseRow } = useRowTransitions(
  () => itemsHeading.value?.focus(),
)
const leavingGroups = ref(0)
const duplicateInspection = ref(false)
const duplicateMaster = ref<string | null>(null)
const activeDuplicateGroup = computed(() => library.scope === 'duplicates'
  ? library.duplicateGroups.find((keys) => library.selection.some((key) => keys.includes(key))) : undefined)
const duplicateReviewKeys = computed(() => activeDuplicateGroup.value ?? library.selectionKeys)
const overviewItems = computed(() => {
  if (library.scope !== 'duplicates' || !library.duplicateGroups.length) return library.items
  const byKey = new Map(library.items.map((item) => [item.key, item]))
  return library.duplicateGroups.flatMap((keys) => {
    const ordered = duplicateMaster.value && keys.includes(duplicateMaster.value)
      ? [duplicateMaster.value, ...keys.filter((key) => key !== duplicateMaster.value)] : keys
    return ordered.map((key) => byKey.get(key)).filter((item): item is ItemEnvelope => Boolean(item))
  })
})
watch(() => `${library.libraryId}:${library.scope}`, () => {
  duplicateInspection.value = false
  duplicateMaster.value = null
})

async function activateDuplicate(item: ItemEnvelope) {
  duplicateInspection.value = false
  await library.select(item)
}

async function closeMergeReview() {
  const key = activeDuplicateGroup.value?.[0]
  await library.clearSelection()
  if (key) {
    focusKey.value = key
    await nextTick()
    document.querySelector<HTMLElement>(`[data-row="${CSS.escape(key)}"]`)?.focus()
  }
}

async function inspectDuplicate(key: string) {
  const item = library.items.find((item) => item.key === key)
  if (!item) return
  duplicateInspection.value = true
  await library.inspectItem(item)
}

const detailOrigin = ref<{ libraryId: number; parent: ItemEnvelope; childKey: string } | null>(null)
watch(
  [() => library.libraryId, () => library.selected],
  ([id, item], [previousId, previous]) => {
    if (id !== null && id === previousId && item && previous && item.data.parentItem === previous.key) {
      detailOrigin.value = { libraryId: id, parent: previous, childKey: item.key }
    } else if (detailOrigin.value && (id !== detailOrigin.value.libraryId || item?.key !== detailOrigin.value.childKey)) {
      detailOrigin.value = null
    }
  },
)

async function closeItemDetail() {
  const origin = detailOrigin.value
  if (origin && origin.libraryId === library.libraryId && origin.childKey === library.selected?.key) {
    detailOrigin.value = null
    const parent = library.items.find((item) => item.key === origin.parent.key) ?? origin.parent
    await library.inspectItem(parent)
    await nextTick()
    detailPane.value?.focus()
    return
  }
  if (duplicateInspection.value && activeDuplicateGroup.value) {
    duplicateInspection.value = false
    const item = library.items.find((item) => item.key === activeDuplicateGroup.value?.[0])
    if (item) await library.select(item)
  } else {
    duplicateInspection.value = false
    await library.select(null)
  }
}

async function mergeSelection(snapshot: MergeSnapshot, master: string, fields: MergeValues) {
  const groupIndex = library.duplicateGroups.findIndex((keys) => keys.includes(master))
  await library.mergeItems(snapshot, master, fields, locales.active)
  if (snapshot.libraryId === library.libraryId && groupIndex >= 0 && !library.selection.length) {
    const next = library.duplicateGroups[Math.min(groupIndex, library.duplicateGroups.length - 1)]?.[0]
    if (next) {
      focusKey.value = next
      await nextTick()
      document.querySelector<HTMLElement>(`[data-row="${CSS.escape(next)}"]`)?.focus()
    }
  }
}
/* The account's own username, which is what its public page is addressed by,
   and its id, which is the only thing a member restricted to their own items
   can be compared against -- `createdByUser` on an item is an id. What may be
   *done* to a library is still the server's answer and not this one's; this
   decides only whether to draw a control the server would refuse. */
const auth = useAuthStore()

/** Columns the list offers, named by the field each one asks the server to sort by. */
const COLUMN_FIELDS = ['title', 'creator', 'date']

/** How many rows stand in for the items while they load: about a screen. */
const SKELETON_ROWS = 8

/* The schema names the columns, so a heading is the word the detail pane and
   Zotero itself use for the same thing, in whatever language is in force.
   `creator` is a creator type rather than a field, which is what the column
   holds: one item's authors, editors or directors under one heading. */
const columns = computed(() =>
  COLUMN_FIELDS.map((field) => ({ field, label: fieldLabel(field) })),
)

const searchText = ref('')
let searchTimer: ReturnType<typeof setTimeout> | undefined

/*
 * The widths the reader last chose, for the two columns that have a choice.
 *
 * The layout follows a drag frame by frame; the store does not. One drag is
 * dozens of updates and a single decision, and `localStorage` is synchronous,
 * so the writing waits out a pause exactly as the search field does.
 */
const sidebarWidth = ref(readWidth(SIDEBAR))
const detailWidth = ref(readWidth(DETAIL))

/** Per pane: the pause that is running, and the width it is about to store. */
const widthTimers = new Map<string, { timer: ReturnType<typeof setTimeout>; width: number }>()

/* A ref cannot be passed in from the template -- it arrives unwrapped, as the
   number it holds -- so the two panes get a setter each over one debounce. */
function remember(pane: PaneWidth, width: number): void {
  clearTimeout(widthTimers.get(pane.key)?.timer)
  widthTimers.set(pane.key, {
    width,
    timer: setTimeout(() => {
      widthTimers.delete(pane.key)
      storeWidth(pane, width)
    }, 250),
  })
}

/*
 * Nothing this screen started outlives it.
 *
 * Both pauses here are a quarter of a second long, which is ample time to leave
 * the screen in: a search typed and then navigated away from would run its
 * query against a library nobody is looking at any more, and the width from a
 * drag that had not settled would be lost. So the search is dropped and the
 * widths are written out at once -- the difference being that one is a
 * question about what to show and the other is a decision already made.
 *
 * In the tests this is what stops a timer from one test firing during the
 * next: the store write it carried made the earlier test's Pinia active again,
 * and the next test's `useStore()` then handed back a store its own component
 * had never heard of. See the note in `src/test-setup.ts`.
 */
onBeforeUnmount(() => {
  clearTimeout(searchTimer)
  for (const [key, pending] of widthTimers) {
    clearTimeout(pending.timer)
    storeWidth(key === SIDEBAR.key ? SIDEBAR : DETAIL, pending.width)
  }
  widthTimers.clear()
  library.unfollow()
})

// Collapsing the sidebar leaves the current library and item panes alone.
const expandedLibraryId = ref<number | null>(library.libraryId)

/* Changes made elsewhere reach whichever library is open. */
watch(
  () => library.libraryId,
  (id) => {
    expandedLibraryId.value = id
    library.follow()
  },
  { immediate: true },
)

function resizeSidebar(width: number): void {
  sidebarWidth.value = width
  remember(SIDEBAR, width)
}

function resizeDetail(width: number): void {
  detailWidth.value = width
  remember(DETAIL, width)
}

/* The detail pane exists only when there is something in it. An empty third
   column would take a fifth of the width to say nothing, and the item list is
   what the width is for. With more than one row picked out it holds a count and
   the errands rather than an item's fields -- see `ItemSelection`. */
const showDetail = computed(() => library.selection.length > 0 && library.libraryId !== null)

/*
 * A list can be empty for half a dozen reasons and only one of them is "this
 * server has not been synced to". Telling somebody who has just searched, or
 * opened an empty collection, to go and point Zotero at this server reads as
 * though their sync had failed, so the advice is kept for the one case it
 * answers: a library nothing has ever been put into.
 *
 * The filters come first because they are the reader's own doing and the
 * quickest thing to undo, and both are named when both are on -- clearing
 * either one alone may well leave the list just as empty.
 */
const emptyMessage = computed(() => {
  const searching = library.search.trim().length > 0
  const tagged = library.selectedTags.length > 0
  if (searching && tagged) return t('No items match this search and the selected tags.')
  if (searching) return t('No items match this search.')
  if (tagged) return t('No items carry the selected tags.')

  if (library.scope === 'trash') return t('The trash is empty.')
  if (library.scope === 'publications')
    return t('Nothing in this library has been published yet.')
  if (library.scope === 'recentlyread') return t('Nothing has been read here lately.')
  if (library.scope === 'duplicates') return t('No two items here look like the same work.')
  if (library.scope === 'unfiled') return t('Everything here is filed in a collection.')
  if (library.collectionKey) return t('This collection is empty.')
  /* A group fills up when a member syncs into it, and that member need not be
     whoever is reading this -- nor, in a read-only group, can it be. */
  if (library.library?.type === 'group') return t('Nothing has been added to this group yet.')
  return t('Nothing here yet. Point the Zotero desktop app at this server and sync.')
})

/* What the middle pane is headed with: the row the sidebar has selected, in
   the same words the sidebar used for it. It named the account before the
   sidebar started calling the personal library "My Library", so the two
   disagreed about what was being shown. */
const heading = computed(() => {
  if (library.collectionName) return library.collectionName
  /* Keep message keys literal so catalog maintainers can find their callers. */
  switch (library.scope) {
    case 'trash':
      return t('Trash')
    case 'all':
      return t('All items')
    case 'publications':
      return t('My Publications')
    case 'recentlyread':
      return t('Recently Read')
    case 'duplicates':
      return t('Duplicate Items')
    case 'unfiled':
      return t('Unfiled Items')
  }
  return library.library ? libraryLabel(library.library) : t('Library')
})

/* The display names are per language, and the account can change its language
   while the library is open, so they follow the interface rather than the
   browser. `active` is the tag the schema is asked for, not `formatting`: both
   name a territory where one matters, but only `active` names the one whose
   words are on screen, so a heading cannot say `Bin` while the schema answers
   in American English. */
watch(
  () => locales.active,
  (tag) => void loadLabels(tag),
  { immediate: true },
)

onMounted(async () => {
  /* Who is reading, for the one question the store cannot answer without it:
     a member restricted to their own items is compared against `createdByUser`,
     which is an account id. */
  library.viewerId = auth.user?.id ?? null
  try {
    await library.loadLibraries()
  } catch (thrown) {
    library.failure = thrown instanceof Error ? thrown.message : String(thrown)
  }
})

/* Typing runs a query per keystroke otherwise, and the search reaches the
   database. A short pause is enough to make it one query per phrase. */
watch(searchText, (value) => {
  clearTimeout(searchTimer)
  if (value === library.search) return
  searchTimer = setTimeout(() => library.setSearch(value), 250)
})

/* Another library opens with no search, so the field says so too. A term typed
   just before belongs to the library it was typed in. */
watch(
  () => library.libraryId,
  () => {
    clearTimeout(searchTimer)
    searchText.value = ''
    searching.value = false
  },
)

const searchField = useTemplateRef<HTMLInputElement>('searchField')

/*
 * Whether the search is open, which is whether it is a field or a glyph.
 *
 * Closed is the resting state: a library is read far more often than it is
 * searched, and eighteen rems of empty field over a list is eighteen rems the
 * heading and the tools do not have. It opens when pressed and closes when it
 * is left with nothing in it — never while it holds a term, since the term is
 * the only thing on screen that explains the list underneath it.
 */
const searching = ref(false)

async function openSearch(): Promise<void> {
  searching.value = true
  // The field does not exist until this has been drawn, and a search that
  // opens without the cursor in it is a control pressed twice.
  await nextTick()
  searchField.value?.focus()
}

function closeSearchIfEmpty(): void {
  if (!searchText.value) searching.value = false
}

/* Escape empties a field that holds something and closes one that does not,
   which is how every search that folds away behaves. It stops there rather
   than reaching the list, whose own Escape clears the selection. */
function escapeSearch(): void {
  if (searchText.value) {
    clearSearch()
    return
  }
  searching.value = false
}

/* Clearing is a decision, not a keystroke, so it does not wait out the pause
   the way typing does. Focus stays in the field: emptying it is usually the
   start of another search rather than the end of searching. */
function clearSearch(): void {
  clearTimeout(searchTimer)
  searchText.value = ''
  library.setSearch('')
  searchField.value?.focus()
}

function titleOf(item: ItemEnvelope): string {
  return getItemTitle(item) || t(item.data.itemType === 'note' ? 'Note' : '(untitled)')
}

/*
 * Making, changing and removing a collection.
 *
 * One pending action at a time, held here rather than in the tree: the tree
 * recurses into itself, so state kept in it would be per level, and there is
 * only ever one of these on screen.
 *
 * Making one opens a dialog, because it takes two answers -- where, and what to
 * call it -- and the first of those is a place in a tree that the dialog has to
 * show. Changing one opens another, for the same reason: a name and a place.
 * Removing one asks in place, as everything else here does, because it takes no
 * answer beyond yes -- and it asks under the tree, where the collection it is
 * about can still be seen.
 */
type Pending =
  | { kind: 'create'; parent: CollectionNode | null }
  | { kind: 'settings'; target: CollectionNode }
  | { kind: 'delete'; target: CollectionNode }

const pending = ref<Pending | null>(null)
const busy = ref(false)
const collectionError = ref<string | null>(null)

/** Whether the list is showing the whole of ``id`` -- no collection, no view. */
function showingWholeOf(id: number): boolean {
  return id === library.libraryId && !library.collectionKey && library.scope === 'top'
}

/*
 * The library row is the library's top level, so pressing it means that.
 *
 * Opening another library already lands there; pressing the one that is open
 * has to say so, or a reader who has walked into a collection has no way back
 * to the whole library except the browser's back button.
 */
async function openLibrary(id: number): Promise<void> {
  expandedLibraryId.value = id
  if (id === library.libraryId) {
    await library.selectScope('top')
    return
  }
  await library.openLibrary(id)
}

async function toggleLibrary(id: number): Promise<void> {
  if (expandedLibraryId.value === id) {
    expandedLibraryId.value = null
    return
  }
  expandedLibraryId.value = id
  if (id !== library.libraryId) await library.openLibrary(id)
}

/*
 * Where the collection about to be made will go: the library, then every
 * collection down to the one it will sit inside.
 *
 * Every row that can hold collections offers the same plus, and each one acts
 * on itself -- the library's makes one at its top level, a collection's makes
 * one inside that collection. Nothing depends on what is selected, so the row
 * you press is the answer to where it goes.
 */
const creatingIn = computed(() => (pending.value?.kind === 'create' ? pending.value.parent : null))

const creatingPath = computed(() => {
  const here = library.library ? [libraryLabel(library.library)] : [t('Library')]
  const parent = creatingIn.value
  return parent ? [...here, ...library.pathTo(parent.key).map((node) => node.data.name)] : here
})

function startNew(parent: CollectionNode | null): void {
  pending.value = { kind: 'create', parent }
  collectionError.value = null
}

function startSettings(target: CollectionNode): void {
  pending.value = { kind: 'settings', target }
  collectionError.value = null
}

/* ---- Sharing one collection by link ---- */

/** The collection whose links are open, or null. */
const sharing = ref<CollectionNode | null>(null)

function startSharing(target: CollectionNode): void {
  /* The settings dialog retires as sharing takes focus. Its transition keeps
     the original page opener, so closing sharing can return there. */
  pending.value = null
  sharing.value = target
  shares.forget()
  if (library.libraryId !== null) {
    void shares.load(library.libraryId)
  }
}

function stopSharing(): void {
  sharing.value = null
  shares.forget()
}

async function createShare(terms: {
  subcollections: boolean
  files: boolean
  expires: string | null
}): Promise<void> {
  if (!sharing.value || library.libraryId === null) return
  await shares.create(library.libraryId, sharing.value.key, terms)
}

async function revokeShare(shareId: number): Promise<void> {
  if (library.libraryId === null) return
  await shares.revoke(library.libraryId, shareId)
}

function startDelete(target: CollectionNode): void {
  pending.value = { kind: 'delete', target }
  collectionError.value = null
}

/*
 * The collection whose settings are open, and everywhere it could be moved to.
 *
 * The library heads the list, because "no parent" is not an absence to a
 * reader -- it is the library, which is the row the top-level collections hang
 * from. What is left out is this collection and everything under it.
 */
const editing = computed(() => (pending.value?.kind === 'settings' ? pending.value.target : null))

const places = computed(() =>
  placesFor(
    library.collections,
    library.library ? libraryLabel(library.library) : t('Library'),
    editing.value?.key,
  ),
)

async function submitSettings(changes: {
  name: string
  parentCollection: string | null
}): Promise<void> {
  const current = pending.value
  if (current?.kind !== 'settings') return

  if (!changes.name) {
    collectionError.value = t('A collection needs a name.')
    return
  }
  await run(() => library.updateCollection(current.target.key, changes))
}

function cancel(): void {
  pending.value = null
  collectionError.value = null
}

/* Whatever the failure was, it is shown where the action was taken rather than
   in the item list, which is about something else entirely. */
async function run(action: () => Promise<void>): Promise<void> {
  busy.value = true
  collectionError.value = null
  try {
    await action()
    cancel()
  } catch (thrown) {
    collectionError.value = thrown instanceof Error ? thrown.message : String(thrown)
  } finally {
    busy.value = false
  }
}

async function submitCollection(name: string): Promise<void> {
  const current = pending.value
  if (current?.kind !== 'create') return

  if (!name) {
    /* Said here rather than sent to be refused: the server would say the same
       thing after a round trip. */
    collectionError.value = t('A collection needs a name.')
    return
  }
  await run(() => library.createCollection(name, current.parent?.key ?? null))
}

async function confirmDelete(): Promise<void> {
  const current = pending.value
  if (current?.kind !== 'delete') return
  await run(() => library.deleteCollection(current.target.key))
}

/** Library-wide rename; the pill retains its draft and error on refusal. */
async function renameTag(tag: TagEntry, name: string): Promise<void> {
  await library.renameTag(tag.tag, name)
}

/*
 * What can be done to items and to a collection, and the two ways of asking.
 *
 * Carrying rows somewhere is the quick way and the one the desktop client
 * teaches: onto a collection files them there, onto the library takes them out
 * of the collection being shown, onto the trash throws them away, and onto
 * another library copies them. A collection can be carried too — onto another
 * collection to sit inside it, onto the library to come back to the top level,
 * onto the trash to be asked about deleting it.
 *
 * A carry holds whatever was picked out. Dragging a row that is part of the
 * selection carries the whole selection; dragging one that is not carries that
 * row alone and leaves the selection alone with it. What is under the pointer
 * says which it is — a title, or a count — so a carry never takes anything the
 * reader cannot see it holding.
 *
 * Every one of those is also a button or a key, because a control only a
 * pointer can reach is a control some readers do not have -- `Delete` on a row
 * trashes it, the detail pane names the same errands in words, and a
 * collection's settings dialog moves it by naming where it goes.
 *
 * Nothing here decides a permission for itself: a row is only carried where
 * `writable` says the server would accept the write.
 */
type Cargo =
  | { kind: 'items'; items: ItemEnvelope[] }
  | { kind: 'collection'; node: CollectionNode }

const carry = useCarry<Cargo>()
watch(() => library.libraryId, () => carry.cancel())

const itemError = ref<string | null>(null)

/** The keys of the rows being carried, so they can be shown leaving. */
/* Looked up per row and per pill, so a set rather than a scan of a list. */
const selectedKeys = computed(() => new Set(library.selection))
const selectedTagNames = computed(() => new Set(library.selectedTags))
const tagColors = computed(() => colorIndex(library.tagColors))
const orderedTags = computed(() => [...library.tags].sort((a, b) =>
  compareTags(a.tag, b.tag, tagColors.value, locales.formatting),
))

const carriedKeys = computed(() => {
  const cargo = carry.carrying.value?.data
  if (!cargo) return new Set<string>()
  return new Set(
    cargo.kind === 'items' ? cargo.items.map((item) => item.key) : [cargo.node.key],
  )
})

/** Whether ``target`` is the row underneath the carry, and so the one to light. */
function lit(target: string): boolean {
  return carry.carrying.value !== null && carry.target.value === target
}

/** Whether ``node`` is ``key`` or holds it, however deep. */
function holds(node: CollectionNode, key: string): boolean {
  return node.key === key || node.children.some((child) => holds(child, key))
}

/**
 * Whether a row will take what is being carried.
 *
 * A row that would refuse the drop does not light up, which is the whole of
 * what this is for: it is easier to say no by never offering than to explain a
 * refusal after the fact. A collection cannot go inside itself or inside
 * anything under it -- that is a branch nothing can reach afterwards -- and it
 * cannot cross into another library at all, which would be a copy of a
 * collection and everything filed in it.
 */
function accepts(target: string): boolean {
  const cargo = carry.carrying.value?.data
  if (!cargo || !library.writable) return false

  const [kind, value] = [target.slice(0, target.indexOf(':')), target.slice(target.indexOf(':') + 1)]

  if (cargo.kind === 'items') {
    if (kind === 'library') return Number(value) !== library.libraryId || Boolean(library.collectionKey)
    /* Only a work, only one that is not published already, and not one in the
       trash: a note or an attachment reaches My Publications with the item it
       belongs to, and the published list hides trashed items, so publishing
       one would flag something nobody can see.

       And only ever one at a time. Publishing is a wizard whose answers depend
       on the item in front of it -- which of its files go, which of its notes,
       what its Rights field already says -- so a selection has no one set of
       answers to give it. The row does not light up rather than the wizard
       opening on a question it cannot ask. */
    if (kind === 'publications') {
      const item = cargo.items.length === 1 ? cargo.items[0] : null
      if (!item) return false
      return !item.data.parentItem && !item.data.inPublications && !item.data.deleted
    }
    /* A note or an attachment under an item is filed with its parent, never
       on its own: the server refuses it, and the desktop refuses the drop. */
    if (kind === 'collection') return !cargo.items.some((item) => item.data.parentItem)
    return kind === 'trash'
  }

  if (kind === 'library') {
    return Number(value) === library.libraryId && cargo.node.data.parentCollection !== false
  }
  if (kind === 'trash') return true
  return kind === 'collection' && !holds(cargo.node, value)
}

/* Whatever the failure was, it is shown above the list rather than swallowed:
   a carry that quietly did nothing is indistinguishable from a bug. */
/*
 * Making an item, which the desktop offers wherever items can be changed but
 * the trash and My Publications -- the one being a list of what is on its way
 * out, the other a list things are put on through the wizard.
 */
const offersNewItem = computed(
  () => library.writable && library.scope !== 'trash' && library.scope !== 'publications',
)

const detailPane = useTemplateRef<InstanceType<typeof ItemDetail>>('detailPane')

/** Make an item of ``itemType`` and open its title for typing, as the desktop does. */
function createItem(itemType: string): Promise<void> {
  return runOnItem(async () => {
    const made = await library.createItem(itemType)
    if (library.selected?.key !== made?.key) return
    await nextTick()
    detailPane.value?.editField(titleField(itemType))
  })
}

/**
 * The desktop's New Note menu: a note on its own, filed where the list is,
 * or one under the item picked out, which has to be a regular item.
 */
const noteParent = computed(() => {
  const item = library.selected
  return item && !item.data.parentItem && !['note', 'attachment', 'annotation'].includes(item.data.itemType)
    ? item
    : null
})

const newNoteEntries = computed(() => [
  { id: 'standalone', label: t('New Standalone Note'), kind: 'action' as const },
  ...(noteParent.value ? [{ id: 'child', label: t('New Item Note'), kind: 'action' as const }] : []),
])

/** Make a note and put the cursor in it. */
function createNote(parentItem?: string): Promise<void> {
  return runOnItem(async () => {
    const made = await library.createItem('note', { parentItem })
    if (library.selected?.key !== made?.key) return
    await nextTick()
    detailPane.value?.focusNote()
  })
}

/*
 * Attaching files and links: the desktop's *Add Attachment* menu, the same
 * errands in the item pane's Attachments section, and files dragged in from
 * the computer.
 *
 * A file goes under the item picked out when it is a regular item -- *Attach
 * File…* -- or on its own into the collection being shown -- *Add File…*. The
 * desktop offers web links only under an item, and so does this. Whether files
 * may be put here at all is the group's `fileEditing`, which the server
 * reports per library; a link holds no file and is offered regardless.
 */
const attachEntries = computed(() => [
  ...(library.filesEditable ? [{ id: 'standalone', label: t('Add File…'), kind: 'action' as const }] : []),
  ...(noteParent.value && library.filesEditable
    ? [{ id: 'child', label: t('Attach File…'), kind: 'action' as const }]
    : []),
  ...(noteParent.value ? [{ id: 'link', label: t('Attach Web Link…'), kind: 'action' as const }] : []),
])

/** Where the files chosen in the picker go, set as it is opened. */
type FilePlace = { parentItem: string } | { collection: string | null } | { replace: ItemEnvelope }
const picker = useTemplateRef<HTMLInputElement>('picker')
const picking = ref<FilePlace | null>(null)

function chooseFiles(place: FilePlace): void {
  picking.value = place
  const input = picker.value
  if (!input) return
  input.multiple = !('replace' in place)
  input.value = ''
  input.click()
}

function chosen(event: Event): void {
  const place = picking.value
  const files = Array.from((event.target as HTMLInputElement).files ?? [])
  picking.value = null
  if (!place || !files.length) return
  if ('replace' in place) void runOnItem(async () => void (await library.replaceFile(place.replace, files[0]!)))
  else void runOnItem(async () => void (await library.uploadFiles(files, place)))
}

function chooseAttachment(id: string): void {
  if (id === 'standalone') chooseFiles({ collection: library.collectionKey })
  else if (id === 'child' && noteParent.value) chooseFiles({ parentItem: noteParent.value.key })
  else if (id === 'link' && noteParent.value) linking.value = noteParent.value
}

/** The item a web link is being attached to, while its dialog is open. */
const linking = ref<ItemEnvelope | null>(null)
const linkBusy = ref(false)
const linkError = ref<string | null>(null)

async function attachLink(link: { url: string; title: string }): Promise<void> {
  const parent = linking.value
  if (!parent) return
  linkBusy.value = true
  linkError.value = null
  try {
    // The desktop opens the new link, and so does this.
    await library.createItem('attachment', { parentItem: parent.key, link })
    linking.value = null
  } catch (thrown) {
    linkError.value = thrown instanceof Error ? thrown.message : String(thrown)
  } finally {
    linkBusy.value = false
  }
}

function closeLink(): void {
  linking.value = null
  linkError.value = null
}

/** Whether a row takes files under it: a regular item, out of the trash. */
function takesFilesUnder(item: ItemEnvelope): boolean {
  return (
    library.filesEditable &&
    !item.data.parentItem &&
    !item.data.deleted &&
    !['note', 'attachment', 'annotation'].includes(item.data.itemType)
  )
}

/** Whether the list takes a file on its own here: where a new item can be made. */
const takesStandaloneFiles = computed(() => offersNewItem.value && library.filesEditable)

/**
 * Whether a file dragged from the computer may land on ``target``.
 *
 * Under a regular item -- a row, or the open item's pane -- into a collection,
 * onto the open library, or onto the list itself, which is the collection
 * being shown. Never into the trash or My Publications, where nothing is made.
 */
function acceptsFiles(target: string): boolean {
  if (!library.filesEditable) return false
  const kind = target.slice(0, target.indexOf(':'))
  const value = target.slice(target.indexOf(':') + 1)
  if (kind === 'item') return true
  if (kind === 'collection') return true
  if (kind === 'library') return Number(value) === library.libraryId
  if (kind === 'list') return takesStandaloneFiles.value
  return false
}

function dropFiles(target: string, files: File[], folders: number): void {
  const kind = target.slice(0, target.indexOf(':'))
  const value = target.slice(target.indexOf(':') + 1)
  itemError.value = folders ? t('Folders cannot be added. Add the files inside them.') : null
  if (!files.length) return
  const place =
    kind === 'item'
      ? { parentItem: value }
      : { collection: kind === 'collection' ? value : kind === 'list' ? library.collectionKey : null }
  void library.uploadFiles(files, place)
}

const fileDrop = useFileDrop({ accepts: acceptsFiles, onDrop: dropFiles })

/** Whether ``target`` lights up, for rows being carried and files alike. */
function lights(target: string): boolean {
  return lit(target) || fileDrop.target.value === target
}

async function runOnItem(action: () => Promise<void>): Promise<void> {
  itemError.value = null
  try {
    await action()
  } catch (thrown) {
    itemError.value = thrown instanceof Error ? thrown.message : String(thrown)
  }
}

/*
 * Begin carrying something.
 *
 * What is being carried is closed over rather than read back when it lands:
 * the carry is cleared as the pointer is released, which is a moment before
 * the drop is worked out.
 */
function startCarry(cargo: Cargo, label: string, event: PointerEvent): void {
  if (!library.writable) return
  carry.begin(event, { label, count: cargo.kind === 'items' ? cargo.items.length : 1, data: cargo }, {
    accepts,
    onDrop: async (target, { modified }) => {
      landing.value += 1
      try {
        return await drop(cargo, target, { modified })
      } finally {
        landing.value -= 1
      }
    },
  })
}

/*
 * Carrying something into a tree that is folded away: the drawer opens when
 * the pointer reaches the edge it comes from, and stays until the drop has
 * been seen to land.
 */
const DRAWER_EDGE = 40
const landing = ref(0)
let drawerRest: ReturnType<typeof setTimeout> | undefined

watch(carry.position, ({ x }) => {
  if (!narrow.value || !carry.carrying.value || drawer.open.value) return
  const start = document.documentElement.dir === 'rtl' ? window.innerWidth - x : x
  if (start < DRAWER_EDGE) void drawer.show({ modal: false })
})
watch(
  () => carry.carrying.value !== null || landing.value > 0 || carry.confirmed.value !== null,
  (busy) => {
    clearTimeout(drawerRest)
    if (busy || !drawer.open.value || drawer.modal.value) return
    drawerRest = setTimeout(() => drawer.hide(), 150)
  },
)
onBeforeUnmount(() => clearTimeout(drawerRest))

/**
 * Begin carrying a row, and whatever else is picked out with it.
 *
 * A row already in the selection carries the whole selection; one that is not
 * carries itself alone, and leaves the selection where it was. Picking rows out
 * is what a click is for, and a drag that quietly changed the selection on the
 * way past would leave the reader with a different list than they had — the
 * carry says what it holds, which is what the label under the pointer is for.
 */
function carryItem(item: ItemEnvelope, event: PointerEvent): void {
  const items =
    library.selectionKeys.includes(item.key) && library.selectionKeys.length > 1
      ? [...library.selectedItems]
      : [item]
  const label =
    items.length > 1 ? t('{count} item | {count} items', items.length) : titleOf(items[0])
  startCarry({ kind: 'items', items }, label, event)
}

function carryCollection(node: CollectionNode, event: PointerEvent): void {
  startCarry({ kind: 'collection', node }, node.data.name, event)
}

/**
 * What a drop means, once the row it landed on is known.
 *
 * Kept apart from the gesture so that the dialogs can call the same code: what
 * "file this here" does must not depend on how it was asked for.
 */
async function drop(cargo: Cargo, target: string, { modified = false } = {}): Promise<boolean> {
  const kind = target.slice(0, target.indexOf(':'))
  const value = target.slice(target.indexOf(':') + 1)
  const perform = async (action: () => Promise<void>): Promise<boolean> => {
    let saved = false
    await runOnItem(async () => {
      await action()
      saved = true
    })
    return saved
  }

  if (cargo.kind === 'items') {
    const keys = cargo.items.map((item) => item.key)
    if (kind === 'trash') {
      return perform(() => library.trashItems(keys))
    }
    if (kind === 'publications') {
      /* The one drop that asks before it acts, and the desktop client asks
         too: what goes with the work and under what licence are not things a
         gesture can say, and publishing is not undone by dragging it back.
         `accepts` has already refused anything but a single work. */
      await startPublishing(cargo.items[0])
      return false
    }
    if (kind === 'collection') {
      /* Adding rather than moving, which is Zotero's rule: a collection is not
         a folder and an item can be in several. Shift is how a mouse says
         otherwise; a finger says it in the dialog instead. */
      const from = library.collectionKey
      const remove = modified && from && from !== value ? [from] : []
      return perform(() => library.fileItems(keys, { add: [value], remove }))
    }
    if (Number(value) !== library.libraryId) {
      return perform(() => library.copyItems(keys, Number(value)))
    }
    const from = library.collectionKey
    return from ? perform(() => library.fileItems(keys, { remove: [from] })) : false
  }

  const node = cargo.node
  if (kind === 'trash') {
    /* Asked rather than done: a collection carries subcollections, and a
       finger that landed on the wrong row should not be able to remove one. */
    startDelete(node)
    return false
  }
  if (kind === 'collection') {
    return perform(() => library.updateCollection(node.key, { parentCollection: value }))
  }
  return perform(() => library.updateCollection(node.key, { parentCollection: null }))
}

/*
 * Publishing a work, and taking it back out.
 *
 * The wizard is `PublicationsDialog`; what is held here is which item it is
 * about and what that item has, because the answers it offers depend on the
 * item: there is no point offering to include files that are not there, and
 * the Rights field can only be kept if it says something. The children are
 * fetched when the dialog opens rather than read off the row — a row carries a
 * title and a count, not the attachments themselves.
 */
const publishing = ref<ItemEnvelope | null>(null)
const publishingChildren = ref<ItemEnvelope[]>([])

/** Attachments this server holds the bytes of. A link is neither, and goes
 *  along regardless; a linked file cannot be published at all. */
const publishHasFiles = computed(() =>
  publishingChildren.value.some(
    (child) =>
      child.data.itemType === 'attachment' &&
      typeof child.data.linkMode === 'string' &&
      child.data.linkMode.startsWith('imported'),
  ),
)

const publishHasNotes = computed(() =>
  publishingChildren.value.some((child) => child.data.itemType === 'note'),
)

const publishHasRights = computed(() => Boolean(publishing.value?.data.rights))

async function startPublishing(item: ItemEnvelope): Promise<void> {
  /* A note or an attachment is shown on its own, with nothing to ask: what to
     include and under what licence are the work's questions, and the work has
     already answered them. The desktop client's button does the same — it
     publishes the child and opens no wizard. */
  if (item.data.parentItem) {
    await runOnItem(() =>
      library.publishItem(item.key, {
        includeFiles: false,
        includeNotes: false,
        license: null,
        keepRights: true,
      }),
    )
    return
  }

  itemError.value = null
  try {
    publishingChildren.value = await library.childrenOf(item.key)
  } catch {
    /* The dialog opens either way, with both checkboxes disabled: it asks
       about files and notes, and "we could not find out" is closer to "there
       are none" than to refusing to publish the work at all. */
    publishingChildren.value = []
  }
  /* Opened only once the answer is in. A dialog that opens first and enables
     its checkboxes a moment later is a race the reader can lose: a tick lands
     on a disabled box, nothing happens, and the files are left behind on a
     page that has already moved on. */
  publishing.value = item
}

/*
 * The Rights field, which is the one field this interface writes.
 *
 * It is here rather than in the wizard because it is not a publishing
 * question: an item says what its rights are whether or not it is published.
 * What makes it worth having at all is publishing — the wizard sets a licence
 * once, and the desktop client's own wizard refuses to run twice on the same
 * item, so without this the licence could never be corrected here.
 */
const editingRights = ref<ItemEnvelope | null>(null)

/** One edit from the item pane: of the item it names, or of the one showing. */
async function saveSelected(changes: ItemChanges, options?: SaveOptions): Promise<ItemEnvelope | null | void> {
  const item = options?.on?.item ?? library.selected
  if (item) return library.saveItem(item.key, changes, options)
}

async function submitRights(rights: string): Promise<void> {
  const item = editingRights.value
  const id = library.libraryId
  if (!item || id === null) return

  itemBusy.value = true
  itemError.value = null
  try {
    // On the item as it was when the dialog opened: the page may have taken up
    // somebody else's change since, which the dialog does not show.
    await library.saveItem(item.key, { fields: { rights } }, { on: { library: id, item } })
    editingRights.value = null
  } catch (thrown) {
    // The dialog says so and stays, and saving again is meant.
    if (thrown instanceof EditConflict) editingRights.value = thrown.fresh
    itemError.value =
      thrown instanceof EditConflict
        ? t('Changed elsewhere while you were editing.')
        : thrown instanceof Error
          ? thrown.message
          : String(thrown)
  } finally {
    itemBusy.value = false
  }
}

async function submitPublication(terms: {
  includeFiles: boolean
  includeNotes: boolean
  license: string | null
  keepRights: boolean
}): Promise<void> {
  const item = publishing.value
  if (!item) return

  itemBusy.value = true
  itemError.value = null
  try {
    await library.publishItem(item.key, terms)
    publishing.value = null
    publishingChildren.value = []
  } catch (thrown) {
    itemError.value = thrown instanceof Error ? thrown.message : String(thrown)
  } finally {
    itemBusy.value = false
  }
}

/*
 * Deleting from the keyboard, and unpublishing from it.
 *
 * `Delete` on a row does what dropping it on the trash does, except in two
 * views where the row means something else: in the trash the item is already
 * there and the key means for good, and in My Publications it means take it
 * out of the list — which is what the desktop client's Delete does there too.
 * Both ask first. One cannot be undone at all; the other cannot be undone by
 * pressing anything, only by going through the wizard again.
 */
const removing = ref<ItemEnvelope[]>([])
const unpublishing = ref<ItemEnvelope | null>(null)
const emptying = ref(false)
const itemBusy = ref(false)

function askToRemove(items: ItemEnvelope[]): void {
  if (!items.length) return
  removing.value = items
  unpublishing.value = null
  emptying.value = false
  itemError.value = null
}

/**
 * Move the item in the pane to the trash.
 *
 * A note or attachment was opened from its parent's pane and is no row of the
 * list, so the pane goes back to that parent rather than closing on nothing.
 */
async function trashOpenItem(item: ItemEnvelope): Promise<void> {
  const id = library.libraryId
  const scope = library.scope
  const collection = library.collectionKey
  const origin = detailOrigin.value
  const parent = library.items.find((entry) => entry.key === item.data.parentItem)
    ?? (origin?.libraryId === id && origin.childKey === item.key ? origin.parent : undefined)
  await runOnItem(async () => {
    await library.trashItems([item.key])
    // Refresh replaces loaded pages with the first page, which may not hold
    // the parent. Keep the origin captured before the write clears the pane.
    if (parent && library.libraryId === id && library.scope === scope
      && library.collectionKey === collection && (!library.selected || library.selected.key === item.key)) {
      await library.inspectItem(library.items.find((entry) => entry.key === parent.key) ?? parent)
    }
  })
}

/**
 * Take an item out of My Publications: the question, or the act.
 *
 * A work is asked about, because it takes its notes and files out with it and
 * because putting it back is the whole wizard again. A child is hidden on the
 * spot — that is one flag on one item, and showing it again is one press.
 */
async function askToUnpublish(item: ItemEnvelope): Promise<void> {
  if (item.data.parentItem) {
    await runOnItem(() => library.unpublishItem(item.key))
    return
  }
  unpublishing.value = item
  removing.value = []
  emptying.value = false
  itemError.value = null
}

function askToEmpty(): void {
  emptying.value = true
  removing.value = []
  unpublishing.value = null
  itemError.value = null
}

function cancelRemoval(): void {
  removing.value = []
  unpublishing.value = null
  emptying.value = false
}

/* A question is about the library it was asked in, and the answer goes to the
   one that is open. "Delete everything in the trash?" names neither, so it
   does not stay on screen over another library's rows. */
watch(
  () => library.libraryId,
  () => {
    cancel()
    cancelRemoval()
    editingRights.value = null
  },
)

async function deleteItems(items: ItemEnvelope[]): Promise<void> {
  itemBusy.value = true
  await runOnItem(() => library.deleteItems(items.map((item) => item.key)))
  itemBusy.value = false
  cancelRemoval()
}

async function emptyTrash(): Promise<void> {
  itemBusy.value = true
  await runOnItem(async () => void (await library.emptyTrash()))
  itemBusy.value = false
  cancelRemoval()
}

async function unpublishItem(item: ItemEnvelope): Promise<void> {
  itemBusy.value = true
  await runOnItem(() => library.unpublishItem(item.key))
  itemBusy.value = false
  cancelRemoval()
}

/**
 * `Delete` on a row: the trash, or -- in the trash and in My Publications --
 * the question that view's Delete asks instead.
 *
 * On the whole selection when the row pressed is part of it, and on that row
 * alone when it is not, which is the rule the drag follows. My Publications is
 * the exception: taking something out of it is per work, so the key acts on the
 * row it was pressed on there.
 */
async function removeKey(item: ItemEnvelope): Promise<void> {
  if (!library.writable) return
  if (library.scope === 'publications') {
    askToUnpublish(item)
    return
  }

  const items = library.selectionKeys.includes(item.key) ? [...library.selectedItems] : [item]
  if (library.scope === 'trash' || items.every((entry) => entry.data.deleted)) {
    askToRemove(items)
    return
  }
  await runOnItem(() => library.trashItems(items.map((entry) => entry.key)))
}

/*
 * The same errands as words, for the item that is open.
 *
 * `moving` is the dialog: one list holding this library's collections and the
 * other libraries this account may write to, which is the keyboard's version
 * of dropping a row on a sidebar row.
 */
const moving = ref<ItemEnvelope[]>([])

const otherLibraries = computed(() =>
  library.libraries
    .filter((entry) => entry.id !== library.libraryId && entry.writable)
    .map((entry) => ({ id: entry.id, label: libraryLabel(entry) })),
)

const currentCollection = computed(() => {
  const node = library.selectedCollection
  return node ? { key: node.key, name: node.data.name } : null
})

async function submitDestination(destination: {
  library: number | null
  collection: string | null
  takeOut: boolean
}): Promise<void> {
  const items = moving.value
  if (!items.length) return
  const keys = items.map((item) => item.key)

  itemBusy.value = true
  itemError.value = null
  try {
    if (destination.library !== null) {
      await library.copyItems(keys, destination.library)
    } else {
      const from = currentCollection.value?.key
      const remove = destination.takeOut && from && from !== destination.collection ? [from] : []
      /* The library's own row is "no collection", which is a removal from
         every collection these items are in rather than an addition to any --
         the union of them, since one request states one set of removals and
         each item is only ever taken out of what it was actually in. */
      const add = destination.collection ? [destination.collection] : []
      const clearing = destination.collection
        ? []
        : [
            ...new Set(
              items.flatMap((item) => (item.data.collections as string[] | undefined) ?? []),
            ),
          ]
      await library.fileItems(keys, { add, remove: [...remove, ...clearing] })
    }
    moving.value = []
  } catch (thrown) {
    itemError.value = thrown instanceof Error ? thrown.message : String(thrown)
  } finally {
    itemBusy.value = false
  }
}

/*
 * Picking out more than one row.
 *
 * Three ways in, because a mouse, a finger and a keyboard are three different
 * hands. `Ctrl`/`Cmd`-click adds a row and takes one away, `Shift`-click takes
 * everything between, and `Ctrl`/`Cmd`-A takes the whole page — the conventions
 * of every list anybody has used, and Zotero's own.
 *
 * None of those exist on a touch screen, and none of them can be reached by a
 * keyboard either: pressing a button fires a click with no modifier on it, so a
 * row that is only a button can only ever be selected on its own. That is what
 * **Select** is for. It draws a checkbox on every row, and a checkbox is a
 * control a finger can hit and a keyboard can reach with `Tab` and `Space`. It
 * is one control serving the two readers a modifier key leaves out, rather than
 * a touch affordance bolted onto a mouse interface.
 *
 * While it is on, pressing anywhere on a row toggles that row: in a mode whose
 * whole purpose is picking rows out, a tap that opened the detail pane instead
 * would be the mode failing to mean anything.
 */
const selecting = ref(false)

/* Turning the mode off leaves the selection alone -- it is how a reader gets
   back to reading after picking rows out, not an undo. */
function toggleSelecting(): void {
  selecting.value = !selecting.value
}

/*
 * The keyboard in the item list, as in the desktop's item tree.
 *
 * The list is one stop for Tab, at the row last moved to: arrows, Home, End
 * and the page keys move from there, and the selection moves with them, so
 * the pane follows as it does on the desktop. Shift extends the selection from
 * its anchor and Ctrl or Cmd moves without selecting, which with Space is how
 * a keyboard picks out rows that are not next to each other. While Select is
 * on, moving never selects: the checkboxes are the selection then.
 *
 * Enter opens the item and moves into its pane; F2 opens its title for typing.
 */
const focusKey = ref<string | null>(null)

/** The row Tab lands on: the one moved to last, else the one open, else the first. */
const tabKey = computed(() => {
  const shown = new Set(library.items.map((entry) => entry.key))
  for (const key of [focusKey.value, library.selected?.key, library.selection[0]]) {
    if (key && shown.has(key)) return key
  }
  return library.items[0]?.key ?? null
})

const PAGE_STEP = 10

/** The sheet of shortcuts, opened with `?` anywhere but where text is typed. */
const showingShortcuts = ref(false)

function pageKey(event: KeyboardEvent): void {
  if (event.key !== '?' || event.ctrlKey || event.metaKey || event.altKey) return
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), dialog')) return
  event.preventDefault()
  showingShortcuts.value = true
}

onMounted(() => window.addEventListener('keydown', pageKey))
onBeforeUnmount(() => window.removeEventListener('keydown', pageKey))

async function listKey(event: KeyboardEvent): Promise<void> {
  const row = (event.target as HTMLElement).closest<HTMLElement>('[data-row]')
  if (!row || event.altKey) return
  const at = overviewItems.value.findIndex((entry) => entry.key === row.dataset.row)
  const item = overviewItems.value[at]
  if (!item) return
  const modified = event.ctrlKey || event.metaKey

  if ((event.key === 'Enter' || event.key === 'F2') && !modified && !event.shiftKey && !selecting.value) {
    event.preventDefault()
    if (library.scope === 'duplicates' && library.duplicateGroups.length) {
      if (event.key === 'F2') await inspectDuplicate(item.key)
      else await activateDuplicate(item)
      return
    }
    if (library.selected?.key !== item.key || library.selection.length !== 1) await library.select(item)
    await nextTick()
    if (event.key === 'F2') detailPane.value?.editField(titleField(item.data.itemType))
    else detailPane.value?.focus()
    return
  }

  // Picking out a row without dropping the others. Said here rather than left
  // to the click a Space makes, which does not reliably carry the modifier.
  if (event.key === ' ' && modified) {
    event.preventDefault()
    await library.toggleSelected(item)
    return
  }

  const last = overviewItems.value.length - 1
  const steps: Record<string, number> = {
    ArrowDown: at + 1,
    ArrowUp: at - 1,
    PageDown: at + PAGE_STEP,
    PageUp: at - PAGE_STEP,
    Home: 0,
    End: last,
  }
  if (!(event.key in steps)) return
  event.preventDefault()

  let to = steps[event.key]
  // Past the last row fetched is the next page, when there is one.
  if (to > last && library.hasMore && !library.loading) await library.loadMore()
  to = Math.max(0, Math.min(to, overviewItems.value.length - 1))
  const next = overviewItems.value[to]
  if (!next) return

  focusKey.value = next.key
  await nextTick()
  document.querySelector<HTMLElement>(`[data-row="${CSS.escape(next.key)}"]`)?.focus()
  if (next.key === item.key && !event.shiftKey) return
  if (library.scope === 'duplicates' && library.duplicateGroups.length) {
    if (!modified) await activateDuplicate(next)
  } else if (event.shiftKey) await library.extendSelection(next)
  else if (!modified && !selecting.value) await library.select(next)
}

async function pressRow(item: ItemEnvelope, event: MouseEvent): Promise<void> {
  if (event.shiftKey) return void (await library.extendSelection(item))
  if (event.ctrlKey || event.metaKey || selecting.value) {
    return void (await library.toggleSelected(item))
  }
  await library.select(item)
}

/* On the list rather than on a row, so it works wherever the focus is inside
   it. Everything loaded, which is not everything there is -- the list pages, and
   an errand cannot act on rows that have not been fetched. */
async function selectAllKey(event: KeyboardEvent): Promise<void> {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return
  event.preventDefault()
  await library.selectAll()
}

const allSelected = computed(
  () => library.items.length > 0 && library.selection.length === library.items.length,
)

async function toggleAll(): Promise<void> {
  if (allSelected.value) {
    await library.clearSelection()
    return
  }
  await library.selectAll()
}

/*
 * Writing items out as a file, which the desktop client offers three ways:
 * Export Library…, Export Collection… and Export Items…. They are one errand
 * with three ways of saying which items — so this is one dialog, and the three
 * become the choice it offers rather than three controls to find.
 *
 * `null` while it is shut, and otherwise the choices in it, widest last. The
 * first is the one offered: rows picked out if there are any, because a
 * selection is a decision somebody has just made and an export that ignored it
 * would be answering a question nobody asked.
 */
interface ExportChoice {
  id: string
  /** What the radio says: "3 items selected", "Whales", "My Library". */
  label: string
  /** The rows to write out, or `null` for everything the scope holds. */
  keys: string[] | null
  /** What the file will be called. Settled here, since this is where the view
   *  has a name in the reader's own language. */
  name: string
  /** The library rather than the view: no collection, no search, no tags. */
  whole?: boolean
}

const exporting = ref<ExportChoice[] | null>(null)

/** Rows that would end up in the file: notes and attachments have no entry. */
function exportableItems(items: ItemEnvelope[]): ItemEnvelope[] {
  return items.filter((entry) => exportable(entry.data.itemType))
}

/* Offered only where it would produce something. The client greys its own menu
   item out when the view holds no items, for the same reason: an export of
   nothing is a file nobody wanted. */
const canExportView = computed(() => exportableItems(library.items).length > 0)

/** Whether the list is showing less than the whole library. */
const narrowed = computed(
  () =>
    library.collectionKey !== null ||
    library.scope !== 'top' ||
    library.search.trim() !== '' ||
    library.selectedTags.length > 0,
)

/** The choice for a set of rows, named as the client names one: by its title
 *  when it is a single row, and "Exported Items" when it is several. */
function rowsChoice(items: ItemEnvelope[]): ExportChoice {
  return {
    id: 'selection',
    label:
      items.length === 1
        ? titleOf(items[0])
        : t('{count} item selected | {count} items selected', items.length),
    keys: items.map((entry) => entry.key),
    /* Where the client offers a file picker to correct the name in, this has
       only what it guesses, and "Exported Items.bib" is no help sitting beside
       four other files of that name. */
    name: items.length === 1 ? titleOf(items[0]) : t('Exported Items'),
  }
}

/**
 * The wider things this list sits in: the view, and the library behind it.
 *
 * The view is offered only when it is narrower than the library — otherwise
 * the two are the same list under two names, which is a choice that is not one.
 * The heading names the view, because that is already what this view is called
 * on screen and a second answer is how the two end up disagreeing.
 */
function widerChoices(): ExportChoice[] {
  const name = library.library ? libraryLabel(library.library) : t('Library')
  const choices: ExportChoice[] = []
  if (narrowed.value) {
    choices.push({ id: 'view', label: heading.value, keys: null, name: heading.value })
  }
  choices.push({ id: 'library', label: name, keys: null, name, whole: true })
  return choices
}

/**
 * Export from the header, or from the pane that holds a selection.
 *
 * Both start from the rows picked out where there are any, and both offer the
 * way back out to the view and the library. The detail pane does not: its
 * button sits beside one item and means that item, and a radio offering the
 * whole library there would be a question nobody standing in front of a single
 * work is asking.
 */
function exportSelectionOrView(): void {
  const picked = exportableItems(library.selectedItems)
  exporting.value = [...(picked.length ? [rowsChoice(picked)] : []), ...widerChoices()]
}

/** Export one item, from the pane that is about it. */
function exportItem(item: ItemEnvelope): void {
  const wanted = exportableItems([item])
  if (!wanted.length) return
  exporting.value = [rowsChoice(wanted)]
}

function exportLink(format: string, id: string): string {
  const chosen = exporting.value?.find((entry) => entry.id === id) ?? exporting.value?.[0]
  return library.exportUrl(format, {
    keys: chosen?.keys ?? undefined,
    name: chosen?.name,
    whole: chosen?.whole,
  })
}

/** Whether everything picked out is already in the trash, which is what decides
 *  between throwing away and deleting for good. */
const selectionTrashed = computed(
  () =>
    library.scope === 'trash' ||
    (library.selectedItems.length > 0 &&
      library.selectedItems.every((entry) => entry.data.deleted === true)),
)

/*
 * What a smaller window does with the panes; `layout.ts` says which is which.
 *
 * Narrow, the tree is a drawer behind a button. Compact, there is room for one
 * pane, so an open item takes the list's place and Back returns to it. Picking
 * rows out is the exception: the list has to stay, so what can be done to them
 * is a bar along the bottom instead.
 */
const narrow = useMedia(NARROW)
const compact = useMedia(COMPACT)
const sidebar = useTemplateRef<HTMLElement>('sidebar')
const listPane = useTemplateRef<HTMLElement>('listPane')
const drawer = useDrawer(sidebar)

/** Whether the tools fold away: on a phone, and beside an open item. */
const folded = computed(() => compact.value || (narrow.value && showDetail.value))

const docked = computed(
  () => compact.value && library.scope !== 'duplicates' && (selecting.value || library.selection.length > 1),
)
const reading = computed(() => compact.value && showDetail.value && !docked.value)

watch(narrow, (now) => {
  if (!now) drawer.hide()
})
watch(() => showingShortcuts.value, (now) => now && drawer.hide())

/** A row of the tree was chosen, so the list it asked for is what to show. */
function leaveDrawer(event: MouseEvent): void {
  const row = (event.target as HTMLElement).closest('.library__library, .library__scope, .tree__name')
  if (row && drawer.modal.value) drawer.hide()
}

/* The list keeps its place while an item is read over it. */
let listScroll = 0
watch(reading, async (now) => {
  const lost = () => {
    const active = document.activeElement
    return !active || active === document.body || Boolean(listPane.value?.contains(active))
  }
  if (now) {
    listScroll = window.scrollY
    await nextTick()
    window.scrollTo(0, 0)
    if (lost()) detailPane.value?.focus()
    return
  }
  await nextTick()
  window.scrollTo(0, listScroll)
  if (lost() && focusKey.value) {
    document
      .querySelector<HTMLElement>(`[data-row="${CSS.escape(focusKey.value)}"]`)
      ?.focus({ preventScroll: true })
  }
})

useBackCloses(
  computed(() => reading.value || drawer.modal.value),
  () => (drawer.modal.value ? drawer.hide() : closePane()),
)

/** Close whichever pane is open, the way its own button does. */
function closePane(): unknown {
  const merging = library.scope === 'duplicates' && !duplicateInspection.value && duplicateReviewKeys.value.length > 1
  return merging ? closeMergeReview() : closeItemDetail()
}

/** Whether emptying the trash is on offer: a trash, with something in it. */
const canEmpty = computed(
  () =>
    library.scope === 'trash' &&
    library.writable &&
    library.permission !== 'add' &&
    library.items.length > 0,
)

/*
 * The tools a phone has no room for, as words behind one button. Making an
 * item and searching stay out: they are what the bar is opened for.
 */
const moreEntries = computed<MenuEntry[]>(() => [
  ...(offersNewItem.value
    ? newNoteEntries.value.map((entry) => ({ ...entry, id: `note:${entry.id}`, icon: 'new-note' }))
    : []),
  ...(offersNewItem.value
    ? attachEntries.value.map((entry) => ({ ...entry, id: `attach:${entry.id}`, icon: 'attach' }))
    : []),
  ...(library.items.length && library.scope !== 'duplicates' && !selecting.value
    ? [{ id: 'select', label: t('Select'), kind: 'action' as const, sidebarIcon: 'select', separated: offersNewItem.value }]
    : []),
  ...(canExportView.value
    ? [{ id: 'export', label: t('Export…'), kind: 'action' as const, sidebarIcon: 'export' }]
    : []),
  ...(library.scope === 'publications' && auth.user
    ? [{
        id: 'page',
        label: t('See your public page'),
        kind: 'link' as const,
        sidebarIcon: 'account',
        to: { name: 'profile', params: { username: auth.user.username } },
      }]
    : []),
  ...(canEmpty.value
    ? [{
        id: 'empty',
        label: t('Empty the trash'),
        kind: 'action' as const,
        sidebarIcon: 'deleteforever',
        danger: true,
        separated: true,
      }]
    : []),
])

function chooseMore(id: string): void {
  if (id === 'select') toggleSelecting()
  else if (id === 'export') exportSelectionOrView()
  else if (id === 'empty') askToEmpty()
  else if (id.startsWith('note:')) void createNote(id === 'note:child' ? noteParent.value?.key : undefined)
  else if (id.startsWith('attach:')) chooseAttachment(id.slice('attach:'.length))
}

function sortIndicator(field: string): string {
  if (library.sort !== field) return ''
  return library.direction === 'asc' ? '↑' : '↓'
}

/* The arrow is decoration; this is what the control is called. The label goes
   in as the schema wrote it, since lowercasing a heading is right in English
   and wrong in German, where every one of these is a noun. */
function sortLabel(column: { field: string; label: string }): string {
  const name = column.label
  if (library.sort !== column.field) return t('Sort by {column}', { column: name })
  return library.direction === 'asc'
    ? t('Sort by {column}, currently ascending', { column: name })
    : t('Sort by {column}, currently descending', { column: name })
}
</script>

<template>
  <div
    class="library"
    :class="{ 'library--detail': showDetail, 'library--folded': folded, 'library--reading': reading, 'library--docked': docked && showDetail }"
    :style="{ '--sidebar-width': `${sidebarWidth}px`, '--detail-width': `${detailWidth}px` }"
  >
    <!-- The page behind the drawer, dimmed, and a press on it closes it. -->
    <div v-if="drawer.modal.value" class="library__scrim" data-scrim @click="drawer.hide()"></div>

    <aside
      ref="sidebar"
      class="library__sidebar"
      :class="{ 'library__sidebar--open': drawer.open.value }"
      data-drag-scroll
      :role="drawer.modal.value ? 'dialog' : undefined"
      :aria-modal="drawer.modal.value ? 'true' : undefined"
      :aria-label="drawer.modal.value ? t('Libraries') : undefined"
      @keydown="drawer.keydown"
    >
      <header v-if="narrow" class="library__drawer-bar">
        <h2 class="library__drawer-title">{{ t('Libraries') }}</h2>
        <button
          class="icon-button"
          type="button"
          :aria-label="t('Close')"
          :title="t('Close')"
          @click="drawer.hide()"
        >
          <AppIcon name="close" :size="22" />
        </button>
      </header>

      <!--
        Personal and group libraries share one level. "My Library" is the
        personal one, whatever the account is called: the row is the library,
        not its owner. Only the active library unfolds its collections and
        views beneath it.

        The views belong to a library rather than sitting above the list of
        them: "Trash" under a group is that group's trash, and one Trash over
        a list of libraries invited the reading that there is only the one.
      -->
      <nav class="library__libraries" :aria-label="t('Libraries')" @click="leaveDrawer">
        <template v-for="entry in library.libraries" :key="entry.id">
          <!--
            A drop here means one of two things, and which one is which library
            it is: this one takes the item out of the collection being shown,
            another one copies it over there.
          -->
          <div
            class="library__nav-row"
            :class="{ 'library__nav-row--over': lights(`library:${entry.id}`), 'drop-confirmed': carry.confirmed.value === `library:${entry.id}` }"
            :data-drop="`library:${entry.id}`"
          >
            <!-- At most one library unfolds; all may be collapsed without
                 changing what the item list and detail pane show. -->
            <button
              class="library__twisty-button"
              type="button"
              :aria-label="entry.id === expandedLibraryId ? t('Collapse') : t('Expand')"
              :aria-expanded="entry.id === expandedLibraryId"
              @click="toggleLibrary(entry.id)"
            >
              <AppIcon
                name="chevron-right"
                :size="18"
                :class="['library__chevron', { 'library__chevron--open': entry.id === expandedLibraryId }]"
              />
            </button>

            <button
              type="button"
              :class="['library__library', { 'library__library--current': showingWholeOf(entry.id) }]"
              :aria-current="showingWholeOf(entry.id) ? 'true' : undefined"
              @click="openLibrary(entry.id)"
            >
              <SidebarIcon :name="entry.type === 'user' ? 'library' : 'group'" />
              <span class="library__label" dir="auto">{{ libraryLabel(entry) }}</span>
            </button>

            <!--
              The library's own plus, beside the name the collections hang
              from, and the same control a collection row carries: this row is
              the top level, so its plus makes a collection there. Only on the
              library being read -- the tree below belongs to that one, and a
              plus on another would be a write to a library nothing on screen
              is showing.
            -->
            <span
              v-if="entry.id === library.libraryId && library.writable"
              class="library__actions"
            >
              <button
                class="library__action"
                type="button"
                :aria-label="t('New collection')"
                :title="t('New collection')"
                @click="startNew(null)"
              >
                <AppIcon name="plus" :size="18" />
              </button>
            </span>
          </div>

          <!--
            The desktop client's order, which is not quite the web library's:
            what has been read lately sits above the collections, and the
            views of the whole library sit below them. Every row shares the
            collections' twisty column, so a view and a collection line up.
          -->
          <div
            v-if="entry.id === library.libraryId && entry.id === expandedLibraryId"
            class="library__scopes library__scopes--nested"
            role="group"
            :aria-label="libraryLabel(entry)"
          >
            <div class="library__scope-row">
              <span class="library__twisty" aria-hidden="true"></span>
              <button
                type="button"
                :class="['library__scope', { 'library__scope--current': library.scope === 'recentlyread' }]"
                :aria-current="library.scope === 'recentlyread' ? 'true' : undefined"
                @click="library.selectScope('recentlyread')"
              >
                <SidebarIcon name="recent" />
                <span class="library__label">{{ t('Recently Read') }}</span>
              </button>
            </div>

            <CollectionTree
              v-if="library.collections.length"
              :nodes="library.collections"
              :selected="library.collectionKey"
              :editable="library.writable"
              :carrying="carry.carrying.value !== null || fileDrop.target.value !== null"
              :over="carry.target.value ?? fileDrop.target.value"
              :confirmed="carry.confirmed.value"
              @select="library.selectCollection($event)"
              @add="startNew($event)"
              @settings="startSettings($event)"
              @remove="startDelete($event)"
              @carry="carryCollection($event.node, $event.event)"
            />

            <!-- A group has no My Publications: publishing is something an
                 account does with its own library. Dropping a work here is how
                 the desktop client publishes one, and it opens the same
                 questions rather than publishing on the spot. -->
            <div
              v-if="entry.type === 'user'"
              class="library__scope-row"
              :class="{ 'library__scope-row--over': lit('publications:') }"
              data-drop="publications:"
            >
              <span class="library__twisty" aria-hidden="true"></span>
              <button
                type="button"
                :class="['library__scope', { 'library__scope--current': library.scope === 'publications' }]"
                :aria-current="library.scope === 'publications' ? 'true' : undefined"
                @click="library.selectScope('publications')"
              >
                <SidebarIcon name="publications" />
                <span class="library__label">{{ t('My Publications') }}</span>
              </button>
            </div>

            <div class="library__scope-row">
              <span class="library__twisty" aria-hidden="true"></span>
              <button
                type="button"
                :class="['library__scope', { 'library__scope--current': library.scope === 'duplicates' }]"
                :aria-current="library.scope === 'duplicates' ? 'true' : undefined"
                @click="library.selectScope('duplicates')"
              >
                <SidebarIcon name="duplicates" />
                <span class="library__label">{{ t('Duplicate Items') }}</span>
              </button>
            </div>

            <div class="library__scope-row">
              <span class="library__twisty" aria-hidden="true"></span>
              <button
                type="button"
                :class="['library__scope', { 'library__scope--current': library.scope === 'unfiled' }]"
                :aria-current="library.scope === 'unfiled' ? 'true' : undefined"
                @click="library.selectScope('unfiled')"
              >
                <SidebarIcon name="unfiled" />
                <span class="library__label">{{ t('Unfiled Items') }}</span>
              </button>
            </div>

            <div
              class="library__scope-row"
              :class="{ 'library__scope-row--over': lit('trash:'), 'drop-confirmed': carry.confirmed.value === 'trash:' }"
              data-drop="trash:"
            >
              <span class="library__twisty" aria-hidden="true"></span>
              <button
                type="button"
                :class="['library__scope', { 'library__scope--current': library.scope === 'trash' }]"
                :aria-current="library.scope === 'trash' ? 'true' : undefined"
                @click="library.selectScope('trash')"
              >
                <SidebarIcon name="trash" />
                <span class="library__label">{{ t('Trash') }}</span>
              </button>
            </div>
          </div>

          <template v-if="entry.id === library.libraryId">
            <!-- Below the list rather than over it, so the tree does not move
                 down while the question is being read. -->
            <ConfirmBox
              v-if="pending?.kind === 'delete'"
              class="library__confirm"
              role="alert"
              danger
              :action="t('Delete')"
              :busy="busy"
              :error="collectionError"
              @confirm="confirmDelete"
              @cancel="cancel"
            >
              {{ t('Delete “{name}”?', { name: pending.target.data.name }) }}
              {{ t('The items in it stay in the library.') }}
            </ConfirmBox>
          </template>
        </template>
      </nav>

      <section v-if="library.tags.length" class="library__panel">
        <h2 class="library__panel-title">{{ t('Tags') }}</h2>
        <!--
          The pill is the list item rather than the button inside it, because a
          writable library puts two controls in it: the name, which narrows the
          list, and a pencil, which renames the tag everywhere. They share one
          outline so the pair still reads as one tag.
        -->
        <ul :id="`library-${library.libraryId}-tags`" class="library__tags">
          <!-- Memoised, like the item rows: up to five thousand pills, each with
               two translated labels, were rendered again on every keystroke
               and every frame of a drag elsewhere on the screen. -->
          <TagPill
            v-for="tag in orderedTags"
            :key="`${library.libraryId}:${tag.type}:${tag.tag}`"
            v-memo="[tag, selectedTagNames.has(tag.tag), library.writable, locale, tagColors.get(tag.tag)?.color]"
            class="library__tag"
            :class="{ 'library__tag--on': selectedTagNames.has(tag.tag) }"
            :name="tag.tag"
            :automatic="tag.type === 1"
            :color="tagColors.get(tag.tag)?.color"
            :selected="selectedTagNames.has(tag.tag)"
            filterable
            :rename="library.writable ? (name) => renameTag(tag, name) : undefined"
            :num-items="tag.numItems"
            @filter="library.toggleTag(tag.tag)"
          />
        </ul>
      </section>
    </aside>

    <PaneSplitter
      class="library__grip library__grip--sidebar"
      :width="sidebarWidth"
      :min="SIDEBAR.min"
      :max="SIDEBAR.max"
      :preferred="SIDEBAR.preferred"
      :label="t('Sidebar width')"
      @update:width="resizeSidebar"
    />

    <!-- Files let go on the list, not on a row that takes them, are added on
         their own to the collection being shown. -->
    <section
      ref="listPane"
      class="library__list"
      :class="{ 'library__list--over': fileDrop.target.value === 'list:' }"
      data-file-drop="list:"
    >
      <header class="library__header" :class="{ 'library__header--searching': searching }">
        <button
          v-if="narrow"
          class="icon-button"
          type="button"
          aria-haspopup="dialog"
          :aria-expanded="drawer.modal.value"
          :aria-label="t('Libraries')"
          :title="t('Libraries')"
          @click="drawer.show()"
        >
          <AppIcon name="menu" :size="24" />
        </button>
        <h1 ref="itemsHeading" class="library__heading" dir="auto" tabindex="-1">{{ heading }}</h1>

        <!--
          One row of tools at the end of the header, the search last.
          Everything here acts on the list below, and a control that acts on
          the list belongs beside the one that narrows it rather than strung
          out across the width of the screen.

          Glyphs rather than words, and so each carries its name twice: as
          `aria-label`, which is what a screen reader announces, and as
          `title`, which is what a pointer reveals. A control with neither is a
          rebus.
        -->
        <div class="library__tools toolbar">
          <!-- First, as on the desktop's toolbar. -->
          <NewItemMenu v-if="offersNewItem" @create="createItem" />
          <AppMenu
            v-if="offersNewItem && !folded"
            :label="t('New Note')"
            icon="new-note"
            :entries="newNoteEntries"
            @choose="createNote($event === 'child' ? noteParent?.key : undefined)"
          />
          <AppMenu
            v-if="offersNewItem && attachEntries.length && !folded"
            :label="t('Add Attachment')"
            icon="attach"
            :entries="attachEntries"
            @choose="chooseAttachment"
          />

          <!--
            Checkboxes on demand: the way in for a finger, which has no
            modifier keys, and for a keyboard, which cannot press a row with
            one held. A mouse needs neither and is not made to use it —
            `Ctrl`-click and `Shift`-click work whether this is on or off.
          -->
          <button
            v-if="library.items.length && library.scope !== 'duplicates' && (!folded || selecting)"
            class="icon-button library__tool"
            :class="{ 'icon-button--on': selecting }"
            type="button"
            :aria-pressed="selecting"
            :aria-label="selecting ? t('Done selecting') : t('Select')"
            :title="selecting ? t('Done selecting') : t('Select')"
            @click="toggleSelecting()"
          >
            <SidebarIcon name="select" :size="22" />
          </button>

          <!--
            What the client calls Export Library… and Export Collection…: this
            list, written out as a file. Beside Select rather than inside it,
            because it is about what is on screen and not about what was
            picked out — the panes on the right export a selection.
          -->
          <button
            v-if="canExportView && !folded"
            class="icon-button library__tool"
            type="button"
            :aria-label="t('Export…')"
            :title="t('Export…')"
            @click="exportSelectionOrView()"
          >
            <SidebarIcon name="export" :size="22" />
          </button>

          <!-- Emptying the trash is the one errand that reaches items nobody
               picked out: the trash is a list of things already thrown away.
               It asks before it goes ahead, which is what makes a glyph enough
               for something this final.

               The same glyph the panes draw for deleting one item for good,
               because it is the same act on more of them — the bin with a
               cross through it, never the plain bin, which everywhere here
               means the trash an item can still come back out of. -->
          <button
            v-if="canEmpty && !folded"
            class="icon-button icon-button--danger library__tool"
            type="button"
            :aria-label="t('Empty the trash')"
            :title="t('Empty the trash')"
            @click="askToEmpty()"
          >
            <SidebarIcon name="deleteforever" :size="22" />
          </button>

          <!--
            The list of what has been published, and the page it is published
            on. The wizard promises the work "will be shown on your profile
            page"; this is where somebody standing in front of that list can go
            and read the page as everybody else does.
          -->
          <RouterLink
            v-if="library.scope === 'publications' && auth.user && !folded"
            class="icon-button library__tool"
            :aria-label="t('See your public page')"
            :title="t('See your public page')"
            :to="{ name: 'profile', params: { username: auth.user.username } }"
          >
            <SidebarIcon name="account" :size="22" />
          </RouterLink>

          <!--
            Closed, the search is one more glyph in the row; open, it is the
            field it always was. It opens when it is pressed and closes again
            when it is left empty, so the width it takes is the width it is
            using — and it stays open while it holds a term, because a list
            filtered by a word nothing on screen shows is a list that looks
            wrong for no reason.
          -->
          <div class="library__search" :class="{ 'library__search--open': searching }">
            <button
              v-if="!searching"
              class="icon-button library__tool"
              type="button"
              :aria-label="t('Search this library')"
              :title="t('Search this library')"
              @click="openSearch"
            >
              <AppIcon name="search" :size="22" />
            </button>
            <template v-else>
              <AppIcon
                name="search"
                :size="20"
                class="library__search-icon"
              />
              <input
                ref="searchField"
                v-model="searchText"
                dir="auto"
                class="library__search-field"
                type="search"
                :placeholder="t('Search')"
                :aria-label="t('Search this library')"
                @blur="closeSearchIfEmpty"
                @keydown.esc.stop="escapeSearch"
              />
              <button
                v-if="searchText"
                class="library__search-clear"
                type="button"
                :aria-label="t('Clear search')"
                @click="clearSearch"
              >
                <AppIcon name="close" :size="20" />
              </button>
            </template>
          </div>

          <AppMenu
            v-if="folded && moreEntries.length"
            :label="t('More')"
            icon="more"
            plain
            :entries="moreEntries"
            @choose="chooseMore"
          />
        </div>
      </header>

      <p v-if="library.failure" class="library__state library__state--error" role="alert">
        {{ library.failure }}
      </p>

      <p v-if="itemError" class="library__state library__state--error" role="alert">
        {{ itemError }}
      </p>

      <!--
        Asked in the list, above the rows it is about. Deleting out of the
        trash is the only thing in this interface that cannot be undone, so it
        is the only one that asks.
      -->
      <ConfirmBox
        v-if="removing.length || emptying || unpublishing"
        class="library__confirm"
        role="alert"
        :danger="!unpublishing"
        :action="unpublishing ? t('Remove') : t('Delete')"
        :busy="itemBusy"
        @confirm="
          unpublishing ? unpublishItem(unpublishing) : emptying ? emptyTrash() : deleteItems(removing)
        "
        @cancel="cancelRemoval"
      >
        <template v-if="emptying">
          {{ t('Delete everything in the trash?') }} {{ t('This cannot be undone.') }}
        </template>
        <!-- Named while there is one, counted once there are several: five
             titles in a sentence is not a sentence anybody reads. -->
        <template v-else-if="removing.length === 1">
          {{ t('Delete “{name}” for good?', { name: titleOf(removing[0]) }) }}
          {{ t('This cannot be undone.') }}
        </template>
        <template v-else-if="removing.length">
          {{ t('Delete {count} items for good?', { count: removing.length }) }}
          {{ t('This cannot be undone.') }}
        </template>
        <!-- Nothing is deleted here, and the sentence says so: the work stays
             in the library, and what goes is its place in the published list
             and that of the notes and files published with it. -->
        <template v-else-if="unpublishing">
          {{ t('Remove “{name}” from My Publications?', { name: titleOf(unpublishing) }) }}
          {{ t('It stays in your library, with its notes and files.') }}
        </template>
      </ConfirmBox>

      <!--
        A list of buttons rather than a table of rows. The columns are how the
        items are laid out, not what they are: a `role="row"` that is a button
        promises cell-by-cell navigation that nothing here implements, and the
        header cells are sort controls rather than headers.
      -->
      <div class="library__table">
        <div class="library__line table-head">
          <!-- One box for the whole page, and only while Select is on: a column
               of checkboxes over a list nobody is picking from is a column of
               questions nobody asked. It sits beside the grid rather than in
               it, so that the columns underneath line up with the headings. -->
          <span v-if="selecting && library.scope !== 'duplicates'" class="library__cell library__cell--check">
            <input
              type="checkbox"
              :checked="allSelected"
              :aria-label="t('Select everything shown')"
              @change="toggleAll()"
            />
          </span>
          <div class="library__row library__row--head">
            <span class="library__cell library__cell--icon"></span>
            <button
              v-for="column in columns"
              :key="column.field"
              type="button"
              class="library__cell library__cell--head"
              :aria-label="sortLabel(column)"
              @click="library.sortBy(column.field)"
            >
              <span aria-hidden="true">
                {{ column.label }} {{ sortIndicator(column.field) }}
              </span>
            </button>
          </div>
        </div>

        <template v-if="library.loading && !library.items.length">
          <!-- The rows about to arrive, as shapes: the same row and cells as
               an item, so each bar sits under its heading and a narrow screen
               drops the same columns. On screen the shapes say that the list is
               loading; a screen reader, which cannot see them, hears it said. -->
          <p class="library__state visually-hidden" role="status">{{ t('Loading…') }}</p>
          <ul class="library__items library__skeleton table-rows" aria-hidden="true">
            <li v-for="row in SKELETON_ROWS" :key="row" class="library__line">
              <span class="library__row library__row--skeleton">
                <span class="library__cell library__cell--icon">
                  <span class="skeleton skeleton--icon"></span>
                </span>
                <span class="library__cell library__cell--title"><span class="skeleton"></span></span>
                <span class="library__cell library__cell--creator"><span class="skeleton"></span></span>
                <span class="library__cell library__cell--date"><span class="skeleton"></span></span>
              </span>
            </li>
          </ul>
        </template>
        <template v-else>
          <p v-if="!library.items.length && !leavingRows && !leavingGroups" class="library__state" role="status">
            {{ emptyMessage }}
          </p>

          <DuplicateGroups
            v-if="library.scope === 'duplicates' && (library.duplicateGroups.length || !library.items.length)"
            :key="library.libraryId ?? undefined"
            :items="library.items"
            :groups="library.duplicateGroups"
            :selection="library.selectionKeys"
            :master="duplicateMaster"
            :tab-key="tabKey"
            :carried="[...carriedKeys]"
            :file-target="fileDrop.target.value"
            :takes-files="takesFilesUnder"
            @select="activateDuplicate($event)"
            @inspect="inspectDuplicate($event.key)"
            @focus="focusKey = $event"
            @carry="carryItem"
            @remove="removeKey"
            @keydown="listKey"
            @keydown.a="selectAllKey"
            @keydown.esc="library.clearSelection()"
            @leaving="leavingGroups = $event"
            @empty-focus="itemsHeading?.focus()"
          />
          <TransitionGroup
            v-else
            :key="library.libraryId ?? undefined"
            tag="ul"
            name="item-row"
            class="library__items table-rows"
            :aria-label="t('Items in {name}', { name: heading })"
            @keydown.a="selectAllKey"
            @keydown.esc="library.clearSelection()"
            @keydown="listKey"
            @before-leave="retireRow"
            @after-leave="releaseRow"
            @leave-cancelled="releaseRow"
          >
            <!-- Memoised on its library and what a row shows: the item, whether
                 it is picked out or being carried, whether checkboxes are drawn,
                 and the language.
                 Without it a splitter drag or a keystroke in the search field
                 rendered every row again, which at five hundred rows was most of
                 a frame. The store replaces an item rather than editing it, so a
                 changed item is a different object. -->
            <li
              v-for="item in library.items"
              :key="item.key"
              v-memo="[library.libraryId, item, selectedKeys.has(item.key), carriedKeys.has(item.key), selecting, locale, item.key === tabKey, fileDrop.target.value === `item:${item.key}`]"
              class="library__line"
            >
              <!-- The checkbox is a sibling of the row rather than inside it: a
                   checkbox within a button is neither, and a reader tabbing
                   through would find one control where there are two. -->
              <span v-if="selecting && library.scope !== 'duplicates'" class="library__cell library__cell--check">
                <input
                  type="checkbox"
                  :checked="selectedKeys.has(item.key)"
                  :aria-label="t('Select “{name}”', { name: titleOf(item) })"
                  @change="library.toggleSelected(item)"
                />
              </span>

              <!--
                Carried only where the library can be written to: a drag that can
                only ever be refused is a promise the interface should not make.
                `Delete` does what dropping on the trash does, so the keyboard is
                not the poor relation.
              -->
              <button
                type="button"
                :class="[
                  'library__row',
                  {
                    'library__row--selected row--current': selectedKeys.has(item.key),
                    'library__row--carried': carriedKeys.has(item.key),
                    'library__row--over': fileDrop.target.value === `item:${item.key}`,
                  },
                ]"
                :data-file-drop="takesFilesUnder(item) ? `item:${item.key}` : undefined"
                :aria-pressed="selectedKeys.has(item.key)"
                :data-row="item.key"
                :tabindex="item.key === tabKey ? 0 : -1"
                @focus="focusKey = item.key"
                @click="pressRow(item, $event)"
                @pointerdown="carryItem(item, $event)"
                @keydown.delete.prevent="removeKey(item)"
              >
                <span class="library__cell library__cell--icon">
                  <ItemTypeIcon :item-type="item.data.itemType" />
                </span>
                <span class="library__cell library__cell--title" dir="auto">{{ titleOf(item) }}</span>
                <span class="library__cell library__cell--creator" dir="auto">{{ item.meta?.creatorSummary ?? '' }}</span>
                <span class="library__cell library__cell--date">{{ item.meta?.parsedDate ?? '' }}</span>
              </button>
            </li>
          </TransitionGroup>
        </template>
      </div>

      <footer class="library__footer">
        <!-- An empty list has said so already. -->
        <span v-if="library.total">{{ t('{count} item | {count} items', library.total) }}</span>
        <AppButton
          v-if="library.hasMore"
          class="library__more"
          variant="outlined"
          size="small"
          :loading="library.loading"
          @click="library.loadMore()"
        >
          {{ t('Show more') }}
        </AppButton>
      </footer>
    </section>

    <!-- Only while there is a pane to size: a grip in the gutter of a column
         that is not there would be a divide between the list and nothing. -->
    <PaneSplitter
      v-if="showDetail"
      class="library__grip library__grip--detail"
      trailing
      :width="detailWidth"
      :min="DETAIL.min"
      :max="DETAIL.max"
      :preferred="DETAIL.preferred"
      :label="t('Detail width')"
      @update:width="resizeDetail"
    />

    <aside v-if="showDetail && library.libraryId !== null" class="pane library__detail">
      <MergePane
        v-if="library.scope === 'duplicates' && !duplicateInspection && duplicateReviewKeys.length > 1"
        :key="`${library.libraryId}:${[...duplicateReviewKeys].sort().join(',')}`"
        :stacked="reading"
        :keys="duplicateReviewKeys"
        :selected="library.selectionKeys"
        :writable="library.selectionChangeable"
        :removable="library.selectionRemovable"
        :load="library.prepareMerge"
        :merge="mergeSelection"
        @selection="library.selection = $event"
        @master="duplicateMaster = $event"
        @inspect="inspectDuplicate"
        @move="moving = [...library.selectedItems]"
        @trash="runOnItem(() => library.trashItems(library.selectionKeys))"
        @export="exportSelectionOrView()"
        @close="closeMergeReview()"
      />
      <ItemDetail
        v-else-if="library.selected && !docked"
        ref="detailPane"
        :stacked="reading || duplicateInspection || detailOrigin !== null"
        :item="library.selected"
        :children="library.children"
        :library-id="library.libraryId"
        :file-url="library.fileUrl"
        :writable="library.selected ? library.changeable(library.selected) : false"
        :removable="library.selected ? library.removable(library.selected) : false"
        :publishable="library.writable && library.library?.type === 'user'"
        :in-publications-view="library.scope === 'publications'"
        :save="saveSelected"
        :files-editable="library.filesEditable"
        @open="library.select($event)"
        @close="closeItemDetail()"
        @move="moving = [library.selected]"
        @trash="trashOpenItem(library.selected!)"
        @restore="runOnItem(() => library.trashItems([library.selected!.key], false))"
        @remove="askToRemove([library.selected!])"
        @publish="startPublishing(library.selected!)"
        @unpublish="askToUnpublish(library.selected!)"
        @rights="editingRights = library.selected"
        @export="exportItem(library.selected!)"
        @add-note="createNote(library.selected!.key)"
        @attach-file="chooseFiles({ parentItem: library.selected!.key })"
        @attach-link="linking = library.selected"
        @replace-file="chooseFiles({ replace: library.selected! })"
      />
      <!-- More than one row picked out: a count and the errands, because what
           several items have in common is what can be done to them rather than
           what their fields say. -->
      <ItemSelection
        v-else
        :count="library.selection.length"
        :writable="library.selectionChangeable"
        :removable="library.selectionRemovable"
        :trashed="selectionTrashed"
        :exportable="exportableItems(library.selectedItems).length > 0"
        @move="moving = [...library.selectedItems]"
        @trash="runOnItem(() => library.trashItems(library.selectionKeys))"
        @restore="runOnItem(() => library.trashItems(library.selectionKeys, false))"
        @remove="askToRemove([...library.selectedItems])"
        @export="exportSelectionOrView()"
        @close="library.clearSelection()"
      />
    </aside>

    <!-- Mounted only while it is open, so it opens focused on its field and
         starts empty every time rather than holding the last thing typed. -->
    <ModalTransition>
      <CollectionDialog
        v-if="pending?.kind === 'create'"
        :path="creatingPath"
        :busy="busy"
        :error="collectionError"
        @submit="submitCollection"
        @cancel="cancel"
      />
    </ModalTransition>

    <!-- Renaming, moving and deleting one collection, which are one dialog
         because they are one thought: this collection's settings. -->
    <ModalTransition>
      <CollectionSettingsDialog
        v-if="editing"
        :name="editing.data.name"
        :parent-key="editing.data.parentCollection || null"
        :places="places"
        :busy="busy"
        :error="collectionError"
        @submit="submitSettings"
        @remove="startDelete(editing)"
        @share="startSharing(editing)"
        @cancel="cancel"
      />
    </ModalTransition>

    <!-- The links that show one collection to whoever holds them. Not sync and
         not a permission: a page, at an address that can be sent to somebody
         with no account here. -->
    <ModalTransition>
      <ShareDialog
        v-if="sharing"
        :collection-name="sharing.data.name"
        :shares="shares.shares"
        :issued="shares.issued"
        :busy="shares.busy"
        :error="shares.error"
        @create="createShare"
        @revoke="revokeShare"
        @cancel="stopSharing"
      />
    </ModalTransition>

    <!--
      What is being carried, drawn under the pointer. The browser used to do
      this from the element itself; a carry made of pointer events has to say
      what it holds, or a finger is dragging nothing anybody can see.
    -->
    <div
      v-if="carry.carrying.value"
      class="library__cargo"
      :style="{ transform: carry.transform.value }"
      aria-hidden="true"
    >
      <span class="library__cargo-label" dir="auto">{{ carry.carrying.value.label }}</span>
      <span class="count-badge">{{ carry.carrying.value.count ?? 1 }}</span>
    </div>

    <!-- Dropping a row on a sidebar row, said in words: the collections of
         this library and the other libraries it could be copied to. -->
    <ModalTransition>
      <ItemDestinationDialog
        v-if="moving.length"
        :title="
          moving.length === 1 ? titleOf(moving[0]) : t('{count} item | {count} items', moving.length)
        "
        :count="moving.length"
        :places="places"
        :libraries="otherLibraries"
        :current-collection="currentCollection"
        :busy="itemBusy"
        :error="itemError"
        @submit="submitDestination"
        @cancel="moving = []"
      />
    </ModalTransition>

    <!-- Everything the desktop client asks before it publishes something,
         asked in the same order. Mounted only while it is open, so it always
         starts on its first page. -->
    <ModalTransition>
      <PublicationsDialog
        v-if="publishing"
        :title="titleOf(publishing)"
        :has-files="publishHasFiles"
        :has-notes="publishHasNotes"
        :has-rights="publishHasRights"
        :busy="itemBusy"
        :error="itemError"
        @submit="submitPublication"
        @cancel="publishing = null"
      />
    </ModalTransition>

    <!-- The licence of a published work, and the Rights field of anything
         else: one dialog, because they are one field. -->
    <ModalTransition>
      <RightsDialog
        v-if="editingRights"
        :title="titleOf(editingRights)"
        :rights="(editingRights.data.rights as string) ?? ''"
        :busy="itemBusy"
        :error="itemError"
        @submit="submitRights"
        @cancel="editingRights = null"
      />
    </ModalTransition>

    <!-- Which format the file is written in — the client's export options
         dialog, with the one question altero's four formats leave it. -->
    <ModalTransition>
      <ExportDialog
        v-if="exporting"
        :scopes="exporting"
        :link="exportLink"
        @close="exporting = null"
      />
    </ModalTransition>

    <ModalTransition>
      <ShortcutSheet v-if="showingShortcuts" @close="showingShortcuts = false" />
    </ModalTransition>

    <!-- The picker every *Attach File…*, *Add File…* and *Replace File…* opens.
         Hidden, and pressed from those, since the button that opens it is the
         one a reader recognises. -->
    <input ref="picker" class="library__picker" type="file" tabindex="-1" aria-hidden="true" @change="chosen" />

    <ModalTransition>
      <WebLinkDialog
        v-if="linking"
        :busy="linkBusy"
        :error="linkError"
        @submit="attachLink"
        @cancel="closeLink"
      />
    </ModalTransition>

    <UploadProgress />
  </div>
</template>

<style scoped>
@import '@/styles/surfaces.css';

/*
 * Not inherited, for they change with every frame of a drag: every row and tag
 * in the library would be styled again each time. A browser that does not know
 * the rule inherits them, and is only slower.
 */
@property --sidebar-width {
  syntax: '<length>';
  inherits: false;
  initial-value: 0px;
}

@property --detail-width {
  syntax: '<length>';
  inherits: false;
  initial-value: 0px;
}

/*
 * The sidebar's width is whatever the reader dragged it to, kept in
 * `--sidebar-width` so that the grid and the grip sitting in the gutter read it
 * from one place. `position: relative` is what the grip positions against.
 */
.library {
  display: grid;
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
  gap: var(--md-spacing-4);
  align-items: start;
  position: relative;
}

/* The item takes what it was given and the list takes the rest. An abstract is
   prose, often several hundred words of it, and in a column narrow enough to be
   a sidebar it is a ribbon of text nobody reads -- so the pane starts wide, and
   which of the two deserves the room after that is the reader's to say. */
.library--detail {
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr) var(--detail-width);
}

/* Both grips sit in the middle of the gap the grid already leaves, so the
   panes stay exactly as far apart as they were. They ask for the widths, which
   nothing else inside the library is handed. */
.library__grip--sidebar,
.library__grip--detail {
  --sidebar-width: inherit;
  --detail-width: inherit;
}

.library__grip--sidebar {
  inset-inline-start: calc(var(--sidebar-width) + var(--md-spacing-4) / 2);
}

.library__grip--detail {
  inset-inline-end: calc(var(--detail-width) + var(--md-spacing-4) / 2);
  --splitter-offset: 50%;
}

/* Both side panes stay on screen while the list scrolls past them, and scroll
   on their own when they are taller than the window. */
.library__sidebar,
.library__detail {
  position: sticky;
  top: calc(var(--shell-bar) + var(--md-spacing-4));
  max-height: calc(100vh - var(--shell-bar) - 2 * var(--md-spacing-4));
  overflow-y: auto;
  overscroll-behavior: contain;
}

.library__sidebar {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: var(--md-spacing-4);
  /* Room for the outline of a focused row, which the scrolling would clip. */
  margin: -3px;
  padding: 3px;
}

.library__drawer-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.library__drawer-title {
  margin: 0;
  font-size: var(--md-sys-typescale-title-medium-size);
}

.library__libraries,
.library__scopes {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}

/*
 * One step in from the library the views and collections belong to, and no
 * more: the twisty column each of those rows carries is already most of an
 * indent, and adding a level's worth on top of it pushes the whole list into
 * the middle of the column. The column can be widened now, but a tree indents
 * per level and the deepest branch is the one that has to survive the
 * narrowest setting.
 *
 * Indentation carries the hierarchy without a vertical guide beside it.
 */
.library__scopes--nested {
  margin-inline-start: 0.3rem;
  padding-inline-start: 0.35rem;
}

/* The twisty on a library row, in the same column the collections use, so a
   library and a collection line up down the left. */
.library__twisty-button {
  display: grid;
  flex: none;
  place-items: center;
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: var(--md-sys-color-on-surface-variant);
  cursor: pointer;
}

.library__chevron {
  transition: transform 120ms ease;
}

.library__chevron--open {
  --icon-angle: 90deg;
}

/* Every row in this column is something to click and the controls that act on
   it, and the views and collections carry a twisty column besides, so a view
   and a collection put their icon in the same place. Only a collection with
   children draws anything in that first column; the rest hold it open. */
.library__nav-row,
.library__scope-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 0.15rem;
}

.library__scope-row {
  padding-inline-start: 0.15rem;
}

.library__twisty {
  flex: none;
  width: 1rem;
}

/* After the two rules above rather than beside the other coarse-pointer block,
   because a media query adds no specificity: the plain `width` would win on
   whichever of them came last. The tree's twisty grows for a fingertip, so the
   column the views hold open has to grow with it or the collections stand a
   finger's width to the right of every other row. */
@media (pointer: coarse) {
  .library__twisty-button,
  .library__twisty {
    width: 2.25rem;
  }

  .library__twisty-button {
    height: 2.25rem;
  }
}

.library__library,
.library__scope {
  display: flex;
  align-items: center;
  gap: var(--md-spacing-2);
  min-width: 0;
  padding: 0.35rem 0.6rem;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
}

/* The row is the flex parent now, so the button takes what is left of it and
   matches the padding a collection's name button uses. */
.library__scope {
  flex: 1;
  padding: 0.3rem 0.4rem;
}

.library__library {
  flex: 1;
}

.library__library:hover,
.library__scope:hover {
  background: var(--md-sys-state-hover-surface);
}

.library__library--current,
.library__scope--current {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

.library__library {
  font-weight: 500;
}

.library__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.library__panel {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-2);
}

/*
 * Sentence case, as base.css says headings are here: an uppercased string is
 * read letter by letter by some screen readers, and Material 3 stopped
 * shouting labels. A hairline under the word does the separating that the caps
 * were doing.
 */
.library__panel-title {
  margin: 0;
  padding-bottom: 0.3rem;
  border-bottom: 1px solid var(--md-sys-color-outline-variant);
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
  font-weight: var(--md-sys-typescale-weight-medium);
}

/* An outline rather than a fill on the row a drag is over, so it does not
   look like the row that is selected. */
.library__nav-row--over,
.library__scope-row--over,
.library__row--over {
  border-radius: var(--md-sys-shape-corner-small);
  outline: 2px solid var(--md-sys-color-primary);
  outline-offset: -1px;
}

/* The list itself, lit from inside while a file over it would be added to
   the collection it shows. */
.library__list--over {
  outline: 2px solid var(--md-sys-color-primary);
  outline-offset: -2px;
}

/* Pressed only by script, from the buttons that name what it is for. */
.library__picker {
  display: none;
}

/* The row being carried, dimmed so that the pointer is visibly taking
   something out of the list rather than duplicating it in place. */
.library__row--carried {
  opacity: 0.5;
}

/*
 * What is being carried, following the pointer.
 *
 * Offset down and towards inline end so that a fingertip is not covering the thing
 * it is holding, and `pointer-events: none` so it never becomes what is under
 * the pointer -- which is how the drop target is found.
 */
.library__cargo {
  display: flex;
  align-items: center;
  gap: var(--md-spacing-2);
  position: fixed;
  /* Placed by `transform`, which moves it without laying the page out again
     on every frame of a drag. */
  top: 0;
  inset-inline-start: 0;
  will-change: transform;
  z-index: 25;
  max-width: 16rem;
  margin-block: 0.75rem 0;
  margin-inline: 0.75rem 0;
  padding: 0.3rem 0.7rem;
  border-radius: var(--md-sys-shape-corner-medium);
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
  box-shadow: 0 2px 10px rgb(0 0 0 / 25%);
  font-size: var(--md-sys-typescale-body-medium-size);
  white-space: nowrap;
  overflow: hidden;
  pointer-events: none;
}

.library__cargo-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Over the end of the row rather than beside it, so that a name has the whole
   width until the pointer arrives. A finger has no way to ask, so for one the
   control is simply there. */
.library__actions {
  position: absolute;
  inset-inline-end: 0.25rem;
  display: flex;
  opacity: 0;
  transition: opacity 120ms ease;
}

.library__nav-row:hover .library__actions,
.library__nav-row:focus-within .library__actions {
  opacity: 1;
}

.library__nav-row:hover .library__library:not(:only-child),
.library__nav-row:focus-within .library__library:not(:only-child) {
  padding-inline-end: 2rem;
}

.library__action {
  display: grid;
  place-items: center;
  /* 24 CSS pixels square, the smallest target WCAG 2.2 accepts (2.5.8). The
     glyph inside it stays the size it was. */
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: var(--md-sys-color-on-surface-variant);
  cursor: pointer;
}

.library__action:hover {
  background: var(--md-sys-state-hover-surface);
  color: var(--md-sys-color-on-surface);
}

/* A pointer that cannot hover cannot reveal anything, and a phone showing the
   sidebar is showing all of it. */
@media (hover: none) {
  .library__actions {
    position: static;
    opacity: 1;
  }
}

/*
 * What a fingertip needs, which is roughly a centimetre in each direction.
 * The rows and the controls grow; the type and the icons in them do not.
 */
@media (pointer: coarse) {
  .library__action,
  .library__search-clear {
    width: 2.25rem;
    height: 2.25rem;
  }

  /* The glyphs over the list are the smallest targets on this screen, and the
     one a finger reaches for most. The closed search grows with them, since it
     is one of them until it is pressed. */
  .library__tool,
  .library__search {
    width: 2.5rem;
    height: 2.5rem;
  }

  .library__search--open {
    height: auto;
  }

  .library__library,
  .library__scope {
    padding: 0.6rem 0.5rem;
  }

  .library__row:not(.library__row--head) {
    padding-block: var(--md-spacing-3);
  }
}

/* A press held on a row is a carry, so the browser's own answer to a held
   press must not land on top of it. */
.library__row {
  user-select: none;
  -webkit-touch-callout: none;
}

.library__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
  margin: 0;
  padding: 0;
  max-height: 14rem;
  overflow-y: auto;
  list-style: none;
}

.library__list {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-3);
  min-width: 0;
}

.library__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-spacing-4);
}

/* The glyph, rather than the room around it, lines up with the page's edge. */
.library__header > .icon-button {
  margin-inline-start: calc(-1 * var(--md-spacing-2));
}

.library__heading {
  /* Takes what is left and gives it up first: a collection with a long name
     shortens its heading rather than pushing the tools off the end, and when
     even that is not enough the tools wrap to a line of their own. */
  flex: 1 1 8rem;
  min-width: 0;
  margin: 0;
  overflow: hidden;
  font-size: var(--md-sys-typescale-title-large-size, 1.35rem);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Everything that acts on the list, gathered at the end of the header. */
.library__tools {
  display: flex;
  flex: 0 1 auto;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-spacing-1);
  min-width: 0;
  margin-inline-start: auto;
}

.library__search {
  display: flex;
  flex: none;
  align-items: center;
  gap: var(--md-spacing-2);
  /* Closed, it is exactly one tool wide, and the border and background are the
     tool's own -- which is none, so that a row of glyphs reads as a row. */
  width: calc(2.25rem + 2px);
  border: 1px solid transparent;
  border-radius: var(--md-sys-shape-corner-medium);
  transition: width 180ms ease;
}

@media (pointer: coarse) {
  .library__search {
    width: calc(2.5rem + 2px);
  }
}

.library__search--open {
  /* Wide enough for a phrase, and never more than a screenful: on a phone the
     header is the width of the window, and a field that took all of it would
     leave the heading nowhere to go. */
  width: min(18rem, 60vw);
  padding: 0.3rem 0.6rem;
  /* A control's own border has to be discernible: `outline`, not the divider. */
  border-color: var(--md-sys-color-outline);
  background: var(--md-sys-color-surface);
}

.library__search:focus-within {
  border-color: var(--md-sys-color-primary);
}

/* The width is a nicety; somebody who has asked for less movement gets the
   field at once instead. */
@media (prefers-reduced-motion: reduce) {
  .library__search {
    transition: none;
  }
}

.library__search-icon {
  flex: none;
  color: var(--md-sys-color-on-surface-variant);
}

.library__search-field {
  flex: 1;
  min-width: 0;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  outline: none;
}

/* WebKit draws a cancel button of its own inside a search field; two of them
   side by side is one too many. */
.library__search-field::-webkit-search-cancel-button {
  appearance: none;
}

.library__search-clear {
  display: grid;
  flex: none;
  place-items: center;
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--md-sys-shape-corner-full);
  background: none;
  color: var(--md-sys-color-on-surface-variant);
  cursor: pointer;
}

.library__search-clear:hover {
  background: var(--md-sys-state-hover-surface);
  color: var(--md-sys-color-on-surface);
}

/* A table rather than a card: what bounds it is the filled strip its headings
   sit in, the rule under that, and the hairlines between its rows. A fill
   behind the rows themselves would tint the thing being read, and an outline
   around the whole is the box this interface stopped drawing -- see
   docs/design.md. */
.library__table {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  /* Its own width decides how a row is set, since an open item narrows the
     list on any screen. */
  container-type: inline-size;
}

.library__items {
  margin: 0;
  padding: 0;
  list-style: none;
}

/* A row and the box that picks it out, side by side. The box is outside the
   grid the cells live in, and the same width on the heading line, so turning
   Select on shifts the whole table across rather than pulling the columns out
   of line with their headings. */
.library__line {
  display: flex;
  align-items: stretch;
}

.library__line > .library__row {
  flex: 1;
  min-width: 0;
}

.library__cell--check {
  display: grid;
  flex: none;
  place-items: center;
  width: 2.5rem;
}

/* The box is the target -- the cell around it takes no click -- so it carries
   the 24 CSS pixels WCAG 2.2 asks of one (2.5.8), and more where the pointer
   is a fingertip. */
.library__cell--check input {
  width: 1.5rem;
  height: 1.5rem;
  accent-color: var(--md-sys-color-primary);
}

@media (pointer: coarse) {
  .library__cell--check {
    width: 3rem;
  }

  .library__cell--check input {
    width: 1.75rem;
    height: 1.75rem;
  }
}

/* The title is what the row is for, so it is the last thing to give way: two
   shares against the creator's one, and a floor under it. Creator and date can
   be read from the item once it is open; a row whose title has been squeezed to
   two letters cannot be read at all. */
.library__row {
  display: grid;
  grid-template-columns: 1.25rem minmax(7rem, 2fr) minmax(0, 1fr) minmax(0, 6.5rem);
  align-items: center;
  gap: var(--md-spacing-3);
  width: 100%;
  padding: 0.45rem var(--md-spacing-4);
  /* The hairline belongs to the line rather than to the row: a row is the last
     child of its line whether or not a checkbox is beside it, so a rule drawn
     here and taken off `:last-child` comes off every row. */
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
}

.library__row--head {
  padding-block: 0;
  cursor: default;
}

/* Chained rather than listed in one `:not()`, which older browsers drop; and
   without the selected row, whose own fill this would otherwise paint over. */
.library__row:hover:not(.library__row--head):not(.library__row--skeleton):not(.library__row--selected) {
  background: var(--md-sys-state-hover-surface);
}

.library__row--selected {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

.library__cell {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.library__cell--title {
  color: inherit;
}

/* Dates line up under one another rather than wandering by digit. */
.library__row > .library__cell:last-child {
  font-variant-numeric: tabular-nums;
}

.library__cell--icon {
  display: grid;
  place-items: center;
}

.library__row--skeleton {
  cursor: default;
}

/* A line of text rather than a block: as tall as a capital, centred where the
   words would be, so the row keeps the height an item's row has. */
.library__row--skeleton .skeleton {
  display: inline-block;
  block-size: 0.7em;
  vertical-align: middle;
}

/* Each column as wide as what it usually holds, the title varying most, so the
   block reads as a table of items rather than a page of text. */
.library__row--skeleton .library__cell--title .skeleton {
  inline-size: 78%;
}

.library__line:nth-child(3n + 2) .library__cell--title .skeleton {
  inline-size: 56%;
}

.library__line:nth-child(3n) .library__cell--title .skeleton {
  inline-size: 90%;
}

.library__row--skeleton .library__cell:nth-child(3) .skeleton {
  inline-size: 58%;
}

.library__line:nth-child(2n) .library__cell:nth-child(3) .skeleton {
  inline-size: 42%;
}

.library__row--skeleton .library__cell:nth-child(4) .skeleton {
  inline-size: 2.6em;
}

.library__row--skeleton .skeleton--icon {
  inline-size: 16px;
  block-size: 16px;
  margin: 2px;
  border-radius: 3px;
}

.library__cell--head {
  padding: 0.45rem 0;
  border: none;
  background: none;
  font: inherit;
  font-weight: 500;
  text-align: start;
  cursor: pointer;
}

.library__state {
  margin: 0;
  padding: var(--md-spacing-4);
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.library__state--error {
  color: var(--md-sys-color-error);
}

.library__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-3);
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.library__detail {
  animation: detail-arrive var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
}

@keyframes detail-arrive {
  from {
    opacity: 0;
  }

  to {
    opacity: 1;
  }
}

/*
 * A list too narrow for columns sets a row in two lines: the title, and who
 * wrote it and when under it. The headings stay, since they are what sorts.
 */
@container (max-width: 36rem) {
  .library__row:not(.library__row--head) {
    grid-template-columns: 2rem auto minmax(0, 1fr);
    gap: 0;
  }

  .library__row--head {
    grid-template-columns: auto auto auto minmax(0, 1fr);
    gap: var(--md-spacing-4);
  }

  .library__row--head .library__cell--icon {
    display: none;
  }

  .library__row:not(.library__row--head) .library__cell--icon {
    grid-row: 1 / span 2;
    justify-content: start;
  }

  .library__cell--title {
    grid-column: 2 / -1;
  }

  .library__cell--creator,
  .library__cell--date {
    grid-row: 2;
    font-size: var(--md-sys-typescale-body-small-size);
  }

  .library__cell--creator {
    grid-column: 2;
  }

  .library__cell--date {
    grid-column: 3;
  }

  .library__cell--creator:not(:empty) + .library__cell--date:not(:empty)::before {
    content: '·';
    margin-inline: 0.4em;
  }
}

/* A browser that cannot measure the list keeps what a row is for. */
@supports not (container-type: inline-size) {
  @media (max-width: 60rem) {
    .library__row {
      grid-template-columns: auto minmax(0, 1fr);
    }

    .library__cell:nth-child(3),
    .library__cell:nth-child(4) {
      display: none;
    }
  }
}

/* ---- The tree as a drawer ---- */

@media (max-width: 60rem) {
  .library {
    grid-template-columns: minmax(0, 1fr);
  }

  .library--detail {
    grid-template-columns: minmax(0, 1fr) minmax(0, min(var(--detail-width), 50%));
  }

  .library__grip {
    display: none;
  }

  .library__sidebar {
    position: fixed;
    z-index: 22;
    top: 0;
    bottom: 0;
    inset-inline-start: 0;
    width: min(20rem, 85vw);
    max-height: none;
    margin: 0;
    padding: var(--md-spacing-3);
    padding-block-start: max(var(--md-spacing-3), env(safe-area-inset-top));
    padding-block-end: max(var(--md-spacing-3), env(safe-area-inset-bottom));
    background: var(--md-sys-color-surface);
    box-shadow: 0 0 24px rgb(0 0 0 / 25%);
    visibility: hidden;
    transform: translateX(-100%);
    transition:
      transform var(--md-sys-motion-duration-medium) var(--md-sys-motion-easing-standard),
      visibility 0s linear var(--md-sys-motion-duration-medium);
  }

  [dir='rtl'] .library__sidebar {
    transform: translateX(100%);
  }

  .library__sidebar--open,
  [dir='rtl'] .library__sidebar--open {
    visibility: visible;
    transform: none;
    transition-delay: 0s;
  }

  .library__scrim {
    position: fixed;
    z-index: 21;
    top: 0;
    bottom: 0;
    inset-inline: 0;
    background: rgb(0 0 0 / 45%);
    animation: detail-arrive var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
  }
}

/* ---- Tools folded into a menu: on a phone, and beside an open item ---- */

.library--folded .library__header {
  flex-wrap: nowrap;
  gap: var(--md-spacing-1);
}

.library--folded .library__tools {
  flex: none;
  flex-wrap: nowrap;
}

/* The open field takes the heading's place; the heading is still there to be
   read out, and to take the focus. */
.library--folded .library__header--searching .library__heading {
  position: absolute;
  width: 1px;
  height: 1px;
  clip-path: inset(50%);
}

.library--folded .library__header--searching .library__tools {
  flex: 1 1 0;
}

.library--folded .library__search--open {
  flex: 1 1 0;
  width: auto;
  min-width: 0;
}

/* ---- One pane at a time ---- */

@media (max-width: 40rem) {
  .library--detail {
    grid-template-columns: minmax(0, 1fr);
  }

  .library--reading .library__list {
    display: none;
  }

  /* The page itself, not a panel on it: a margin inside a margin is room an
     item's fields do not have. */
  .library--reading .library__detail {
    position: static;
    max-height: none;
    /* It is the page that scrolls, and a pane that could would cut off what
       stands out into its margin. */
    overflow: visible;
    background: none;
  }

  /* The rows run to the edges of the screen, which gives their text the room
     the page's own margin would take. */
  .library__table {
    margin-inline: calc(-1 * var(--page-inline));
  }

  .library--docked .library__list {
    padding-block-end: 4rem;
  }

  .library--docked .library__detail {
    position: fixed;
    z-index: 15;
    top: auto;
    bottom: 0;
    inset-inline: 0;
    max-height: none;
    padding-block-end: env(safe-area-inset-bottom);
    border-end-start-radius: 0;
    border-end-end-radius: 0;
    box-shadow: 0 0 12px rgb(0 0 0 / 20%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .library__sidebar {
    transition: none;
  }
}
</style>
