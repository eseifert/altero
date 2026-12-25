import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useSharedStore } from './shared'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

function item(title: string) {
  return { key: title, version: 1, data: { itemType: 'book', title }, meta: {} }
}

/** Lists that answer when the test says so, by the collection they are of. */
const answers = new Map<string, (payload: unknown) => void>()

beforeEach(async () => {
  setActivePinia(createPinia())
  answers.clear()
  requestMock.mockReset()
  requestMock.mockImplementation((path: string) => {
    if (path.endsWith('/collections')) return Promise.resolve({ collections: [] })
    if (!path.includes('/items?')) return Promise.resolve({ collection: 'Whales', numItems: 60 })
    const params = new URL(path, 'http://x').searchParams
    if (!params.has('collection')) return Promise.resolve({ total: 60, items: [item('Of all')] })
    return new Promise((resolve) =>
      answers.set(`${params.get('collection')} from ${params.get('start')}`, resolve),
    )
  })
})

describe('a shared collection', () => {
  it('lists the collection picked last, whichever answers first', async () => {
    const store = useSharedStore()
    await store.load('token')

    store.inside = 'AAAA2345'
    const first = store.refresh('token')
    store.inside = 'BBBB2345'
    const second = store.refresh('token')
    answers.get('BBBB2345 from 0')!({ total: 1, items: [item('In B')] })
    await second
    answers.get('AAAA2345 from 0')!({ total: 1, items: [item('In A')] })
    await first

    expect(store.items.map((entry) => entry.data.title)).toEqual(['In B'])
  })

  it('adds no more rows to a list that is being replaced', async () => {
    const store = useSharedStore()
    await store.load('token')

    store.inside = 'AAAA2345'
    const narrowing = store.refresh('token')
    void store.more('token')
    expect([...answers.keys()]).toEqual(['AAAA2345 from 0'])
    answers.get('AAAA2345 from 0')!({ total: 60, items: [item('In A')] })
    await narrowing

    const more = store.more('token')
    answers.get('AAAA2345 from 1')!({ total: 60, items: [item('Also in A')] })
    await more

    expect(store.items.map((entry) => entry.data.title)).toEqual(['In A', 'Also in A'])
  })
})
