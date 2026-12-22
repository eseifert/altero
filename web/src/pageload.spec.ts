import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { useToastStore } from '@/stores/toasts'

import { reportUnloadedPages } from './pageload'

beforeEach(() => setActivePinia(createPinia()))

it('offers to load a page whose code could not be fetched', async () => {
  const router = createRouter({
    history: createMemoryHistory('/app/'),
    routes: [
      { path: '/sign-in', component: { template: '<div />' } },
      {
        path: '/library',
        component: () => Promise.reject(new TypeError('Failed to fetch dynamically imported module')),
      },
    ],
  })
  const open = vi.fn()
  reportUnloadedPages(router, open)
  await router.push('/sign-in')

  await router.push('/library?item=AAAA2345').catch(() => undefined)

  expect(router.currentRoute.value.path).toBe('/sign-in')
  const [toast] = useToastStore().toasts
  expect(toast?.action).toBeDefined()
  toast!.action!.run()
  expect(open).toHaveBeenCalledWith('/app/library?item=AAAA2345')
})
