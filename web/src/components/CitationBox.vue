<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import { request } from '@/api/client'
import AppButton from '@/components/AppButton.vue'
import { CITATION_STYLES } from '@/items/citationstyles'
import { cleanBibliography } from '@/sanitize'

/*
 * An item's citation in a style the reader picks.
 *
 * The server's own CSL processor renders it from the item's data, so the page
 * asks for one rather than growing a second implementation, in a second
 * language, to disagree with the first. The detail pane, a public profile and
 * a shared collection all ask for it here.
 */

const props = defineProps<{
  /** The item's citation address, which the chosen style is added to. */
  address: string
}>()

const { t } = useI18n()

const style = ref(CITATION_STYLES[0].id)
const bibliography = ref<string | null>(null)
const citing = ref(false)
const failure = ref<string | null>(null)

async function cite(): Promise<void> {
  const address = props.address
  citing.value = true
  failure.value = null
  try {
    const payload = await request<{ bib: string }>(`${address}?style=${style.value}`)
    // Another item may have been opened while this was rendered.
    if (props.address === address) bibliography.value = payload.bib
  } catch (thrown) {
    if (props.address !== address) return
    failure.value = thrown instanceof Error ? thrown.message : String(thrown)
  } finally {
    if (props.address === address) citing.value = false
  }
}

/* A citation belongs to the item it was rendered for; showing the previous
   item's is worse than showing none. */
watch(
  () => props.address,
  () => {
    bibliography.value = null
    failure.value = null
    citing.value = false
  },
)
</script>

<template>
  <div class="citation">
    <div class="citation__tools">
      <select v-model="style" class="control citation__style" :aria-label="t('Citation style')">
        <option v-for="entry in CITATION_STYLES" :key="entry.id" :value="entry.id">
          {{ entry.name }}
        </option>
      </select>
      <AppButton class="citation__render" variant="outlined" :loading="citing" @click="cite">
        {{ t('Render') }}
      </AppButton>
    </div>
    <p v-if="failure" class="message message--error" role="alert">{{ failure }}</p>
    <div v-else-if="bibliography" class="card__inset citation__text" dir="auto" v-html="cleanBibliography(bibliography)"></div>
  </div>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.citation {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-2);
}

.citation__tools {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-spacing-2);
}

.citation__style {
  flex: 1 1 8rem;
  min-width: 0;
  max-width: 20rem;
}

.citation__text {
  max-width: 60ch;
  word-break: break-word;
  overflow-wrap: anywhere;
}
</style>
