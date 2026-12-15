<script setup lang="ts">
/**
 * Setting a password from a link an administrator issued.
 *
 * Unguarded, like the confirmation link: it is followed in whatever browser
 * happens to be open, frequently not the one that will use the account, and
 * the token in it is the whole credential.
 *
 * The account is named before a password is asked for, so somebody who was
 * sent the wrong link sees that before typing anything, and an expired one
 * says so rather than taking a password and then refusing it.
 */
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'

import { ApiError, request } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import AppTextField from '@/components/AppTextField.vue'
import { takeLinkToken } from '@/linktoken'
import { useAuthStore } from '@/stores/auth'

const { t } = useI18n()

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const state = ref<'checking' | 'ready' | 'done' | 'failed'>('checking')
const account = ref<{ username: string; displayName: string } | null>(null)
const password = ref('')
/**
 * On by default: a reset is how somebody locked out of their account gets back
 * in, and whoever took the password may have added a way in of their own. The
 * note below says what unticking keeps, so nobody loses their clients unawares.
 */
const revoke = ref(true)
const busy = ref(false)
const failure = ref<string | null>(null)

const token = ref('')

function message(thrown: unknown): string {
  return thrown instanceof ApiError ? thrown.message : String(thrown)
}

onMounted(async () => {
  token.value = await takeLinkToken(route, router)
  if (!token.value) {
    state.value = 'failed'
    return
  }
  try {
    account.value = await request('/web/auth/reset/lookup', {
      method: 'POST',
      body: { token: token.value },
    })
    state.value = 'ready'
  } catch (thrown) {
    failure.value = message(thrown)
    state.value = 'failed'
  }
})

async function submit(): Promise<void> {
  busy.value = true
  failure.value = null
  try {
    await request('/web/auth/reset', {
      method: 'POST',
      body: { token: token.value, password: password.value, revokeCredentials: revoke.value },
    })
    state.value = 'done'
  } catch (thrown) {
    // The link is not spent by a password the server refused, so the form
    // stays open rather than sending somebody back to ask for another link.
    failure.value = message(thrown)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="auth-form">
    <h1>{{ t('Set a password') }}</h1>

    <p v-if="state === 'checking'" class="auth-form__lead">{{ t('Checking the link…') }}</p>

    <template v-else-if="state === 'ready'">
      <p class="auth-form__lead">
        {{ t('Setting the password for {username}.', { username: account?.username }) }}
      </p>
      <form @submit.prevent="submit">
        <AppTextField
          v-model="password"
          type="password"
          :label="t('New password')"
          autocomplete="new-password"
          :error="failure"
        />
        <label class="reset__check">
          <input v-model="revoke" type="checkbox" />
          <span>{{ t('Also remove all API keys, passkeys, connected accounts and connected applications') }}</span>
        </label>
        <p v-if="revoke" class="auth-form__aside">
          {{ t('Linked Zotero clients and applications have to be connected again.') }}
        </p>
        <AppButton type="submit" full-width :disabled="busy || !password">
          {{ t('Set password') }}
        </AppButton>
      </form>
    </template>

    <template v-else-if="state === 'done'">
      <p class="auth-form__lead">
        {{ t('Password set. Every other signed-in browser was signed out.') }}
      </p>
      <AppButton full-width @click="router.push({ name: 'sign-in' })">{{ t('Sign in') }}</AppButton>
    </template>

    <template v-else>
      <p class="auth-form__error" role="alert">
        {{ failure ?? t('That link is not valid or has expired.') }}
      </p>
      <!-- Where the instance offers the form, sending somebody to it is more
           use than telling them to find an administrator. -->
      <p v-if="auth.passwordResetOpen" class="auth-form__lead">
        {{ t('Ask for a new one. Your current password still works.') }}
      </p>
      <p v-else class="auth-form__lead">
        {{ t('Ask whoever runs this server for a new one. Your current password still works.') }}
      </p>
      <AppButton
        v-if="auth.passwordResetOpen"
        variant="text"
        full-width
        @click="router.push({ name: 'forgot-password' })"
      >
        {{ t('Forgotten password?') }}
      </AppButton>
      <AppButton variant="text" full-width @click="router.push({ name: 'sign-in' })">
        {{ t('Sign in') }}
      </AppButton>
    </template>
  </section>
</template>

<style scoped>
@import '@/styles/auth-form.css';

.reset__check {
  display: flex;
  align-items: center;
  gap: var(--md-spacing-2);
  margin-block: var(--md-spacing-3);
  font-size: var(--md-sys-typescale-body-medium-size);
  color: var(--md-sys-color-on-surface-variant);
}

.reset__check input {
  accent-color: var(--md-sys-color-primary);
  /* As in settings: the box is the target, at the size WCAG 2.2 asks. */
  flex: none;
  width: 1.5rem;
  height: 1.5rem;
}
</style>
