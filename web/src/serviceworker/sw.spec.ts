import { describe, expect, it, vi } from 'vitest'

describe('the service worker', () => {
  it('asks past the browser’s HTTP cache for the page', async () => {
    /* The page names the current build. One the browser kept by guessing at
       its freshness would hold a deploy back, a security fix included. */
    const listeners = new Map<string, (event: unknown) => void>()
    vi.spyOn(self, 'addEventListener').mockImplementation((type: string, listener: unknown) => {
      listeners.set(type, listener as (event: unknown) => void)
    })
    vi.stubGlobal('__ALTERO_BUILD__', 'test')
    vi.stubGlobal('caches', {
      keys: async () => [],
      open: async () => ({ match: async () => undefined, put: async () => undefined }),
    })
    const fetched = vi.fn(async () => new Response('<!doctype html>', { headers: { 'content-type': 'text/html' } }))
    vi.stubGlobal('fetch', fetched)
    await import('./sw')

    let answered: Promise<Response> | undefined
    listeners.get('fetch')!({
      request: { url: `${self.location.origin}/app/library`, method: 'GET', mode: 'navigate' },
      respondWith: (response: Promise<Response>) => {
        answered = response
      },
    })
    await answered

    expect(fetched).toHaveBeenCalledWith(expect.anything(), { cache: 'no-cache' })
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })
})
