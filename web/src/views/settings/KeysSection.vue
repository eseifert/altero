<script setup lang="ts">
/**
 * The API keys on the account: what each may do, and what it has been doing.
 *
 * The list is loaded here rather than with the account, so that opening
 * settings to change a display name does not ask the server for credentials
 * nobody is looking at.
 */
import { onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { request } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import AppTextField from '@/components/AppTextField.vue'
import ConfirmIdentity from '@/components/ConfirmIdentity.vue'
import { useAuthStore } from '@/stores/auth'
import { formatDate, formatDateTime } from '@/formats'
import { message, usePanel } from './panel'

const { t } = useI18n()
const auth = useAuthStore()
const confirmed = ref(false)
const creating = ref(false)
/* Coming back from the directory that vouched for the account: this form is
   what the trip was for. */
watch(confirmed, (now) => now && auth.ssoOnly && (creating.value = true))
const identity = ref<InstanceType<typeof ConfirmIdentity> | null>(null)

interface KeyEntry {
  id: number
  name: string
  suffix: string
  created: string | null
  lastUsed: string | null
  lastAddress: string | null
  lastUserAgent: string | null
  access: { write: boolean; groups: boolean }
}

const { busy, failure, attempt } = usePanel()

const keys = ref<KeyEntry[]>([])
const newKeyName = ref('')
const newKeyPassword = ref('')
const newKeyWrite = ref(true)
const newKeyGroups = ref(true)
/** Held only until the page is left: the server will not show it again. */
const issuedKey = ref<string | null>(null)

onMounted(load)

async function load(): Promise<void> {
  try {
    keys.value = (await request<{ keys: KeyEntry[] }>('/web/account/keys')).keys
  } catch (thrown) {
    failure.value = message(thrown)
  }
}

const createKey = () =>
  attempt(async () => {
    const response = await request<{ key: string }>('/web/account/keys', {
      method: 'POST',
      body: {
        name: newKeyName.value,
        currentPassword: newKeyPassword.value,
        write: newKeyWrite.value,
        groups: newKeyGroups.value,
      },
    }).catch(async (error) => {
      await identity.value?.refresh()
      throw error
    })
    issuedKey.value = response.key
    newKeyName.value = ''
    newKeyPassword.value = ''
    creating.value = false
    await load()
  }, t('Key created. Copy it now — it is not shown again.'))

const revokeKey = (id: number, name: string) =>
  attempt(async () => {
    await request(`/web/account/keys/${id}`, { method: 'DELETE' })
    await load()
  }, t('“{name}” was revoked and stops working immediately.', { name }))

function when(iso: string | null): string {
  return iso ? formatDate(iso) : t('date unknown')
}

function describe(entry: KeyEntry): string {
  const scope = entry.access.write ? t('Read and write') : t('Read only')
  return entry.access.groups
    ? t('{scope}, including groups', { scope })
    : t('{scope}, personal library only', { scope })
}

/**
 * What a key has been doing, in one line.
 *
 * "Never used" is said outright rather than left blank: a key that has never
 * been used is the clearest candidate for revoking, and an empty cell reads as
 * missing information instead of as an answer.
 */
function lastSeen(entry: KeyEntry): string {
  if (!entry.lastUsed) {
    return t('Never used')
  }
  const when = t('Last used {when}', { when: formatDateTime(entry.lastUsed) })
  const where = entry.lastAddress ? t(' from {address}', { address: entry.lastAddress }) : ''
  const what = entry.lastUserAgent ? ` · ${entry.lastUserAgent}` : ''
  return `${when}${where}${what}`
}
</script>

<template>
  <!-- The heading above names the section; this card is all of it. -->
  <section class="card">
    <p class="settings__detail">
      {{
        t('What the Zotero app and any scripts use to sync. Linking Zotero from its own settings creates one of these for you.')
      }}
    </p>

    <ul v-if="keys.length" class="settings__list">
      <li v-for="entry in keys" :key="entry.id">
        <div>
          <p class="settings__entry">
            <span dir="auto">{{ entry.name }}</span>
            <code class="settings__suffix" dir="ltr">…{{ entry.suffix }}</code>
          </p>
          <p class="settings__detail">
            {{ t('{what} · created {when}', { what: describe(entry), when: when(entry.created) }) }}
          </p>
          <p class="settings__detail settings__usage">{{ lastSeen(entry) }}</p>
        </div>
        <AppButton variant="text" size="small" danger @click="revokeKey(entry.id, entry.name)">
          {{ t('Revoke') }}
        </AppButton>
      </li>
    </ul>
    <p v-else class="settings__detail">{{ t('No keys yet.') }}</p>

    <!-- Shown once. The server masks every key after this response. -->
    <div v-if="issuedKey" class="settings__issued">
      <p class="settings__detail">{{ t('Copy this now. It will not be shown again.') }}</p>
      <code class="card__inset settings__secret">{{ issuedKey }}</code>
      <AppButton variant="text" @click="issuedKey = null">{{ t('Done') }}</AppButton>
    </div>

    <AppButton v-if="!creating" variant="tonal" @click="creating = true">
      {{ t('Create a key') }}
    </AppButton>
    <!-- Hidden rather than left out: proving who is there asks the server first. -->
    <form v-show="creating" class="settings__new-key" @submit.prevent="createKey">
      <h3 class="card__title">{{ t('Create a key') }}</h3>
      <AppTextField
        v-model="newKeyName"
        :label="t('What is it for?')"
        :hint="t('For example, my laptop')"
      />
      <label class="check">
        <input v-model="newKeyWrite" type="checkbox" />
        <span>{{ t('Allow changes (Zotero needs this to sync)') }}</span>
      </label>
      <label class="check">
        <input v-model="newKeyGroups" type="checkbox" />
        <span>{{ t('Include group libraries') }}</span>
      </label>
      <ConfirmIdentity
        v-if="auth.ssoOnly"
        ref="identity"
        v-model="newKeyPassword"
        v-model:ready="confirmed"
      />
      <AppTextField
        v-else
        v-model="newKeyPassword"
        :label="t('Current password')"
        type="password"
        autocomplete="current-password"
      />
      <div class="card__actions">
        <AppButton type="submit" :loading="busy" :disabled="auth.ssoOnly && !confirmed">{{ t('Create') }}</AppButton>
        <AppButton variant="text" :disabled="busy" @click="creating = false">{{ t('Cancel') }}</AppButton>
      </div>
    </form>
  </section>
</template>

<style scoped>
@import '@/styles/settings.css';

/* Let the activity line clip within its row rather than widen the page. */
.settings__list li > div {
  min-inline-size: 0;
}

.settings__usage {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 26rem;
}

/* The four characters that say which key this row is. Plain, quiet text: a
   chip would say "chosen", and this is a label rather than a state. */
.settings__suffix {
  margin-inline-start: var(--md-spacing-2);
  color: var(--md-sys-color-on-surface-variant);
  font-family: var(--md-sys-typescale-font-mono);
  font-size: var(--md-sys-typescale-body-small-size);
  color: var(--md-sys-color-on-surface-variant);
}

.settings__issued {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-2);
  padding: var(--md-spacing-4);
  border: 1px solid var(--md-sys-color-primary);
  border-radius: var(--md-sys-shape-corner-small);
}

.settings__new-key {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-3);
}
</style>
