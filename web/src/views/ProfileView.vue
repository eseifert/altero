<script setup lang="ts">
/**
 * One person's published work, on a page anybody may be reading.
 *
 * What the desktop client promises when it publishes something: "Items you add
 * to My Publications will be shown on your profile page." This is that page.
 * It is the only view in the interface that draws for a visitor who is not
 * signed in, so nothing on it assumes an account: no library, no collections,
 * no controls that write.
 *
 * A list rather than the library's three panes. A reader here is reading a
 * bibliography — what the work is, who wrote it, when, under what licence, and
 * whether the file can be had — so each entry opens in place instead of
 * filling a pane beside a tree they cannot use.
 */
import { computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import AppButton from '@/components/AppButton.vue'
import PublicEntry from '@/components/PublicEntry.vue'
import { loadLabels } from '@/items/labels'
import { useAuthStore } from '@/stores/auth'
import { useLocaleStore } from '@/stores/locale'
import { useProfileStore } from '@/stores/profile'

const props = defineProps<{ username: string }>()

const { t } = useI18n()
const auth = useAuthStore()
const locale = useLocaleStore()
const store = useProfileStore()

onMounted(() => void store.load(props.username))

/* The field names are the schema's, in the reader's language, exactly as in
   the library view — and taken from `active` rather than from the account's
   setting, which is null for the visitor this page mostly has. `active` is what
   that resolves to here and now, and it carries the region the schema
   distinguishes `pt-BR` from `pt-PT` by. Watched rather than read once, because
   the names always arrive after the first render. */
watch(
  () => locale.active,
  (tag) => void loadLabels(tag),
  { immediate: true },
)

/* /u/ada and /u/grace are the same component with a different parameter, so
   the load has to follow the parameter rather than the mount. */
watch(
  () => props.username,
  (name) => void store.load(name),
)

const heading = computed(() => store.profile?.displayName ?? props.username)

/** What the owner's own setting means, said in a sentence on their own page. */
const audience = computed(() => {
  switch (store.profile?.visibility) {
    case 'public':
      return t('Anyone can see this page, with no account here.')
    case 'users':
      return t('Only people signed in to this server can see this page.')
    case 'private':
      return t('Nobody but you can see this page.')
    default:
      return ''
  }
})
</script>

<template>
  <div class="page profile">
    <p v-if="store.busy" class="page__note">{{ t('Loading…') }}</p>

    <!--
      A profile nobody may read is reported as absent, so this one message
      covers both. The hint below it is the useful half of what the server
      will not say: some pages here are shown only to people signed in.
    -->
    <section v-else-if="store.missing" class="page">
      <h1 class="page__title">{{ t('No such profile') }}</h1>
      <p class="page__note">{{ t('Nobody here goes by that name.') }}</p>
      <p v-if="!auth.isAuthenticated" class="page__note">
        {{ t('Some profiles are shown only to people signed in.') }}
        <!-- Back to this page afterwards, named rather than read off the
             current route: this page is the destination whichever way the
             visitor arrived at it. -->
        <RouterLink :to="{ name: 'sign-in', query: { next: `/u/${username}` } }">
          {{ t('Sign in') }}
        </RouterLink>
      </p>
    </section>

    <!-- A refusal is `missing` above and a stopped server is this: without it
         a failure that is neither leaves the page blank, saying nothing. -->
    <p v-else-if="!store.profile && store.error" class="message message--error" role="alert">
      {{ store.error }}
    </p>

    <template v-else-if="store.profile">
      <header class="profile__header">
        <h1 class="page__title" dir="auto">{{ heading }}</h1>
        <p class="page__note">
          <span dir="auto">{{ store.profile.username }}</span>
          ·
          {{
            t(
              '{count} publication | {count} publications',
              { count: store.profile.numPublications },
              store.profile.numPublications,
            )
          }}
        </p>
      </header>

      <!-- Shown to the owner and to nobody else: the server sends `visibility`
           to them alone. -->
      <p v-if="store.profile.owner" class="message profile__own" role="status">
        <span>{{ t('This is your public page.') }} {{ audience }}</span>
        <RouterLink :to="{ name: 'settings', params: { section: 'profile' } }">
          {{ t('Change who can see it') }}
        </RouterLink>
      </p>

      <p v-if="store.error" class="message message--error" role="alert">{{ store.error }}</p>

      <p v-if="!store.items.length" class="page__note">
        {{ t('Nothing has been published here yet.') }}
      </p>

      <ol v-else class="profile__list">
        <PublicEntry
          v-for="item in store.items"
          :key="item.key"
          :item="item"
          :opened="store.opened === item.key"
          :children="store.children"
          :citation-address="`/web/profiles/${encodeURIComponent(username)}/items/${item.key}/citation`"
          :file-url="(key, options) => store.fileUrl(username, key, options)"
          files
          rights
          @open="store.open(username, item.key)"
        />
      </ol>

      <AppButton
        v-if="store.hasMore"
        class="profile__more"
        variant="outlined"
        :loading="store.loadingMore"
        @click="store.more(username)"
      >
        {{ t('Show more') }}
      </AppButton>
    </template>
  </div>
</template>

<style scoped>
.profile__own {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-1) var(--md-spacing-3);
}

/* The notice has its own surface; use its matching foreground. */
.profile__own a {
  color: inherit;
}

.profile__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.profile__more {
  align-self: center;
}
</style>
