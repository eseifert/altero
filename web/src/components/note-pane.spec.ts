import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { keepDraft, keptDraft } from '@/notes/drafts'
import { writeEdits } from '@/notes/unsaved'
import { useAuthStore } from '@/stores/auth'
import { EditConflict, type ItemEnvelope, type SaveItem } from '@/stores/library'
import { useToastStore } from '@/stores/toasts'

import NoteEditor from './NoteEditor.vue'
import NotePane from './NotePane.vue'

function note(html: string, version = 3): ItemEnvelope {
  return { key: 'NOTE2345', version, data: { itemType: 'note', note: html }, meta: {} }
}

function pane(item: ItemEnvelope, save: SaveItem) {
  return mount(NotePane, {
    props: { item, libraryId: 1, editable: true, save, imageUrl: (key: string) => `/file/${key}` },
    attachTo: document.body,
  })
}

type Wrapper = ReturnType<typeof pane>

/** What the reader typing would hand the pane. */
function typed(wrapper: Wrapper, html: string): void {
  wrapper.findComponent(NoteEditor).vm.$emit('change', html)
}

beforeEach(() => {
  sessionStorage.clear()
  setActivePinia(createPinia())
  vi.useFakeTimers()
})
afterEach(() => vi.useRealTimers())

describe('a note in the item pane', () => {
  it('saves a second after the last change, once', async () => {
    const save = vi.fn().mockResolvedValue(null)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>ab</p>')
    await vi.advanceTimersByTimeAsync(600)
    typed(wrapper, '<p>abc</p>')
    await vi.advanceTimersByTimeAsync(600)
    expect(save).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(400)
    expect(save).toHaveBeenCalledTimes(1)
    expect(save).toHaveBeenCalledWith({ note: '<p>abc</p>' }, expect.anything())
    await flushPromises()
    expect(wrapper.find('.note-pane__state').text()).toBe('Saved.')
  })

  it('saves what is waiting when it is closed', async () => {
    const save = vi.fn().mockResolvedValue(null)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>left</p>')
    wrapper.unmount()
    await flushPromises()
    expect(save).toHaveBeenCalledWith({ note: '<p>left</p>' }, expect.anything())
  })

  it('sends what was typed during a save after it, not alongside it', async () => {
    let finish: () => void = () => {}
    const save = vi.fn(() => new Promise<void>(resolve => (finish = resolve)))
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>one</p>')
    await vi.advanceTimersByTimeAsync(1000)
    typed(wrapper, '<p>two</p>')
    await vi.advanceTimersByTimeAsync(1000)
    expect(save).toHaveBeenCalledTimes(1)

    finish()
    await flushPromises()
    expect(save).toHaveBeenCalledTimes(2)
    expect(save).toHaveBeenLastCalledWith({ note: '<p>two</p>' }, expect.anything())
  })

  it('says a note was not saved, and saves it again when asked', async () => {
    const save = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(null)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>b</p>')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(wrapper.find('[role="alert"]').text()).toContain('Not saved.')

    await wrapper.find('.note-pane__retry').trigger('click')
    await flushPromises()
    expect(save).toHaveBeenLastCalledWith({ note: '<p>b</p>' }, expect.anything())
    expect(wrapper.find('.note-pane__state').text()).toBe('Saved.')
  })

  it('offers both versions by title when the note changed elsewhere, and keeps the one chosen', async () => {
    const fresh = note('<p>Theirs</p>', 4)
    const save = vi.fn().mockRejectedValueOnce(new EditConflict(fresh, { note: '<p>Mine</p>' })).mockResolvedValue(null)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>Mine</p>')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(wrapper.text()).toContain('Local version: Mine')
    expect(wrapper.text()).toContain('Remote version: Theirs')

    await wrapper.findAll('.conflict__choose')[0]!.trigger('click')
    await flushPromises()
    expect(save).toHaveBeenLastCalledWith({ note: '<p>Mine</p>' }, expect.anything())
    expect(wrapper.text()).not.toContain('Remote version')
  })

  it('takes the other version without writing anything', async () => {
    const fresh = note('<p>Theirs</p>', 4)
    const save = vi.fn().mockRejectedValueOnce(new EditConflict(fresh, { note: '<p>Mine</p>' }))
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>Mine</p>')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    await wrapper.setProps({ item: fresh })

    await wrapper.findAll('.conflict__choose')[1]!.trigger('click')
    await flushPromises()
    await vi.advanceTimersByTimeAsync(2000)
    expect(save).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.ProseMirror').text()).toBe('Theirs')
  })

  it('draws a note changed elsewhere again while nothing typed here is waiting', async () => {
    const wrapper = pane(note('<p>Before</p>'), vi.fn().mockResolvedValue(null))
    await flushPromises()
    await wrapper.setProps({ item: note('<p>After</p>', 4) })
    await flushPromises()
    expect(wrapper.find('.ProseMirror').text()).toBe('After')
  })

  it('leaves the text being typed alone when the note changes elsewhere', async () => {
    const wrapper = pane(note('<p>Before</p>'), vi.fn().mockResolvedValue(null))
    await flushPromises()
    typed(wrapper, '<p>Typing</p>')
    await wrapper.setProps({ item: note('<p>After</p>', 4) })
    await flushPromises()
    expect(wrapper.find('.ProseMirror').text()).toBe('Before')
  })

  it('writes over the version the draft began with, not one that came in since', async () => {
    const began = note('<p>Before</p>', 3)
    const save = vi.fn().mockResolvedValue(null)
    const wrapper = pane(began, save)
    typed(wrapper, '<p>Typing</p>')
    await wrapper.setProps({ item: note('<p>Theirs</p>', 4) })
    await vi.advanceTimersByTimeAsync(1000)
    expect(save).toHaveBeenCalledWith({ note: '<p>Typing</p>' }, { on: { library: 1, item: began } })
  })

  it('goes on from its own last save', async () => {
    const answer = note('<p>one</p>', 4)
    const save = vi.fn().mockResolvedValue(answer)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>one</p>')
    await vi.advanceTimersByTimeAsync(1000)
    typed(wrapper, '<p>two</p>')
    await vi.advanceTimersByTimeAsync(1000)
    expect(save).toHaveBeenLastCalledWith({ note: '<p>two</p>' }, { on: { library: 1, item: answer } })
  })

  it('says a note left behind was not saved, having no pane to say it in', async () => {
    const wrapper = pane(note('<p>a</p>'), vi.fn().mockRejectedValue(new Error('offline')))
    typed(wrapper, '<p>left</p>')
    wrapper.unmount()
    await flushPromises()
    expect(useToastStore().toasts.map((toast) => toast.message)).toEqual(['Not saved.'])
  })

  it('writes what is waiting when asked to, and not once it is gone', async () => {
    const save = vi.fn().mockResolvedValue(null)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>b</p>')
    await writeEdits()
    expect(save).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    await writeEdits()
    expect(save).toHaveBeenCalledTimes(1)
  })
})

describe('a note closed while it could not be saved', () => {
  async function leftUnsaved(): Promise<void> {
    useAuthStore().user = { id: 1, username: 'ada' } as never
    const wrapper = pane(note('<p>a</p>'), vi.fn().mockRejectedValue(new Error('Session over')))
    typed(wrapper, '<p>typed</p>')
    wrapper.unmount()
    await flushPromises()
  }

  it('comes back with the text when opened again, and saves it', async () => {
    await leftUnsaved()
    const save = vi.fn().mockResolvedValue(note('<p>typed</p>', 5))
    const wrapper = pane(note('<p>changed since</p>', 4), save)

    expect(wrapper.findComponent(NoteEditor).props('html')).toBe('<p>typed</p>')
    await flushPromises()
    // Replacing the version it began from, so a change since is a conflict.
    expect(save).toHaveBeenCalledWith(
      { note: '<p>typed</p>' },
      { on: { library: 1, item: expect.objectContaining({ version: 3 }) } },
    )
    wrapper.unmount()

    const again = pane(note('<p>typed</p>', 5), save)
    await flushPromises()
    expect(save).toHaveBeenCalledTimes(1)
    again.unmount()
  })

  it('is not shown to another account, nor kept past signing out', async () => {
    await leftUnsaved()
    const auth = useAuthStore()
    const save = vi.fn().mockResolvedValue(null)
    auth.user = { id: 2, username: 'grace' } as never
    const theirs = pane(note('<p>a</p>'), save)
    expect(theirs.findComponent(NoteEditor).props('html')).toBe('<p>a</p>')
    theirs.unmount()

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    await auth.logout()
    vi.unstubAllGlobals()
    auth.user = { id: 1, username: 'ada' } as never
    const mine = pane(note('<p>a</p>'), save)
    expect(mine.findComponent(NoteEditor).props('html')).toBe('<p>a</p>')
    mine.unmount()
    expect(save).not.toHaveBeenCalled()
  })
})

/* A reload ends the requests of the page, and nothing is told how they went. */
describe('a note being typed when the page goes', () => {
  beforeEach(() => {
    useAuthStore().user = { id: 1, username: 'ada' } as never
  })

  const unanswered: SaveItem = () => new Promise(() => {})

  it('is kept in the tab before its save is answered', async () => {
    const wrapper = pane(note('<p>a</p>'), unanswered)
    typed(wrapper, '<p>typed</p>')

    window.dispatchEvent(new Event('pagehide'))

    expect(keptDraft(1, 1, 'NOTE2345')?.html).toBe('<p>typed</p>')
  })

  it('is sent so that the request outlives the page', async () => {
    const save = vi.fn(unanswered)
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>typed</p>')

    window.dispatchEvent(new Event('pagehide'))
    await flushPromises()

    expect(save.mock.calls[0]).toEqual([{ note: '<p>typed</p>' }, expect.objectContaining({ keepalive: true })])
  })

  it('is kept where the save had already gone out', async () => {
    const wrapper = pane(note('<p>a</p>'), unanswered)
    typed(wrapper, '<p>typed</p>')
    await vi.advanceTimersByTimeAsync(1000)

    window.dispatchEvent(new Event('pagehide'))

    expect(keptDraft(1, 1, 'NOTE2345')?.html).toBe('<p>typed</p>')
  })

  it('is not kept once it is saved', async () => {
    const wrapper = pane(note('<p>a</p>'), vi.fn().mockResolvedValue(note('<p>typed</p>', 4)))
    typed(wrapper, '<p>typed</p>')

    window.dispatchEvent(new Event('pagehide'))
    await flushPromises()

    expect(keptDraft(1, 1, 'NOTE2345')).toBeNull()
  })

  it('is not saved again where the save got through after all', async () => {
    keepDraft(1, 1, { html: '<p>typed</p>', item: note('<p>a</p>') })
    const save = vi.fn()
    pane(note('<p>typed</p>', 4), save)
    await flushPromises()

    expect(save).not.toHaveBeenCalled()
    expect(keptDraft(1, 1, 'NOTE2345')).toBeNull()
  })

  it('is no conflict with itself where the list was read before the save got through', async () => {
    keepDraft(1, 1, { html: '<p>typed</p>', item: note('<p>a</p>') })
    const stored = note('<p>typed</p>', 4)
    const wrapper = pane(
      note('<p>a</p>'),
      vi.fn().mockRejectedValue(new EditConflict(stored, { note: '<p>typed</p>' })),
    )
    await flushPromises()

    expect(wrapper.find('.conflict').exists()).toBe(false)
    expect(wrapper.find('.note-pane__state').text()).toBe('Saved.')
    expect(keptDraft(1, 1, 'NOTE2345')).toBeNull()
  })
})

describe('a note left with its conflict unanswered', () => {
  const theirs = note('<p>theirs</p>', 9)

  async function disputed() {
    useAuthStore().user = { id: 1, username: 'ada' } as never
    const save = vi.fn().mockRejectedValue(new EditConflict(theirs, { note: '<p>mine</p>' }))
    const wrapper = pane(note('<p>a</p>'), save)
    typed(wrapper, '<p>mine</p>')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(wrapper.find('.conflict').exists()).toBe(true)
    typed(wrapper, '<p>mine, and more</p>')
    return { wrapper, save }
  }

  it.each([
    ['is closed', (wrapper: Wrapper) => wrapper.unmount()],
    ['is reloaded', () => window.dispatchEvent(new Event('pagehide'))],
  ])('keeps what was typed since when it %s, over the version it began with', async (_, leave) => {
    const { wrapper } = await disputed()

    leave(wrapper)

    // Not over theirs: opened again, it has to ask again.
    expect(keptDraft(1, 1, 'NOTE2345')).toMatchObject({ html: '<p>mine, and more</p>', item: { version: 3 } })
  })

  it('says so', async () => {
    const { wrapper } = await disputed()

    wrapper.unmount()

    expect(useToastStore().toasts.map((toast) => toast.message)).toEqual([
      'Not saved. Changed elsewhere while you were editing.',
    ])
  })

  it('writes over theirs once told to, with all that was typed', async () => {
    const { wrapper, save } = await disputed()
    save.mockResolvedValue(note('<p>mine, and more</p>', 10))

    await wrapper.findAll('.conflict__choose')[0].trigger('click')
    await flushPromises()

    expect(save).toHaveBeenLastCalledWith({ note: '<p>mine, and more</p>' }, { on: { library: 1, item: theirs } })
    expect(keptDraft(1, 1, 'NOTE2345')).toBeNull()
  })
})
