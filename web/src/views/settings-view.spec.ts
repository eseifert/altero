import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { i18n, loadLocale, setLocale } from '@/i18n'
import { useLocaleStore } from '@/stores/locale'

import SettingsView from './SettingsView.vue'

const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  request: requestMock,
}))

const ACCOUNT = {
  user: {
    id: 1,
    username: 'ada',
    displayName: 'Ada',
    email: 'ada@example.org',
    emailVerified: true,
    language: null,
    timeZone: null,
    profileVisibility: 'public',
  },
  totpEnabled: false,
  sessions: [
    { id: 1, userAgent: 'Firefox', created: '2026-01-01T00:00:00Z', lastSeen: '2026-01-02T00:00:00Z', current: true },
  ],
}

const MINE = { id: 1, type: 'user', ownerId: 1, name: 'Ada', version: 4, prefix: '/users/1' }
/** A group this account is in. What it may do there is set per test. */
const GROUP = { id: 2, type: 'group', ownerId: 7, name: 'Engine', version: 9, prefix: '/groups/7' }

let groups: { id: number; role: string; owner: boolean }[] = []
let libraries: unknown[] = [MINE]

beforeEach(() => {
  setActivePinia(createPinia())
  i18n.global.locale.value = 'en-US'
  groups = []
  libraries = [MINE]
  requestMock.mockReset()
  requestMock.mockImplementation((path: string) => {
    if (path === '/web/account') return Promise.resolve(ACCOUNT)
    if (path === '/web/account/keys') return Promise.resolve({ keys: [] })
    if (path === '/web/account/locales') return Promise.resolve({ languages: [], timeZones: [] })
    if (path === '/web/libraries') return Promise.resolve(libraries)
    if (path === '/web/groups') return Promise.resolve({ groups })
    return Promise.resolve({})
  })
})

/** Mount the screen at one section, through a router as the app has one. */
async function open(section = '') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/settings/:section?', name: 'settings', component: SettingsView },
      // The profile section links to the account's own public page, so the
      // route has to exist for the link to resolve.
      { path: '/u/:username', name: 'profile', component: { template: '<div />' } },
    ],
  })
  await router.push(section ? `/settings/${section}` : '/settings')
  await router.isReady()

  const wrapper = mount(SettingsView, { global: { plugins: [router] } })
  await settle(wrapper)
  return { wrapper, router }
}

/** Let the requests in flight answer, and the answers reach the screen. */
async function settle(wrapper: ReturnType<typeof mount>) {
  for (let round = 0; round < 4; round += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0))
    await wrapper.vm.$nextTick()
  }
}

describe('the settings panel', () => {
  it('lists every section', async () => {
    const { wrapper } = await open()

    expect(wrapper.findAll('.section-panel__section')).toHaveLength(7)
    expect(wrapper.text()).toContain('Connected applications')
    expect(wrapper.text()).toContain('Import and export')
    expect(wrapper.text()).toContain('Move from zotero.org')
  })

  it('shows one section at a time, not the whole of settings', async () => {
    /* The point of the split: settings was one page long enough to scroll
       past the authenticator to reach the time zone. */
    const { wrapper } = await open()

    expect(wrapper.text()).toContain('Display name')
    expect(wrapper.text()).not.toContain('Authenticator app')
    expect(wrapper.text()).not.toContain('Time zone')
  })

  it('opens the section the URL names', async () => {
    const { wrapper } = await open('security')

    expect(wrapper.text()).toContain('Authenticator app')
    expect(wrapper.text()).not.toContain('Display name')
  })

  it('falls back to the first section when the URL names one that is gone', async () => {
    /* Settings is reached from a header icon; landing on an empty page there
       leaves no way to tell a stale link from a broken build. */
    const { wrapper } = await open('telepathy')

    expect(wrapper.text()).toContain('Display name')
    expect(wrapper.get('.section-panel__section--current').text()).toBe('Profile')
  })

  it('moves to another section when its row is clicked', async () => {
    const { wrapper, router } = await open()

    await wrapper.findAll('.section-panel__section')[3].trigger('click')
    await settle(wrapper)

    expect(router.currentRoute.value.params.section).toBe('keys')
    expect(wrapper.text()).toContain('What the Zotero app and any scripts use to sync')
  })

  it('does not ask the server for keys until the keys section is open', async () => {
    const { wrapper } = await open()

    expect(requestMock).not.toHaveBeenCalledWith('/web/account/keys')

    await wrapper.findAll('.section-panel__section')[3].trigger('click')
    await settle(wrapper)

    expect(requestMock).toHaveBeenCalledWith('/web/account/keys')
  })

  it('leaves the last section’s message behind when another is chosen', async () => {
    /* "Saved." belongs to the thing that was saved. Carried to the next
       section it reads as an account of what happened there. */
    const { wrapper } = await open('profile')

    await wrapper.findAll('.audience input[type="radio"]')[2].trigger('change')
    await settle(wrapper)
    expect(wrapper.get('.message').text()).toBe('Saved.')

    await wrapper.findAll('.section-panel__section')[3].trigger('click')
    await settle(wrapper)

    expect(wrapper.find('.message').exists()).toBe(false)
  })
})

describe('import and export', () => {
  it('offers the personal library for export', async () => {
    const { wrapper } = await open('import-export')

    const download = wrapper.get('.settings__download')
    expect(download.attributes('href')).toBe('/web/libraries/1/archive')
    expect(download.attributes('download')).toBeDefined()
  })

  it('offers a group to an administrator', async () => {
    libraries = [MINE, GROUP]
    groups = [{ id: 2, role: 'admin', owner: false }]

    const { wrapper } = await open('import-export')

    const links = wrapper.findAll('.settings__download').map((a) => a.attributes('href'))
    expect(links).toEqual(['/web/libraries/1/archive', '/web/libraries/2/archive'])
  })

  it('offers a group to a plain member for neither', async () => {
    /* The server refuses either way, and a control that will be refused is a
       promise the screen cannot keep. */
    libraries = [MINE, GROUP]
    groups = [{ id: 2, role: 'member', owner: false }]

    const { wrapper } = await open('import-export')

    const links = wrapper.findAll('.settings__download').map((a) => a.attributes('href'))
    expect(links).toEqual(['/web/libraries/1/archive'])
    const targets = wrapper.get('select').findAll('option').map((option) => option.text())
    expect(targets).toEqual(['My Library'])
  })

  it('lets only the owner of a group restore over it', async () => {
    libraries = [MINE, GROUP]
    groups = [{ id: 2, role: 'admin', owner: true }]

    const { wrapper } = await open('import-export')

    const targets = wrapper.get('select').findAll('option').map((option) => option.text())
    expect(targets).toEqual(['My Library', 'Engine'])
  })

  it('calls the personal library what the library page calls it', async () => {
    /* It used to print the account holder's name here while the sidebar said
       "My Library", which is one library under two names on two screens of one
       application. */
    libraries = [MINE, GROUP]
    groups = [{ id: 2, role: 'admin', owner: true }]

    const { wrapper } = await open('import-export')

    expect(wrapper.text()).toContain('My Library')
    expect(wrapper.get('.settings__entry').text()).not.toBe('Ada')
  })

  it('will not restore until an archive has been chosen', async () => {
    const { wrapper } = await open('import-export')

    const restore = wrapper.findAll('button').find((button) => button.text() === 'Restore')
    expect(restore?.attributes('disabled')).toBeDefined()
  })

  it('sends the archive, the password and the replace flag together', async () => {
    const { wrapper } = await open('import-export')
    const file = new File(['PK'], 'library.zip', { type: 'application/zip' })
    // jsdom will not let a file input be filled from script, so the handler is
    // driven the way the browser drives it.
    wrapper.get('input[type="file"]').element.dispatchEvent(new Event('change'))
    const section = wrapper.getComponent({ name: 'TransferSection' })
    ;(section.vm as unknown as { file: File | null }).file = file
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('input[type="password"]').setValue('correct horse')
    await settle(wrapper)

    const restore = wrapper.findAll('button').find((button) => button.text() === 'Restore')
    await restore?.trigger('click')
    await settle(wrapper)

    const [path, options] = requestMock.mock.calls.find(
      ([, options]) => options?.method === 'POST',
    ) as [string, { body: FormData }]
    expect(path).toBe('/web/libraries/1/archive')
    expect(options.body.get('archive')).toBe(file)
    expect(options.body.get('currentPassword')).toBe('correct horse')
    expect(options.body.get('replace')).toBe('true')
  })

  it('says what replacing costs, before it is done rather than after', async () => {
    const { wrapper } = await open('import-export')

    expect(wrapper.find('.card__warning').exists()).toBe(false)

    await wrapper.get('input[type="checkbox"]').setValue(true)

    expect(wrapper.get('.card__warning').text()).toContain('Everything in My Library is deleted first')
  })
})

describe('moving a library in from zotero.org', () => {
  /** Answer the status endpoint with `states`, one per poll. */
  function polling(states: unknown[], onStart?: (body: unknown) => unknown) {
    const remaining = [...states]
    requestMock.mockImplementation((path: string, options?: { method?: string; body?: unknown }) => {
      if (path === '/web/migrate/zotero' && options?.method === 'POST') {
        return Promise.resolve(onStart ? onStart(options.body) : remaining[0])
      }
      if (path === '/web/migrate/zotero') {
        return Promise.resolve(remaining.length > 1 ? remaining.shift() : remaining[0])
      }
      if (path === '/web/account') return Promise.resolve(ACCOUNT)
      if (path === '/web/libraries') return Promise.resolve(libraries)
      if (path === '/web/groups') return Promise.resolve({ groups })
      return Promise.resolve({})
    })
  }

  const IDLE = null
  const FINISHED = {
    running: false,
    stage: 'done',
    done: 3,
    total: 3,
    detail: '',
    error: null,
    summary: {
      userID: 4711,
      username: 'ada',
      libraryVersion: 12,
      items: 3,
      collections: 1,
      searches: 0,
      tags: 2,
      files: 1,
      filesMissing: [],
      skipped: [],
      rewritten: 0,
      complete: true,
    },
  }

  it('says a key is needed rather than a zotero.org password', async () => {
    polling([IDLE])
    const { wrapper } = await open('migrate')

    expect(wrapper.text()).toContain('no password sign-in for other programs')
    expect(wrapper.text()).toContain('create a new private key')
  })

  it('will not start without a key', async () => {
    polling([IDLE])
    const { wrapper } = await open('migrate')

    const button = wrapper.findAll('button').find((entry) => entry.text().includes('Copy my library'))
    expect(button?.attributes('disabled')).toBeDefined()
  })

  it('sends the key, the password and the choice to replace', async () => {
    let sent: unknown = null
    polling([FINISHED], (body) => {
      sent = body
      return FINISHED
    })
    const { wrapper } = await open('migrate')

    const fields = wrapper.findAll('input')
    await fields[0].setValue('KEYFROMZOTERO')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('input[type="password"]').setValue('correct horse')
    await wrapper
      .findAll('button')
      .find((entry) => entry.text().includes('Copy my library'))!
      .trigger('click')
    await settle(wrapper)

    expect(sent).toEqual({
      apiKey: 'KEYFROMZOTERO',
      currentPassword: 'correct horse',
      replace: true,
    })
  })

  it('says what replacing costs, before it is done rather than after', async () => {
    polling([IDLE])
    const { wrapper } = await open('migrate')

    expect(wrapper.find('.card__warning').exists()).toBe(false)

    await wrapper.get('input[type="checkbox"]').setValue(true)

    expect(wrapper.get('.card__warning').text()).toContain('deleted first')
  })

  it('shows what a finished migration brought across', async () => {
    polling([FINISHED])
    const { wrapper } = await open('migrate')

    expect(wrapper.text()).toContain('Finished.')
    expect(wrapper.text()).toContain('3 items, 1 collections, 2 tags and 1 files')
    expect(wrapper.text()).toContain('ada')
  })

  it('reports one that stopped, rather than looking finished', async () => {
    polling([
      {
        running: false,
        stage: 'failed',
        done: 0,
        total: null,
        detail: '',
        error: 'zotero.org refused that key.',
      },
    ])
    const { wrapper } = await open('migrate')

    expect(wrapper.get('.card__warning[role="alert"]').text()).toContain('refused that key')
  })

  it('names what did not come across, rather than reporting a clean run', async () => {
    polling([
      {
        ...FINISHED,
        summary: {
          ...FINISHED.summary,
          filesMissing: ['AAAA2345', 'BBBB2345'],
          skipped: [{ key: 'CCCC2345', reason: 'Invalid field' }],
          complete: false,
        },
      },
    ])
    const { wrapper } = await open('migrate')

    expect(wrapper.text()).toContain('2 attachments had no file stored at zotero.org')
    expect(wrapper.text()).toContain('CCCC2345')
    /* The reason a whole library can arrive without a single file, said where
       somebody is looking for it. */
    expect(wrapper.text()).toContain('Files kept on a WebDAV server')
  })

  it('says nothing about WebDAV when every file came across', async () => {
    polling([FINISHED])
    const { wrapper } = await open('migrate')

    expect(wrapper.text()).not.toContain('WebDAV')
  })

  it('hides the form while one is running, so a second cannot be started', async () => {
    polling([{ running: true, stage: 'items', done: 120, total: null, detail: '', error: null }])
    const { wrapper } = await open('migrate')

    expect(wrapper.text()).toContain('Reading items…')
    expect(wrapper.text()).toContain('120')
    expect(wrapper.findAll('button').some((entry) => entry.text().includes('Copy my library'))).toBe(
      false,
    )
  })
})

describe('who can see the profile page', () => {
  it("offers the three audiences, with the account's own chosen", async () => {
    const { wrapper } = await open('profile')

    const radios = wrapper.findAll('.audience input[type="radio"]')
    expect(radios).toHaveLength(3)
    expect((radios[0].element as HTMLInputElement).checked).toBe(true)
  })

  it('saves the choice as soon as it is made', async () => {
    /* One control: a Save beside it would read as unsaved until pressed. */
    const { wrapper } = await open('profile')

    await wrapper.findAll('.audience input[type="radio"]')[2].trigger('change')

    expect(requestMock).toHaveBeenCalledWith('/web/account', {
      method: 'PATCH',
      body: { profileVisibility: 'private' },
    })
  })

  it('puts the choice back when the server refuses it', async () => {
    /* A radio resting where the server did not agree says the page is hidden
       when it is not. */
    const { wrapper } = await open('profile')
    requestMock.mockRejectedValueOnce(new Error('Nope'))

    await wrapper.findAll('.audience input[type="radio"]')[2].trigger('change')
    await settle(wrapper)

    const radios = wrapper.findAll('.audience input[type="radio"]')
    expect((radios[0].element as HTMLInputElement).checked).toBe(true)
    expect((radios[2].element as HTMLInputElement).checked).toBe(false)
  })
})

describe('confirmation after changing language', () => {
  const savedMessages: Record<string, Record<string, string>> = {}
  beforeEach(async () => {
    for (const tag of ['en-US', 'ar']) {
      await loadLocale(tag as 'en-US' | 'ar')
      savedMessages[tag] = { ...i18n.global.getLocaleMessage(tag) as Record<string, string> }
    }
  })
  afterEach(async () => {
    vi.restoreAllMocks()
    await setLocale('en-US')
    for (const [tag, messages] of Object.entries(savedMessages)) i18n.global.setLocaleMessage(tag, messages)
  })

  function server(initial: string) {
    let language: string | null = initial
    requestMock.mockImplementation((path: string, options?: { body?: { language?: string | null } }) => {
      if (path === '/web/account/locale') {
        language = options?.body?.language ?? null
        return Promise.resolve({})
      }
      if (path === '/web/account') return Promise.resolve({ ...ACCOUNT, user: { ...ACCOUNT.user, language } })
      if (path === '/web/account/locales') return Promise.resolve({
        languages: ['en-US', 'ar', 'fa', 'he-IL'].map((tag) => ({ tag, name: tag })), timeZones: [],
      })
      return Promise.resolve({})
    })
  }

  it('waits for account preferences before accepting a language choice', async () => {
    let loaded!: (value: unknown) => void
    const account = new Promise((resolve) => { loaded = resolve })
    requestMock.mockImplementation((path: string) => {
      if (path === '/web/account') return account
      if (path === '/web/account/locales') return Promise.resolve({
        languages: [{ tag: 'ar', name: 'Arabic' }], timeZones: ['UTC'],
      })
      return Promise.resolve({})
    })
    const { wrapper } = await open('language')
    expect(wrapper.findAll('select').map((field) => field.attributes('disabled'))).toEqual(['', ''])
    expect(wrapper.get('.card button').attributes('disabled')).toBeDefined()
    loaded(ACCOUNT)
    await settle(wrapper)
    expect(wrapper.findAll('select').every((field) => field.attributes('disabled') === undefined)).toBe(true)
    await wrapper.get('select').setValue('ar')
    await wrapper.get('.card button').trigger('click')
    await settle(wrapper)
    expect(requestMock).toHaveBeenCalledWith('/web/account/locale', {
      method: 'PUT', body: { language: 'ar', timeZone: null },
    })
  })

  it.each([
    ['en-US', 'ar', 'rtl'],
    ['ar', '', 'ltr'],
  ] as const)('confirms %s → %s in the new language', async (initial, chosen, direction) => {
    const target = chosen || 'en-US'
    await loadLocale(target)
    i18n.global.mergeLocaleMessage(target, { 'Language and time zone saved.': `fixture ${target}` })
    await setLocale(initial)
    useLocaleStore().language = initial
    server(initial)
    const { wrapper } = await open('language')

    await wrapper.get('select').setValue(chosen)
    await wrapper.get('.card button').trigger('click')
    await vi.waitFor(() => expect(wrapper.get('.message').text()).toBe(`fixture ${target}`))
    expect(document.documentElement.dir).toBe(direction)
  })

  it('waits for the new catalogue before confirming success', async () => {
    await loadLocale('ar')
    i18n.global.mergeLocaleMessage('ar', { 'Language and time zone saved.': 'fixture ar' })
    await setLocale('en-US')
    server('en-US')
    const store = useLocaleStore()
    const adopt = store.adopt.bind(store)
    let release!: () => void
    const ready = new Promise<void>((resolve) => { release = resolve })
    vi.spyOn(store, 'adopt').mockImplementation(async (preferences) => {
      await ready
      return adopt(preferences)
    })
    const { wrapper } = await open('language')
    await wrapper.get('select').setValue('ar')
    try {
      await wrapper.get('.card button').trigger('click')
      await settle(wrapper)
      expect(wrapper.find('.message').exists()).toBe(false)
      expect(wrapper.get('.card button').attributes('disabled')).toBeDefined()
      expect(document.documentElement.lang).toBe('en-US')
    } finally {
      release()
      await settle(wrapper)
    }
    await vi.waitFor(() => expect(wrapper.get('.message').text()).toBe('fixture ar'))
  })
})

describe('changing the password', () => {
  it('keeps every other way in unless asked to remove them', async () => {
    const { wrapper } = await open('security')
    const fields = wrapper.findAll('.card')[0].findAll('input[type="password"]')
    await fields[0].setValue('correct horse')
    await fields[1].setValue('another long passphrase')
    const change = () => wrapper.findAll('button').find((entry) => entry.text() === 'Change password')!

    await change().trigger('click')
    await settle(wrapper)
    expect(requestMock).toHaveBeenCalledWith('/web/account/password', {
      method: 'POST',
      body: { currentPassword: 'correct horse', newPassword: 'another long passphrase', revokeCredentials: false },
    })

    await fields[0].setValue('another long passphrase')
    await fields[1].setValue('a third long passphrase')
    await wrapper.findAll('.card')[0].get('input[type="checkbox"]').setValue(true)
    expect(wrapper.text()).toContain('Linked Zotero clients and applications have to be connected again.')
    await change().trigger('click')
    await settle(wrapper)
    expect(requestMock).toHaveBeenCalledWith('/web/account/password', {
      method: 'POST',
      body: { currentPassword: 'another long passphrase', newPassword: 'a third long passphrase', revokeCredentials: true },
    })
  })
})

describe('Connecting an account at a directory', () => {
  async function security(fresh: boolean) {
    const answer = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string, options: unknown) => {
      if (path === '/web/config') return Promise.resolve({ ssoOnly: false, providers: [{ slug: 'campus', displayName: 'Campus' }] })
      if (path === '/web/account/proof' && !options) return Promise.resolve({ password: true, fresh, providers: [] })
      if (path === '/web/account/identities') return Promise.resolve({ identities: [] })
      if (path === '/web/auth/sso/campus/start') return Promise.resolve({ redirect: 'https://sso.example.org/authorize?state=s' })
      return answer(path, options)
    })
    return open('security')
  }

  it('asks for the password before it offers a connection', async () => {
    const { wrapper } = await security(false)
    expect(wrapper.find('.settings__connect').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
  })

  it('proves the browser with the typed password before going to the directory', async () => {
    const original = window.location
    const assign = vi.fn()
    Object.defineProperty(window, 'location', { value: { assign }, writable: true })
    try {
      const { wrapper } = await security(false)
      const password = wrapper.findAll('input[type="password"]').at(-1)!
      await password.setValue('correct horse')
      await settle(wrapper)

      await wrapper.get('button.settings__connect').trigger('click')
      await settle(wrapper)

      expect(requestMock).toHaveBeenCalledWith('/web/account/proof', {
        method: 'POST', body: { currentPassword: 'correct horse' },
      })
      // Started with the CSRF token rather than by a link any site could send.
      expect(requestMock).toHaveBeenCalledWith('/web/auth/sso/campus/start', {
        method: 'POST', body: { purpose: 'link', next: '/settings/security' },
      })
      expect(assign).toHaveBeenCalledWith('https://sso.example.org/authorize?state=s')
    } finally {
      Object.defineProperty(window, 'location', { value: original, writable: true })
    }
  })

  it('goes straight to the directory after a fresh proof', async () => {
    const original = window.location
    const assign = vi.fn()
    Object.defineProperty(window, 'location', { value: { assign }, writable: true })
    try {
      const { wrapper } = await security(true)

      await wrapper.get('button.settings__connect').trigger('click')
      await settle(wrapper)

      expect(requestMock).not.toHaveBeenCalledWith('/web/account/proof', expect.objectContaining({ method: 'POST' }))
      // Started with the CSRF token rather than by a link any site could send.
      expect(requestMock).toHaveBeenCalledWith('/web/auth/sso/campus/start', {
        method: 'POST', body: { purpose: 'link', next: '/settings/security' },
      })
      expect(assign).toHaveBeenCalledWith('https://sso.example.org/authorize?state=s')
    } finally {
      Object.defineProperty(window, 'location', { value: original, writable: true })
    }
  })
})

describe('SSO-only settings', () => {
  async function sso(section: string, fresh = false) {
    const { useAuthStore } = await import('@/stores/auth')
    const auth = useAuthStore()
    auth.ssoOnly = true
    const answer = requestMock.getMockImplementation()!
    requestMock.mockImplementation((path: string, options: unknown) => {
      if (path === '/web/config') return Promise.resolve({ ssoOnly: true, providers: [{ slug: 'campus', displayName: 'Campus' }] })
      if (path === '/web/account/proof') return Promise.resolve({ password: false, fresh, providers: [{ slug: 'campus', displayName: 'Campus' }] })
      if (path === '/web/auth/sso/campus/start') return Promise.resolve({ redirect: 'https://sso.example.org/authorize?state=s' })
      return answer(path, options)
    })
    return open(section)
  }

  it('hides local password, authenticator, email-code and passkey controls', async () => {
    const { wrapper } = await sso('security')
    expect(wrapper.text()).not.toContain('Change password')
    expect(wrapper.text()).not.toContain('Authenticator app')
    expect(wrapper.text()).not.toContain('Codes by email')
    expect(wrapper.text()).not.toContain('Passkeys')
    expect(wrapper.text()).toContain('Connected accounts')
    expect(wrapper.text()).toContain('Signed-in browsers')
  })

  it.each(['keys', 'import-export', 'migrate'])('offers provider proof for %s without a local password', async (section) => {
    const { wrapper } = await sso(section)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    const original = window.location
    const assign = vi.fn()
    Object.defineProperty(window, 'location', { value: { assign }, writable: true })
    try {
      await wrapper.get('button.auth-form__provider').trigger('click')
      await settle(wrapper)

      expect(requestMock).toHaveBeenCalledWith('/web/auth/sso/campus/start', {
        method: 'POST', body: { purpose: 'reauth', next: `/settings/${section}` },
      })
      expect(assign).toHaveBeenCalledWith('https://sso.example.org/authorize?state=s')
    } finally {
      Object.defineProperty(window, 'location', { value: original, writable: true })
    }
  })

  it('creates a key after fresh provider proof without sending a local password', async () => {
    const { wrapper } = await sso('keys', true)
    await wrapper.get('.settings__new-key input').setValue('Zotero')
    const button = wrapper.findAll('button').find((entry) => entry.text() === 'Create')!
    expect(button.attributes('disabled')).toBeUndefined()
    // The trip to the provider was for this form, so it is open on the way back.
    expect(wrapper.get('.settings__new-key').attributes('style') ?? '').not.toContain('none')
    await wrapper.get('.settings__new-key').trigger('submit')
    await settle(wrapper)
    expect(requestMock).toHaveBeenCalledWith('/web/account/keys', expect.objectContaining({
      method: 'POST', body: expect.objectContaining({ name: 'Zotero', currentPassword: '' }),
    }))
  })
})
