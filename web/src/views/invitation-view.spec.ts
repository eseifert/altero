import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { i18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'

import InvitationView from './InvitationView.vue'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

const INVITATION = {
  id: 1,
  libraryName: 'Engine',
  email: 'grace@example.org',
  role: 'member',
  status: 'pending',
  expires: '2026-12-31T00:00:00Z',
  invitedBy: 'Ada',
  hasAccount: true,
}

beforeEach(() => {
  setActivePinia(createPinia())
  i18n.global.locale.value = 'en-US'
  sessionStorage.clear()
  requestMock.mockReset()
  requestMock.mockResolvedValue(INVITATION)
})

async function open(target: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/invitations', name: 'invitation', component: InvitationView },
      { path: '/sign-in', name: 'sign-in', component: { template: '<div />' } },
      { path: '/register', name: 'register', component: { template: '<div />' } },
      { path: '/groups', name: 'groups', component: { template: '<div />' } },
    ],
  })
  await router.push(target)
  await router.isReady()
  const wrapper = mount(InvitationView, { global: { plugins: [i18n, router] } })
  await flushPromises()
  return { wrapper, router }
}

describe('an emailed invitation', () => {
  it('sends the token from the fragment in a body and clears the address', async () => {
    const { wrapper, router } = await open('/invitations#token=s3cret')

    expect(requestMock).toHaveBeenCalledWith('/web/invitations/token', {
      method: 'POST',
      body: { token: 's3cret' },
    })
    expect(router.currentRoute.value.fullPath).toBe('/invitations')
    /* Signing in comes back here without the token in any address. */
    expect(wrapper.find('a').attributes('href')).toBe('/sign-in?next=/invitations')
  })

  it('is answered after signing in, from the token this tab kept', async () => {
    await open('/invitations#token=s3cret')
    useAuthStore().user = { username: 'grace' } as never
    const { wrapper } = await open('/invitations')

    await wrapper.findAll('button').at(-1)!.trigger('click')
    await flushPromises()

    expect(requestMock).toHaveBeenCalledWith('/web/invitations/token/answer', {
      method: 'POST',
      body: { token: 's3cret', decision: 'accept' },
    })
    expect(sessionStorage.getItem('altero.invitation')).toBeNull()
  })
})
