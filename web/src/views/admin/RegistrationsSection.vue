<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { request } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import ConfirmIdentity from '@/components/ConfirmIdentity.vue'
import { formatDate } from '@/formats'
import { message, usePanel } from './panel'

interface Application {
  id: number
  username: string
  email: string
  displayName: string
  created: string
  expires: string
}
const { t } = useI18n()
const { busy, failure, attempt } = usePanel()
const rows = ref<Application[]>([])
const selected = ref<Application | null>(null)
const password = ref('')
const confirmed = ref(false)
const after = ref(0)
const loading = ref(false)
const proofRevision = ref(0)

async function reload(): Promise<void> {
  loading.value = true
  try {
    rows.value = (await request<{ requests: Application[] }>(`/web/admin/registrations?after_id=${after.value}&limit=50`)).requests
    selected.value = null
    password.value = ''
  } finally { loading.value = false }
}
async function page(cursor: number): Promise<void> {
  after.value = cursor
  try { await reload() } catch (thrown) { failure.value = message(thrown) }
}
function choose(row: Application): void {
  selected.value = row
  password.value = ''
  confirmed.value = false
}
async function decide(action: 'approve' | 'reject'): Promise<void> {
  const row = selected.value
  if (!row) return
  await attempt(async () => {
    try {
      await request(`/web/admin/registrations/${row.id}/${action}`, {
        method: 'POST', body: action === 'approve' ? { currentPassword: password.value } : {},
      })
      await reload()
    } catch (thrown) {
      password.value = ''
      confirmed.value = false
      proofRevision.value++
      throw thrown
    }
  }, action === 'approve' ? t('Registration approved.') : t('Registration rejected.'))
}
onMounted(() => page(0))
</script>

<template>
  <section class="card registrations">
    <p class="card__note">{{ t('Only verified requests appear here. Approval creates an account; the applicant then chooses a password.') }}</p>
    <AppButton variant="text" :disabled="busy || loading" @click="page(after)">{{ t('Refresh') }}</AppButton>
    <p v-if="loading" class="card__note" role="status">{{ t('Loading…') }}</p>
    <p v-else-if="!rows.length" class="card__note">{{ t('No requests await approval.') }}</p>
    <ul v-else class="card__rows">
      <li v-for="row in rows" :key="row.id" class="registrations__row">
        <div>
          <strong dir="auto">{{ row.username }}</strong>
          <span v-if="row.displayName" dir="auto"> · {{ row.displayName }}</span>
          <p class="card__note" dir="auto">{{ row.email }}</p>
          <p class="card__note">{{ t('Created {date}', { date: formatDate(row.created) }) }}</p>
          <p class="card__note">{{ t('Request expires: {date}', { date: formatDate(row.expires) }) }}</p>
        </div>
        <AppButton variant="outlined" size="small" :disabled="busy" @click="choose(row)">{{ t('Review') }}</AppButton>
        <form v-if="selected?.id === row.id" class="registrations__decision" @submit.prevent="decide('approve')">
          <ConfirmIdentity :key="proofRevision" v-model="password" v-model:ready="confirmed" />
          <div class="card__actions">
            <AppButton type="submit" :disabled="!confirmed || busy" :loading="busy">{{ t('Approve') }}</AppButton>
            <AppButton type="button" variant="text" danger :disabled="busy" @click="decide('reject')">{{ t('Reject') }}</AppButton>
          </div>
        </form>
      </li>
    </ul>
    <div class="card__actions">
      <AppButton v-if="after" variant="text" :disabled="busy || loading" @click="page(0)">{{ t('First page') }}</AppButton>
      <AppButton v-if="rows.length === 50" variant="text" :disabled="busy || loading" @click="page(rows[rows.length - 1]!.id)">{{ t('Next page') }}</AppButton>
    </div>
  </section>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.registrations__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-2);
  padding-block: var(--md-spacing-3);
  overflow-wrap: anywhere;
}

.registrations__decision {
  display: flex;
  flex: 1 1 100%;
  flex-direction: column;
  gap: var(--md-spacing-3);
}
</style>
