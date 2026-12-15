<script setup lang="ts">
/**
 * Everything that decides who gets in: the password, the authenticator, and
 * the browsers currently holding a session.
 *
 * They are one section because they are one question — who can sign in as me,
 * and what do I do about it — and because the answer to "sign out everywhere"
 * is usually followed by "change the password".
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { request } from '@/api/client'
import { goToDirectory } from '@/api/directory'
import AppButton from '@/components/AppButton.vue'
import AppTextField from '@/components/AppTextField.vue'
import ConfirmIdentity from '@/components/ConfirmIdentity.vue'
import { formatDate } from '@/formats'
import * as passkeys from '@/passkeys'
import { useAuthStore } from '@/stores/auth'
import { usePanel } from './panel'

const { t } = useI18n()

const { account, busy, attempt } = usePanel()
const auth = useAuthStore()
const identityPassword = ref('')
const confirmed = ref(false)

interface Connection {
  id: number
  provider: string
  displayName: string
  assertedName: string
  linked: string
  lastSeen: string | null
}

const connections = ref<Connection[]>([])

interface Passkey {
  id: number
  name: string
  created: string
  lastUsed: string | null
  backedUp: boolean
}

const keys = ref<Passkey[]>([])
const newPasskeyName = ref('')
const canUsePasskeys = computed(() => auth.passkeysAvailable && passkeys.available())

async function loadPasskeys(): Promise<void> {
  const body = await request<{ passkeys?: Passkey[] }>('/web/account/passkeys')
  keys.value = body.passkeys ?? []
}

const addPasskey = () =>
  attempt(async () => {
    await passkeys.enrol(newPasskeyName.value, passkeyPassword.value)
    newPasskeyName.value = ''
    passkeyPassword.value = ''
    await loadPasskeys()
  }, t('Passkey added.'))

const removePasskey = (id: number) =>
  attempt(async () => {
    await request(`/web/account/passkeys/${id}`, {
      method: 'DELETE',
      body: { currentPassword: passkeyPassword.value },
    })
    passkeyPassword.value = ''
    await loadPasskeys()
  }, t('That passkey was removed.'))

const passkeyPassword = ref('')

async function loadConnections(): Promise<void> {
  const body = await request<{ identities?: Connection[] }>('/web/account/identities')
  // Defaulted rather than assigned straight through: an answer without the
  // key would otherwise leave the whole settings page unable to render.
  connections.value = body.identities ?? []
}

onMounted(async () => {
  await auth.loadConfig()
  await loadConnections().catch(() => undefined)
  await loadPasskeys().catch(() => undefined)
})

/* Only the ones not already connected: a second link to the same directory
   would be refused, and offering it invites the refusal. */
const connectable = computed(() =>
  auth.providers.filter((candidate) => !connections.value.some((entry) => entry.provider === candidate.slug)),
)

/* A connected account is a new way in, so the server asks for a fresh proof
   before it sends the browser on. The navigation cannot carry a password, so
   one typed here is given first. */
const connect = (slug: string) =>
  attempt(async () => {
    if (identityPassword.value) {
      await request('/web/account/proof', {
        method: 'POST',
        body: { currentPassword: identityPassword.value },
      })
      identityPassword.value = ''
    }
    // The server sends the browser on to the directory, which brings it back.
    await goToDirectory(slug, 'link', '/settings/security')
  }, '')

const disconnect = (id: number) =>
  attempt(async () => {
    await request(`/web/account/identities/${id}`, { method: 'DELETE' })
    await loadConnections()
  }, t('That connection was removed.'))

const currentPassword = ref('')
const newPassword = ref('')
/* Off by default. A routine change should not stop every synced Zotero
   client; somebody who suspects the account was taken over ticks it. */
const revokeCredentials = ref(false)
const disablePassword = ref('')
const enrolPassword = ref('')
const emailCodePassword = ref('')

/** Set while enrolling, cleared once the code is confirmed. */
const enrolment = ref<{ secret: string; uri: string } | null>(null)
const enrolmentCode = ref('')

const savePassword = () =>
  attempt(async () => {
    await request('/web/account/password', {
      method: 'POST',
      body: {
        currentPassword: currentPassword.value,
        newPassword: newPassword.value,
        revokeCredentials: revokeCredentials.value,
      },
    })
    currentPassword.value = ''
    newPassword.value = ''
    revokeCredentials.value = false
  }, t('Password changed. Every other browser was signed out.'))

const startEnrolment = () =>
  attempt(async () => {
    enrolment.value = await request('/web/account/totp', {
      method: 'POST',
      body: { currentPassword: enrolPassword.value },
    })
    enrolPassword.value = ''
  }, t('Scan the code below, then enter a code from the app.'))

const confirmEnrolment = () =>
  attempt(async () => {
    await request('/web/account/totp/confirm', {
      method: 'POST',
      body: { code: enrolmentCode.value },
    })
    enrolment.value = null
    enrolmentCode.value = ''
  }, t('Authenticator enabled.'))

const disableTotp = () =>
  attempt(async () => {
    await request('/web/account/totp/disable', {
      method: 'POST',
      body: { currentPassword: disablePassword.value },
    })
    disablePassword.value = ''
  }, t('Authenticator removed.'))

const enableEmailCodes = () =>
  attempt(async () => {
    await request('/web/account/email-codes', {
      method: 'POST',
      body: { currentPassword: emailCodePassword.value },
    })
    emailCodePassword.value = ''
  }, t('Codes by email turned on.'))

const disableEmailCodes = () =>
  attempt(async () => {
    await request('/web/account/email-codes', {
      method: 'DELETE',
      body: { currentPassword: emailCodePassword.value },
    })
    emailCodePassword.value = ''
  }, t('Codes by email turned off.'))

const revokeOthers = () =>
  attempt(
    () => request('/web/account/sessions/revoke-others', { method: 'POST' }),
    t('Signed out everywhere else.'),
  )

const revoke = (id: number) =>
  attempt(
    () => request(`/web/account/sessions/${id}`, { method: 'DELETE' }),
    t('That session was signed out.'),
  )

function when(iso: string | null): string {
  return iso ? formatDate(iso) : t('date unknown')
}
</script>

<template>
  <section v-if="!auth.ssoOnly" class="card">
    <h2 class="card__title">{{ t('Password') }}</h2>
    <AppTextField
      v-model="currentPassword"
      :label="t('Current password')"
      type="password"
      autocomplete="current-password"
    />
    <AppTextField
      v-model="newPassword"
      :label="t('New password')"
      type="password"
      autocomplete="new-password"
      :hint="t('At least {count} characters', { count: auth.passwordMinimumLength })"
    />
    <label class="settings__check">
      <input v-model="revokeCredentials" type="checkbox" />
      <span>{{ t('Also remove all API keys, passkeys, connected accounts and connected applications') }}</span>
    </label>
    <p v-if="revokeCredentials" class="settings__detail">
      {{ t('Linked Zotero clients and applications have to be connected again.') }}
    </p>
    <AppButton :loading="busy" @click="savePassword">{{ t('Change password') }}</AppButton>
  </section>

  <section v-if="!auth.ssoOnly" class="card">
    <h2 class="card__title">{{ t('Authenticator app') }}</h2>

    <template v-if="account?.totpEnabled">
      <p class="settings__detail">{{ t('Signing in asks for a code.') }}</p>
      <AppTextField
        v-model="disablePassword"
        :label="t('Current password')"
        type="password"
        autocomplete="current-password"
      />
      <AppButton variant="outlined" :loading="busy" @click="disableTotp">
        {{ t('Remove authenticator') }}
      </AppButton>
    </template>

    <template v-else-if="enrolment">
      <p class="settings__detail">
        {{
          t('Add this secret to your authenticator app, then enter the code it shows. Nothing changes until you do.')
        }}
      </p>
      <code class="card__inset settings__secret">{{ enrolment.secret }}</code>
      <AppTextField v-model="enrolmentCode" :label="t('Code from the app')" inputmode="numeric" />
      <AppButton :loading="busy" @click="confirmEnrolment">{{ t('Turn on') }}</AppButton>
    </template>

    <template v-else>
      <p class="settings__detail">{{ t('Not enabled.') }}</p>
      <AppTextField
        v-model="enrolPassword"
        :label="t('Current password')"
        type="password"
        autocomplete="current-password"
      />
      <AppButton variant="tonal" :loading="busy" @click="startEnrolment">
        {{ t('Set up an authenticator') }}
      </AppButton>
    </template>
  </section>

  <section v-if="!auth.ssoOnly" class="card">
    <h2 class="card__title">{{ t('Codes by email') }}</h2>

    <template v-if="account?.emailCodesEnabled">
      <p class="settings__detail">{{ t('Signing in asks for a code sent to your address.') }}</p>
      <AppTextField
        v-model="emailCodePassword"
        :label="t('Current password')"
        type="password"
        autocomplete="current-password"
      />
      <AppButton variant="outlined" :loading="busy" @click="disableEmailCodes">
        {{ t('Turn off codes by email') }}
      </AppButton>
    </template>

    <template v-else-if="account?.user.emailVerified">
      <p class="settings__detail">
        {{
          t('A second factor for anyone without an authenticator app, and the way back in if you lose the one you have.')
        }}
      </p>
      <AppTextField
        v-model="emailCodePassword"
        :label="t('Current password')"
        type="password"
        autocomplete="current-password"
      />
      <AppButton variant="tonal" :loading="busy" @click="enableEmailCodes">
        {{ t('Turn on codes by email') }}
      </AppButton>
    </template>

    <template v-else>
      <!-- Codes sent to an address nobody has proved they can read would be a
           second factor in name only, so the server refuses; saying so here is
           better than offering a button that answers 400. -->
      <p class="settings__detail">
        {{ t('Confirm your email address first, so the codes go somewhere you can read.') }}
      </p>
    </template>
  </section>

  <section v-if="!auth.ssoOnly && (canUsePasskeys || keys.length)" class="card">
    <h2 class="card__title">{{ t('Passkeys') }}</h2>
    <p class="settings__detail">
      {{
        t(
          'A passkey signs you in on its own — your device checks it is you, and there is no password to steal.',
        )
      }}
    </p>

    <ul v-if="keys.length" class="settings__list">
      <li v-for="entry in keys" :key="entry.id">
        <div>
          <p class="settings__entry" dir="auto">{{ entry.name }}</p>
          <p class="settings__detail">
            <template v-if="entry.lastUsed">
              {{ t('Last used {when}', { when: formatDate(entry.lastUsed) }) }}
            </template>
            <template v-else>{{ t('Never used') }}</template>
            <!-- Worth saying when it is the only one: a passkey that lives on
                 one device goes with that device. -->
            <span v-if="!entry.backedUp"> · {{ t('On this device only') }}</span>
          </p>
        </div>
        <AppButton variant="text" :loading="busy" @click="removePasskey(entry.id)">
          {{ t('Remove') }}
        </AppButton>
      </li>
    </ul>

    <AppTextField
      v-model="passkeyPassword"
      :label="t('Current password')"
      type="password"
      autocomplete="current-password"
      :hint="t('Needed to add or remove one.')"
    />

    <template v-if="canUsePasskeys">
      <AppTextField
        v-model="newPasskeyName"
        :label="t('Name for a new passkey')"
        :hint="t('So you can tell it apart later — “Work laptop”, “Yubikey”.')"
      />
      <AppButton variant="tonal" :loading="busy" @click="addPasskey">
        {{ t('Add a passkey') }}
      </AppButton>
    </template>
  </section>

  <section v-if="auth.providers.length || connections.length" class="card">
    <h2 class="card__title">{{ t('Connected accounts') }}</h2>
    <p class="settings__detail">
      {{ t('Sign in here with an account you already have somewhere else.') }}
    </p>

    <ConfirmIdentity
      v-if="auth.ssoOnly || connectable.length"
      v-model="identityPassword"
      v-model:ready="confirmed"
    />

    <ul v-if="connections.length" class="settings__list">
      <li v-for="entry in connections" :key="entry.id">
        <div>
          <p class="settings__entry" dir="auto">{{ entry.displayName || entry.provider }}</p>
          <p class="settings__detail">
            <span dir="auto">{{ entry.assertedName }}</span>
            <span v-if="entry.lastSeen"> · {{ formatDate(entry.lastSeen) }}</span>
          </p>
        </div>
        <AppButton variant="text" :loading="busy" :disabled="auth.ssoOnly && !confirmed" @click="disconnect(entry.id)">
          {{ t('Disconnect') }}
        </AppButton>
      </li>
    </ul>

    <template v-if="confirmed">
      <button
        v-for="provider in connectable"
        :key="provider.slug"
        type="button"
        class="settings__connect"
        @click="connect(provider.slug)"
      >
        {{ t('Connect {provider}', { provider: provider.displayName }) }}
      </button>
    </template>
  </section>

  <section class="card">
    <h2 class="card__title">{{ t('Signed-in browsers') }}</h2>
    <ul class="settings__list">
      <li v-for="entry in account?.sessions ?? []" :key="entry.id">
        <div>
          <p class="settings__entry">
            {{ entry.userAgent || t('Unknown browser') }}
            <span v-if="entry.current" class="chip">{{ t('this one') }}</span>
          </p>
          <p class="settings__detail">
            {{ t('Last used {when}', { when: when(entry.lastSeen) }) }}
          </p>
        </div>
        <AppButton v-if="!entry.current" variant="text" @click="revoke(entry.id)">
          {{ t('Sign out') }}
        </AppButton>
      </li>
    </ul>
    <AppButton
      v-if="(account?.sessions?.length ?? 0) > 1"
      variant="outlined"
      :loading="busy"
      @click="revokeOthers"
    >
      {{ t('Sign out everywhere else') }}
    </AppButton>
  </section>
</template>

<style scoped>
@import '@/styles/settings.css';

/* An anchor rather than a button, for the same reason the sign-in page uses
   one: the server answers with a redirect to the directory. */
.settings__connect {
  display: inline-flex;
  align-items: center;
  min-height: 40px;
  padding: 0 var(--md-spacing-5);
  border-radius: var(--md-sys-shape-corner-full);
  box-shadow: inset 0 0 0 1px var(--md-sys-color-outline);
  color: var(--md-sys-color-primary);
  font-size: var(--md-sys-typescale-label-large-size);
  font-weight: var(--md-sys-typescale-weight-medium);
  font-family: inherit;
  text-decoration: none;
  background: transparent;
  border: 0;
  cursor: pointer;
}
</style>
