import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { i18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { useLibraryStore } from '@/stores/library'
import { useUploadStore } from '@/stores/uploads'

import App from './App.vue'

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: vi.fn(async () => ({ notifications: [], unread: 0 })),
}))

beforeEach(() => {
  setActivePinia(createPinia())
})

it("forgets the open library once nobody is signed in, so the next account never sees it", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    // Every route the shell links to, each an empty page.
    routes: ['library', 'admin', 'groups', 'notifications', 'settings', 'sign-in'].map(
      (name) => ({
        path: name === 'library' ? '/' : `/${name}`,
        name,
        component: { template: '<div />' },
      }),
    ),
  })
  await router.push('/')
  const auth = useAuthStore()
  auth.user = { id: 1, username: 'ada' } as never
  mount(App, { global: { plugins: [i18n, router], stubs: { RouterView: true } } })
  const library = useLibraryStore()
  library.libraryId = 7
  library.items = [{ key: 'SECRET12' }] as never
  const uploads = useUploadStore()
  uploads.refuse('secret-report.pdf', 'Too large')
  let stopped = false
  void uploads.track('other.pdf', 1, (_progress, signal) => {
    signal.addEventListener('abort', () => (stopped = true))
    return new Promise(() => undefined)
  })

  auth.user = null
  await flushPromises()

  expect(library.libraryId).toBeNull()
  expect(library.items).toEqual([])
  expect(uploads.uploads).toEqual([])
  expect(stopped).toBe(true)
})
