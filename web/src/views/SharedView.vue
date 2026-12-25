<script setup lang="ts">
/**
 * One shared collection, on a page whoever holds the link may be reading.
 *
 * The other half of "share a collection, not an entire library" — the half a
 * server can answer. As sync it is impossible: a Zotero client syncs libraries,
 * and scoping below one means lying to it about what a library holds. As a page
 * it is this, and nothing on it assumes an account: no libraries, no tree of
 * somebody else's collections, no control that writes.
 *
 * Shaped like the profile page rather than like the library's three panes,
 * because a reader here is reading a list — what each work is, who wrote it,
 * and whether the file can be had — and a pane beside a tree they cannot use
 * would be furniture. The one thing this page has that a profile does not is
 * the little tree of collections *inside* the shared one, when the link carries
 * them: a shared branch is still a branch, and the reader should be able to
 * walk it.
 *
 * The token is the whole credential and it is in the address bar, which is what
 * a link means. Nothing on this page reveals who made it, who else may read it,
 * or that anything else exists in the library it came from.
 */
import { computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import AppButton from '@/components/AppButton.vue'
import PublicEntry from '@/components/PublicEntry.vue'
import { formatDate } from '@/formats'
import { loadLabels } from '@/items/labels'
import { useLocaleStore } from '@/stores/locale'
import { useSharedStore } from '@/stores/shared'

const props = defineProps<{ token: string }>()

const { t } = useI18n()
const locale = useLocaleStore()
const store = useSharedStore()

onMounted(() => void store.load(props.token))

/* The field names are the schema's, in the reader's language, exactly as in
   the library view — and from `active` rather than the account's setting,
   which is null for the visitor this page mostly has. */
watch(
  () => locale.active,
  (tag) => void loadLabels(tag),
  { immediate: true },
)

watch(
  () => props.token,
  (token) => void store.load(token),
)

/* ---- Narrowing to one collection inside the shared one ---- */

const heading = computed(() => store.shared?.collection ?? '')

async function narrow(key: string | null): Promise<void> {
  store.inside = key
  await store.refresh(props.token)
}

/* Searching redraws from the top. Debounced by the reader pressing Enter rather
   than by a timer: a shared page has no live list to keep in step with, and a
   request per keystroke against somebody else's server is not neighbourly. */
async function submitSearch(): Promise<void> {
  await store.refresh(props.token)
}

</script>

<template>
  <div class="page shared">
    <p v-if="store.busy && !store.shared" class="page__note">{{ t('Loading…') }}</p>

    <!--
      A link that never was, one that was revoked, one that has expired and one
      whose collection has been thrown away are the same fact from here: there
      is no such page. The server does not distinguish them, and neither does
      this.
    -->
    <section v-else-if="store.missing" class="page">
      <h1 class="page__title">{{ t('No such link') }}</h1>
      <p class="page__note">{{ t('This link has been revoked, has expired, or never existed.') }}</p>
    </section>

    <p v-else-if="!store.shared && store.error" class="message message--error" role="alert">
      {{ store.error }}
    </p>

    <template v-else-if="store.shared">
      <header>
        <p class="page__note">{{ t('Shared from {library}', { library: store.shared.library }) }}</p>
        <h1 class="page__title" dir="auto">{{ heading }}</h1>
        <p class="page__note">
          {{ t('{count} item | {count} items', { count: store.shared.numItems }, store.shared.numItems) }}
          <template v-if="store.shared.expires">
            · {{ t('This link stops working {date}.', { date: formatDate(store.shared.expires) }) }}
          </template>
        </p>
      </header>

      <form class="shared__search" @submit.prevent="submitSearch">
        <input
          v-model="store.search"
          class="control control--block"
          type="search"
          dir="auto"
          enterkeyhint="search"
          :aria-label="t('Search')"
          :placeholder="t('Search')"
        />
      </form>

      <!-- The collections inside the shared one, when the link carries them.
           Flat rather than nested: this is a way of narrowing a list, not a
           second sidebar, and the reader has no library to navigate. -->
      <nav v-if="store.collections.length" class="shared__tree" :aria-label="t('Collections')">
        <button
          class="shared__crumb"
          type="button"
          :aria-pressed="store.inside === null"
          :class="{ 'shared__crumb--on': store.inside === null }"
          @click="narrow(null)"
        >
          {{ t('Everything') }}
        </button>
        <button
          v-for="entry in store.collections"
          dir="auto"
          :key="entry.key"
          class="shared__crumb"
          type="button"
          :aria-pressed="store.inside === entry.key"
          :class="{ 'shared__crumb--on': store.inside === entry.key }"
          @click="narrow(entry.key)"
        >
          {{ entry.data.name }}
        </button>
      </nav>

      <p v-if="store.error" class="message message--error" role="alert">{{ store.error }}</p>

      <p v-if="!store.items.length" class="page__note">{{ t('Nothing here.') }}</p>

      <ol v-else class="shared__list">
        <PublicEntry
          v-for="item in store.items"
          :key="item.key"
          :item="item"
          :opened="store.opened === item.key"
          :children="store.children"
          :citation-address="`/web/shared/${encodeURIComponent(token)}/items/${item.key}/citation`"
          :file-url="(key, options) => store.fileUrl(token, key, options)"
          :files="store.shared.files"
          @open="store.open(token, item.key)"
        />
      </ol>

      <AppButton
        v-if="store.hasMore"
        class="shared__more"
        variant="outlined"
        :loading="store.loadingMore"
        @click="store.more(token)"
      >
        {{ t('Show more') }}
      </AppButton>
    </template>
  </div>
</template>

<style scoped>
.shared__search {
  max-width: 24rem;
}

/* A row of pills that wraps. The shared branch is usually a handful of
   collections; a library-sized tree is not what a link hands out. */
.shared__tree {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-spacing-2);
}

.shared__crumb {
  min-height: var(--control-height-small);
  padding: 0 var(--md-spacing-3);
  border: 1px solid var(--md-sys-color-outline);
  border-radius: var(--md-sys-shape-corner-full);
  background: none;
  color: inherit;
  font: inherit;
  font-size: var(--md-sys-typescale-body-medium-size);
  cursor: pointer;
}

.shared__crumb:hover {
  background: var(--md-sys-state-hover-surface);
}

.shared__crumb--on,
.shared__crumb--on:hover {
  border-color: transparent;
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

.shared__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.shared__more {
  align-self: center;
}
</style>
