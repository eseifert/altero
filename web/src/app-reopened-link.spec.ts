import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'

import { i18n } from '@/i18n'
import { router } from '@/router'
import { useAuthStore } from '@/stores/auth'

import App from './App.vue'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

beforeEach(() => {
  setActivePinia(createPinia())
  sessionStorage.clear()
  requestMock.mockReset().mockResolvedValue({ notifications: [], unread: 0 })
})

it.each([
  ['/reset', '/web/auth/reset/lookup'],
  ['/verify', '/web/auth/verify'],
  ['/invitations', '/web/invitations/token'],
  ['/link', '/web/link/lookup'],
])('reads a second link opened on %s, once', async (path, endpoint) => {
  const auth = useAuthStore()
  auth.ready = true
  auth.user = { id: 1, username: 'ada' } as never
  await router.push(`${path}#token=first`)
  const page = mount(App, { global: { plugins: [i18n, router] } })
  const read = () =>
    requestMock.mock.calls
      .filter(([url]) => String(url).startsWith(endpoint))
      .map(([, options]) => options?.body?.token)
  await vi.waitFor(() => expect(read()).toEqual(['first']))

  await router.push(`${path}#token=second`)
  await vi.waitFor(() => expect(read()).toEqual(['first', 'second']))
  await flushPromises()

  expect(read()).toEqual(['first', 'second'])
  expect(router.currentRoute.value.hash).toBe('')
  page.unmount()
})
