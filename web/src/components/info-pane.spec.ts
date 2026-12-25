import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { EMPTY_FIELDS_STORAGE_KEY, showEmptyFields } from '@/items/emptyfields'
import { loadLabels, resetLabels } from '@/items/labels'
import { writeEdits } from '@/notes/unsaved'
import { EditConflict } from '@/stores/library'
import type { ItemChanges, ItemEnvelope, SaveItem } from '@/stores/library'
import { useToastStore } from '@/stores/toasts'

import InfoPane from './InfoPane.vue'
import ItemDetail from './ItemDetail.vue'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

/* A schema of two types, enough to tell the order of the fields from the
   order the item happens to list them in. */
const SCHEMA = {
  itemTypes: { book: 'Book', film: 'Film' },
  fields: { itemType: 'Item Type', title: 'Title', date: 'Date', abstractNote: 'Abstract', url: 'URL' },
  creatorTypes: {},
  mappings: {},
  types: {
    book: { fields: ['title', 'abstractNote', 'date', 'url', 'rights', 'edition'], creatorTypes: ['author'] },
    film: { fields: ['title', 'abstractNote', 'date', 'url', 'rights'], creatorTypes: ['director'] },
  },
}

const BOOK: ItemEnvelope = {
  key: 'AAAA2345',
  version: 3,
  data: {
    itemType: 'book',
    date: '26.10.2026',
    title: 'SICP',
    url: 'https://example.org/sicp',
    dateAdded: '2026-10-01T10:00:00Z',
  },
  meta: {},
}

beforeEach(async () => {
  setActivePinia(createPinia())
  localStorage.removeItem(EMPTY_FIELDS_STORAGE_KEY)
  showEmptyFields.value = false
  requestMock.mockReset()
  resetLabels()
  requestMock.mockResolvedValue(SCHEMA)
  await loadLabels()
})

function pane(options: { editable?: boolean; save?: (changes: ItemChanges) => ReturnType<SaveItem> } = {}) {
  return mount(InfoPane, {
    props: { item: BOOK, editable: options.editable ?? true, save: options.save ?? vi.fn().mockResolvedValue(BOOK) },
    attachTo: document.body,
  })
}

function labels(wrapper: ReturnType<typeof pane>): string[] {
  return wrapper.findAll('dt').map((dt) => dt.text())
}

describe('InfoPane', () => {
  it('shows what an item says, in the schema’s order, where it cannot be changed', () => {
    const wrapper = pane({ editable: false })

    expect(labels(wrapper)).toEqual(['Item Type', 'Title', 'Date', 'URL', 'Date Added'])
    expect(wrapper.find('.info__value').exists()).toBe(false)
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('keeps the empty fields behind a button, and remembers which way it stands', async () => {
    const wrapper = pane()

    expect(labels(wrapper)).toEqual(['Item Type', 'Title', 'Author', 'Date', 'URL', 'Date Added'])

    await wrapper.get('.info__empty').trigger('click')
    expect(labels(wrapper)).toContain('Abstract')
    expect(localStorage.getItem(EMPTY_FIELDS_STORAGE_KEY)).toBe('shown')

    await wrapper.get('.info__empty').trigger('click')
    expect(labels(wrapper)).not.toContain('Abstract')
    expect(localStorage.getItem(EMPTY_FIELDS_STORAGE_KEY)).toBeNull()
  })

  it('lists every field of an item with nothing in it, until another is opened', async () => {
    const made = { ...BOOK, key: 'NEWW2345', data: { itemType: 'book', dateAdded: BOOK.data.dateAdded } }
    const wrapper = pane()
    await wrapper.setProps({ item: made })
    expect(labels(wrapper)).toContain('Edition')
    expect(wrapper.find('.info__empty').exists()).toBe(false)

    // Filling in the first field must not take the others away.
    await wrapper.setProps({ item: { ...made, version: 4, data: { ...made.data, title: 'Whales' } } })
    expect(labels(wrapper)).toContain('Edition')

    await wrapper.setProps({ item: BOOK })
    expect(labels(wrapper)).not.toContain('Edition')
  })

  it('shows every field of the type where it can, so an empty one can be filled', () => {
    showEmptyFields.value = true
    const wrapper = pane()

    // A book with no creators is offered one, after the title, in its
    // primary role.
    expect(labels(wrapper)).toEqual([
      'Item Type',
      'Title',
      'Author',
      'Abstract',
      'Date',
      'URL',
      'Rights',
      'Edition',
      'Date Added',
    ])
  })

  it('saves a field when Enter is pressed in it', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    const input = wrapper.get('textarea')
    await input.setValue('Structure and Interpretation')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ fields: { title: 'Structure and Interpretation' } })
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.get('[role="status"]').text()).toBe('Saved.')
  })

  it('saves a field when it is left', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Left behind')
    await wrapper.get('textarea').trigger('blur')
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ fields: { title: 'Left behind' } })
  })

  it('puts a field back on Escape and saves nothing', async () => {
    const save = vi.fn()
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Never mind')
    await wrapper.get('textarea').trigger('keydown', { key: 'Escape' })
    await flushPromises()

    expect(save).not.toHaveBeenCalled()
    expect(wrapper.get('.info__value').text()).toBe('SICP')
  })

  it('saves nothing for a field left as it was', async () => {
    const save = vi.fn()
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(save).not.toHaveBeenCalled()
  })

  it('takes a new line in the abstract, and saves it with Shift+Enter', async () => {
    showEmptyFields.value = true
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.findAll('.info__value')[1].trigger('click')
    const box = wrapper.get('textarea')
    await box.setValue('One line\nand another')
    await box.trigger('keydown', { key: 'Enter' })
    expect(save).not.toHaveBeenCalled()

    await box.trigger('keydown', { key: 'Enter', shiftKey: true })
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ fields: { abstractNote: 'One line\nand another' } })
  })

  it('edits a URL like any field, and opens it from a button of its own', async () => {
    const wrapper = pane()

    const open = wrapper.get('a.info__open')
    expect(open.attributes('href')).toBe('https://example.org/sicp')
    expect(open.attributes('target')).toBe('_blank')
    await wrapper.get('#info-AAAA2345-url-value').trigger('click')

    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('https://example.org/sicp')
    expect(wrapper.find('a.info__open').exists()).toBe(false)
  })

  it('keeps a URL a plain link where nothing can be edited', () => {
    const wrapper = pane({ editable: false })

    expect(wrapper.get('dd a').attributes('href')).toBe('https://example.org/sicp')
    expect(wrapper.find('a.info__open').exists()).toBe(false)
  })

  it('opens a field at the height of the value it replaces', async () => {
    /* So that nothing around it moves; jsdom lays nothing out, so the height
       is the one the value is said to have. */
    showEmptyFields.value = true
    const wrapper = pane()
    const shown = wrapper.get('#info-AAAA2345-abstractNote-value').element
    Object.defineProperty(shown, 'offsetHeight', { value: 57 })

    await wrapper.get('#info-AAAA2345-abstractNote-value').trigger('click')

    expect((wrapper.get('textarea').element as HTMLTextAreaElement).style.minHeight).toBe('57px')
  })

  it('takes a pasted line break in a field of one line as a space', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Structure\nand Interpretation')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ fields: { title: 'Structure and Interpretation' } })
  })

  it('draws what the server stamps quieter than what can be edited', () => {
    const fixed = pane().findAll('dd.info__fixed')

    expect(fixed.map((dd) => dd.text())).toHaveLength(1)
    expect(pane({ editable: false }).find('dd.info__fixed').exists()).toBe(false)
  })

  it('says how Zotero reads the date', () => {
    const wrapper = pane()

    expect(wrapper.get('.info__order').text()).toBe('d m y')
  })

  it('says why a save was refused, at the field', async () => {
    const save = vi.fn().mockRejectedValue(new ApiError('The item has changed since you read it', 412))
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Too late')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toBe('The item has changed since you read it')
  })

  it('shows both versions when somebody else changed the field, and writes neither', async () => {
    const theirs = { ...BOOK, version: 5, data: { ...BOOK.data, title: 'SICP, second edition' } }
    const save = vi.fn().mockRejectedValue(new EditConflict(theirs, { fields: { title: 'Mine' } }))
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    /* The store has put the stored item on the page by now. */
    await wrapper.setProps({ item: theirs })
    await flushPromises()

    const notice = wrapper.get('.conflict')
    expect(notice.text()).toContain('Changed elsewhere while you were editing.')
    expect(notice.text()).toContain('Local version: Mine')
    expect(notice.text()).toContain('Remote version: SICP, second edition')
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('writes the local version when it is chosen', async () => {
    const theirs = { ...BOOK, version: 5, data: { ...BOOK.data, title: 'Theirs' } }
    const save = vi
      .fn()
      .mockRejectedValueOnce(new EditConflict(theirs, { fields: { title: 'Mine' } }))
      .mockResolvedValue(theirs)
    const wrapper = pane({ save })
    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await wrapper.setProps({ item: theirs })
    await flushPromises()

    await wrapper.findAll('.conflict__choose')[0].trigger('click')
    await flushPromises()

    expect(save).toHaveBeenCalledTimes(2)
    expect(save).toHaveBeenLastCalledWith({ fields: { title: 'Mine' } })
    expect(wrapper.find('.conflict').exists()).toBe(false)
  })

  it('keeps the remote version without writing anything', async () => {
    const theirs = { ...BOOK, version: 5, data: { ...BOOK.data, title: 'Theirs' } }
    const save = vi.fn().mockRejectedValue(new EditConflict(theirs, { fields: { title: 'Mine' } }))
    const wrapper = pane({ save })
    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await wrapper.setProps({ item: theirs })
    await flushPromises()

    await wrapper.findAll('.conflict__choose')[1].trigger('click')
    await flushPromises()

    expect(save).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.conflict').exists()).toBe(false)
    expect(wrapper.get('.info__value').text()).toBe('Theirs')
  })

  it('keeps what is being typed when the field changes elsewhere, and asks on saving', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    await wrapper.setProps({ item: { ...BOOK, version: 5, data: { ...BOOK.data, title: 'Theirs' } } })
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('Mine')

    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(save).not.toHaveBeenCalled()
    expect(wrapper.get('.conflict').text()).toContain('Remote version: Theirs')
  })

  it('saves as usual when another field changed meanwhile', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    await wrapper.setProps({ item: { ...BOOK, version: 5, data: { ...BOOK.data, date: '1985' } } })
    await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ fields: { title: 'Mine' } })
  })

  it('changes the type straight away when nothing would be lost', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('select').setValue('film')
    await flushPromises()

    expect(save).toHaveBeenCalledWith({ itemType: 'film' })
    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false)
  })

  it('names the fields a type change would lose, and goes on only when told to', async () => {
    const save = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError('Changing the type loses edition', 409, { data: { fields: ['edition'] } }),
      )
      .mockResolvedValueOnce(BOOK)
    const wrapper = pane({ save })

    await wrapper.get('select').setValue('film')
    await flushPromises()

    const confirm = wrapper.get('[role="alertdialog"]')
    expect(confirm.text()).toContain('The following fields will be lost:')
    expect(confirm.text()).toContain('Edition')

    await confirm.findAll('button').find((button) => button.text() === 'Change')!.trigger('click')
    await flushPromises()

    expect(save).toHaveBeenLastCalledWith({ itemType: 'film', discard: ['edition'] })
  })

  it('puts the type back when the change is not wanted', async () => {
    const save = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError('Changing the type loses edition', 409, { data: { fields: ['edition'] } }),
      )
    const wrapper = pane({ save })

    await wrapper.get('select').setValue('film')
    await flushPromises()
    await wrapper
      .get('[role="alertdialog"]')
      .findAll('button')
      .find((button) => button.text() === 'Cancel')!
      .trigger('click')

    expect(save).toHaveBeenCalledTimes(1)
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('book')
  })
})

/* The browser's Back closes the pane on a phone without the field being left
   first, and only some browsers say that a field taken away has lost focus. */
describe('a field still open when the pane goes', () => {
  async function typing(save: () => ReturnType<SaveItem>) {
    const wrapper = pane({ save })
    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('textarea').setValue('Mine')
    return wrapper
  }

  function toasts(): string[] {
    return useToastStore().toasts.map((toast) => toast.message)
  }

  it('is saved', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = await typing(save)

    wrapper.unmount()
    await flushPromises()

    expect(save.mock.calls).toEqual([[{ fields: { title: 'Mine' } }]])
    expect(toasts()).toEqual([])
  })

  it('is said not to be saved where that fails', async () => {
    const wrapper = await typing(vi.fn().mockRejectedValue(new Error('offline')))

    wrapper.unmount()
    await flushPromises()

    expect(toasts()).toEqual(['Not saved.'])
  })

  it('is said not to be saved where somebody else changed it meanwhile', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = await typing(save)
    await wrapper.setProps({ item: { ...BOOK, version: 5, data: { ...BOOK.data, title: 'Theirs' } } })

    wrapper.unmount()

    expect(save).not.toHaveBeenCalled()
    expect(toasts()).toEqual(['Not saved. Changed elsewhere while you were editing.'])
  })

  it('is written before what would make that impossible', async () => {
    const save = vi.fn().mockResolvedValue(BOOK)
    const wrapper = await typing(save)

    await writeEdits()
    wrapper.unmount()

    expect(save.mock.calls).toEqual([[{ fields: { title: 'Mine' } }]])
  })
})

/* The pane stays on the page while the item in it changes, so an answer may
   come for an item that is no longer the one shown. */
describe('an answer that comes once another item is open', () => {
  const OTHER: ItemEnvelope = {
    key: 'BBBB2345',
    version: 4,
    data: { itemType: 'book', title: 'Another one', edition: '2nd', creators: [] },
    meta: {},
  }

  function detail() {
    let refuse = (_: unknown) => {}
    const save = vi.fn<SaveItem>(() => new Promise((_, reject) => (refuse = reject)))
    const wrapper = mount(ItemDetail, {
      props: {
        item: BOOK,
        children: [],
        libraryId: 1,
        fileUrl: (key: string) => `/file/${key}`,
        writable: true,
        save,
      },
      attachTo: document.body,
    })
    return { wrapper, save, refuse: (thrown: unknown) => refuse(thrown) }
  }

  function toasts(): string[] {
    return useToastStore().toasts.map((toast) => toast.message)
  }

  it('does not ask there whether the fields of the first may go', async () => {
    const { wrapper, save, refuse } = detail()
    await wrapper.get('.info__type').setValue('film')
    await wrapper.setProps({ item: OTHER })
    refuse(new ApiError('Changing the type loses edition', 409, { data: { fields: ['edition'] } }))
    await flushPromises()

    expect(wrapper.find('[role="alertdialog"]').exists()).toBe(false)
    expect(save).toHaveBeenCalledTimes(1)
    expect(toasts()).toEqual(['Not saved.'])
  })

  it('does not offer there what was typed into a field of the first', async () => {
    const { wrapper, save, refuse } = detail()
    await wrapper.get('.info__value').trigger('click')
    await wrapper.get('.info__input').setValue('Mine')
    await wrapper.get('.info__input').trigger('blur')
    await wrapper.setProps({ item: OTHER })
    refuse(new EditConflict({ ...BOOK, version: 5 }, { fields: { title: 'Mine' } }))
    await flushPromises()

    expect(wrapper.find('.conflict').exists()).toBe(false)
    expect(save).toHaveBeenCalledTimes(1)
    expect(save.mock.calls[0][1]).toEqual({ on: { library: 1, item: BOOK } })
    expect(toasts()).toEqual(['Not saved. Changed elsewhere while you were editing.'])
  })

  it('does not offer there the creators of the first', async () => {
    const { wrapper, save, refuse } = detail()
    const [last] = wrapper.findAll('dd.creator input')
    await last.setValue('Abelson')
    await last.trigger('blur')
    await wrapper.setProps({ item: OTHER })
    refuse(new EditConflict({ ...BOOK, version: 5 }, { creators: [] }))
    await flushPromises()

    expect(wrapper.find('.conflict').exists()).toBe(false)
    expect(save).toHaveBeenCalledTimes(1)
    expect(toasts()).toEqual(['Not saved. Changed elsewhere while you were editing.'])
  })
})
