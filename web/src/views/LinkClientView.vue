<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'

import { ApiError, request } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import ConfirmIdentity from '@/components/ConfirmIdentity.vue'
import { formatDateTime } from '@/formats'
import { forgetClientLink, rememberClientLink, rememberedClientLink, takeLinkToken } from '@/linktoken'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()

interface LinkRequest {
  status: string
  requestedUserId: number | null
  expiresInSeconds: number
  canApprove: boolean
  reason: string | null
  /** When the request was started, and from where: anybody can start one. */
  requested: string
  address: string
  userAgent: string
  /** Whether it came from the address this browser is using. */
  sameAddress: boolean
}

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const token = ref('')

const details = ref<LinkRequest | null>(null)
const password = ref('')
const confirmed = ref(false)
const identity = ref<InstanceType<typeof ConfirmIdentity> | null>(null)
const state = ref<'loading' | 'asking' | 'approved' | 'declined' | 'failed'>('loading')
const failure = ref<string | null>(null)
const busy = ref(false)

onMounted(async () => {
  const taken = await takeLinkToken(route, router)
  if (taken) rememberClientLink(taken)
  token.value = taken || rememberedClientLink() || ''
  if (!token.value) {
    failure.value = t('That link is missing its token.')
    state.value = 'failed'
    return
  }
  try {
    details.value = await request<LinkRequest>('/web/link/lookup', {
      method: 'POST',
      body: { token: token.value },
    })
    state.value = 'asking'
  } catch (thrown) {
    failure.value =
      thrown instanceof ApiError && thrown.status === 404
        ? t('That request has expired or does not exist. Start the sign-in again in Zotero.')
        : message(thrown)
    state.value = 'failed'
  }
})

function message(thrown: unknown): string {
  return thrown instanceof Error ? thrown.message : String(thrown)
}

async function approve(): Promise<void> {
  busy.value = true
  failure.value = null
  try {
    await request('/web/link/approve', {
      method: 'POST',
      body: { token: token.value, currentPassword: password.value },
    })
    forgetClientLink()
    state.value = 'approved'
  } catch (thrown) {
    failure.value = message(thrown)
    // The refusal may be a proof that lapsed while the page stood open.
    await identity.value?.refresh()
  } finally {
    password.value = ''
    busy.value = false
  }
}

async function decline(): Promise<void> {
  busy.value = true
  try {
    await request('/web/link/deny', { method: 'POST', body: { token: token.value } })
    forgetClientLink()
    state.value = 'declined'
  } catch (thrown) {
    failure.value = message(thrown)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="auth-form">
    <h1>{{ t('Connect Zotero') }}</h1>

    <p v-if="state === 'loading'" class="auth-form__lead">{{ t('Checking the request…') }}</p>

    <template v-else-if="state === 'approved'">
      <p class="auth-form__lead">
        {{ t('Done. Zotero is picking up the connection now — you can close this page and go back to it.') }}
      </p>
      <AppButton full-width @click="$router.push({ name: 'library' })">
        {{ t('Go to your library') }}
      </AppButton>
    </template>

    <template v-else-if="state === 'declined'">
      <p class="auth-form__lead">{{ t('Refused. Zotero has been told to stop waiting.') }}</p>
      <AppButton variant="text" full-width @click="$router.push({ name: 'library' })">
        {{ t('Go to your library') }}
      </AppButton>
    </template>

    <template v-else-if="state === 'failed'">
      <p class="auth-form__error" role="alert">{{ failure }}</p>
    </template>

    <template v-else-if="details && !details.canApprove">
      <p class="auth-form__error" role="alert">{{ details.reason }}</p>
      <AppButton variant="text" full-width @click="$router.push({ name: 'library' })">
        {{ t('Go to your library') }}
      </AppButton>
    </template>

    <template v-else>
      <p class="auth-form__lead">
        {{ t('A Zotero client is asking to connect to') }}
        <strong dir="auto">{{ auth.user?.username }}</strong
        >.
      </p>

      <!-- Said plainly, because it is a bigger grant than it looks: the key
           outlives this browser session and cannot be scoped down later. -->
      <ul class="link__grants">
        <li>{{ t('Read and change everything in your library') }}</li>
        <li>{{ t('Read and change any group library you belong to') }}</li>
        <li>{{ t('Download and upload attachments') }}</li>
      </ul>
      <p class="link__note">
        {{
          t('This creates a key that keeps working until you remove it in Settings, even after you sign out here.')
        }}
      </p>

      <!-- Anybody can start a request and send its link to somebody signed in
           here, who would then hand them the key. So say where it came from. -->
      <p class="link__caution" role="note">
        {{ t('Only continue if you just started connecting Zotero yourself. Never approve a link somebody sent you.') }}
      </p>
      <p v-if="details?.address" class="link__note">
        <i18n-t keypath="Requested {time} from {address}.">
          <template #time>{{ formatDateTime(details.requested) }}</template>
          <template #address><bdi dir="ltr">{{ details.address }}</bdi></template>
        </i18n-t>
        <template v-if="!details.sameAddress">
          {{ ' ' }}{{ t('That is not the address this browser is using.') }}
        </template>
      </p>
      <p v-if="details?.userAgent" class="link__note link__agent" dir="ltr">{{ details.userAgent }}</p>

      <ConfirmIdentity ref="identity" v-model="password" v-model:ready="confirmed" />

      <p v-if="failure" class="auth-form__error" role="alert">{{ failure }}</p>

      <AppButton type="button" full-width :loading="busy" :disabled="!confirmed" @click="approve">
        {{ t('Connect') }}
      </AppButton>
      <AppButton variant="text" full-width :disabled="busy" @click="decline">
        {{ t('Not now') }}
      </AppButton>
    </template>
  </section>
</template>

<style scoped>
@import '@/styles/auth-form.css';

.link__grants {
  margin: 0;
  padding-inline-start: var(--md-spacing-5);
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-1);
}

.link__note {
  margin: 0;
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-small-size);
}

.link__caution {
  margin: 0;
  color: var(--md-sys-color-on-surface);
  font-size: var(--md-sys-typescale-body-small-size);
  font-weight: 500;
}

.link__agent {
  overflow-wrap: anywhere;
}
</style>
