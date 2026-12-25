<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import CitationBox from '@/components/CitationBox.vue'
import ItemTypeIcon from '@/components/ItemTypeIcon.vue'
import { fieldLabel, itemTypeLabel } from '@/items/labels'
import { getItemTitle } from '@/items/titles'
import { externalHref, fieldHref } from '@/links'
import { LICENSES } from '@/publications/licenses'
import { cleanNote } from '@/sanitize'
import type { ItemEnvelope } from '@/stores/library'

/**
 * One work on a page anybody may be reading: a profile or a shared collection.
 *
 * It opens in place instead of filling a pane beside a tree the reader cannot
 * use. A reader here wants to know what the work is, who wrote it, when, under
 * what license, and whether the file can be had.
 */
const props = defineProps<{
  item: ItemEnvelope
  opened: boolean
  /** The notes and attachments of the open entry. */
  children: ItemEnvelope[]
  /** Where this item's citation is asked for. */
  citationAddress: string
  fileUrl: (key: string, options?: { download?: boolean }) => string
  /** Whether the page hands out the files as well as naming them. */
  files: boolean
  /** Whether the license the work states is shown, as on a profile. */
  rights?: boolean
}>()

const emit = defineEmits<{ open: [] }>()

const { t } = useI18n()

/**
 * Fields worth showing under an entry, in the order they are shown.
 *
 * Not every field the item has: this is somebody else's bibliography, and the
 * ones that matter to a reader are what it is, where it appeared, and how to
 * reach it. The rest is in the citation, which the server renders in full.
 */
const SHOWN = [
  'publicationTitle',
  'bookTitle',
  'publisher',
  'university',
  'institution',
  'volume',
  'issue',
  'pages',
  'DOI',
  'ISBN',
  'url',
]

const title = computed(
  () => getItemTitle(props.item) || t(props.item.data.itemType === 'note' ? 'Note' : '(untitled)'),
)

const creators = computed(() => {
  const list = Array.isArray(props.item.data.creators) ? props.item.data.creators : []
  return (list as { firstName?: string; lastName?: string; name?: string }[])
    .map((one) => one.name ?? `${one.firstName ?? ''} ${one.lastName ?? ''}`.trim())
    .filter(Boolean)
    .join(', ')
})

/** The item's own date, as its author typed it: never reformatted. */
const stated = computed(() => (props.item.data.date as string) || '')

const abstract = computed(() => (props.item.data.abstractNote as string) || '')

const fields = computed(() =>
  SHOWN.filter(
    (name) => typeof props.item.data[name] === 'string' && props.item.data[name] !== '',
  ).map((name) => ({ name, label: fieldLabel(name), value: props.item.data[name] as string })),
)

/**
 * The license the work states, and where that license is published.
 *
 * Matched against the table the publishing wizard writes from, so a work
 * published here links to the deed a reader can act on. A `rights` field
 * saying anything else is shown as the text it is: it is data somebody typed,
 * and guessing a URL for it would be inventing a permission.
 */
const license = computed(() => {
  const rights = props.item.data.rights
  if (!props.rights || typeof rights !== 'string' || !rights) return null
  return { name: rights, url: LICENSES.find((entry) => entry.name === rights)?.url ?? null }
})

const attachments = computed(() =>
  props.children.filter((child) => child.data.itemType === 'attachment'),
)

const notes = computed(() => props.children.filter((child) => child.data.itemType === 'note'))

/** What an attachment is called: its title, else its filename, else its key. */
function attachmentName(child: ItemEnvelope): string {
  return getItemTitle(child) || child.data.filename || child.key
}

/** Whether this server holds the bytes, as opposed to a bookmarked address. */
function isStored(child: ItemEnvelope): boolean {
  return typeof child.data.linkMode === 'string' && child.data.linkMode.startsWith('imported')
}
</script>

<template>
  <li class="entry">
    <button class="entry__summary" type="button" :aria-expanded="opened" @click="emit('open')">
      <ItemTypeIcon :item-type="item.data.itemType" :size="18" />
      <span class="entry__headings">
        <span class="entry__title" dir="auto">{{ title }}</span>
        <span class="entry__byline">
          <span v-if="creators" dir="auto">{{ creators }}</span>
          <span v-if="stated">{{ stated }}</span>
          <span>{{ itemTypeLabel(item.data.itemType) }}</span>
        </span>
      </span>
    </button>

    <div v-if="opened" class="entry__detail">
      <p v-if="abstract" class="entry__abstract" dir="auto">{{ abstract }}</p>

      <dl v-if="fields.length" class="entry__fields">
        <template v-for="field in fields" :key="field.name">
          <dt>{{ field.label }}</dt>
          <dd dir="auto">
            <a
              v-if="field.name === 'url' || field.name === 'DOI'"
              :href="fieldHref(field.name, field.value)"
              target="_blank"
              rel="noopener noreferrer"
              >{{ field.value }}</a
            >
            <span v-else>{{ field.value }}</span>
          </dd>
        </template>
      </dl>

      <!-- The answer to the wizard's license question, linked to the deed when
           it is one of the licenses it offers. -->
      <p v-if="license" class="entry__rights">
        <span class="entry__label">{{ fieldLabel('rights') }}</span>
        <a
          v-if="license.url"
          :href="license.url"
          target="_blank"
          rel="noopener noreferrer license"
          dir="auto"
          >{{ license.name }}</a
        >
        <span v-else dir="auto">{{ license.name }}</span>
      </p>

      <!-- Listed whether or not the page carries the bytes: an item whose PDF
           is not on offer still has one, and a page that hid it would be
           describing a different item than the library holds. -->
      <section v-if="attachments.length" class="entry__section">
        <h2 class="entry__heading">{{ t('Attachments') }}</h2>
        <ul class="entry__files">
          <li v-for="child in attachments" :key="child.key">
            <template v-if="isStored(child) && files">
              <a :href="fileUrl(child.key)" dir="auto" target="_blank" rel="noopener">{{
                attachmentName(child)
              }}</a>
              <a class="entry__download" :href="fileUrl(child.key, { download: true })">{{
                t('Download')
              }}</a>
            </template>
            <!-- A bookmark: the address travels with the item, the bytes were
                 never here. -->
            <a
              v-else-if="typeof child.data.url === 'string'"
              dir="auto"
              :href="externalHref(child.data.url)"
              target="_blank"
              rel="noopener noreferrer"
              >{{ attachmentName(child) }}</a
            >
            <span v-else dir="auto">{{ attachmentName(child) }}</span>
          </li>
        </ul>
        <p v-if="!files" class="entry__label">
          {{ t('This link does not include the files themselves.') }}
        </p>
      </section>

      <section class="entry__section">
        <h2 class="entry__heading">{{ t('Citation') }}</h2>
        <CitationBox :address="citationAddress" />
      </section>

      <section v-if="notes.length" class="entry__section">
        <h2 class="entry__heading">{{ t('Notes') }}</h2>
        <!-- The note as its author wrote it, which Zotero stores as HTML,
             cleaned of anything that could run. The same rendering the
             library view gives it. -->
        <div
          v-for="child in notes"
          :key="child.key"
          class="entry__note"
          dir="auto"
          v-html="cleanNote(child.data.note)"
        ></div>
      </section>
    </div>
  </li>
</template>

<style scoped>
@import '@/styles/surfaces.css';

/* A hairline between entries rather than a card each: the page is one list,
   and boxing every row would make a bibliography look like a dashboard. */
.entry + .entry {
  border-top: 1px solid var(--md-sys-color-outline-variant);
}

.entry__summary {
  display: flex;
  align-items: flex-start;
  gap: var(--md-spacing-3);
  width: 100%;
  padding: var(--md-spacing-3) var(--md-spacing-2);
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
}

.entry__summary:hover {
  background: var(--md-sys-state-hover-surface);
}

.entry__headings {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
  min-width: 0;
}

.entry__title {
  overflow-wrap: anywhere;
  font-weight: var(--md-sys-typescale-weight-medium);
}

.entry__byline {
  display: flex;
  flex-wrap: wrap;
  gap: 0 var(--md-spacing-3);
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.entry__detail {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-4);
  padding-block: var(--md-spacing-1) var(--md-spacing-5);
  /* Under the title rather than under the glyph beside it. */
  padding-inline: calc(var(--md-spacing-2) + 18px + var(--md-spacing-3)) var(--md-spacing-2);
  font-size: var(--md-sys-typescale-body-medium-size);
}

/* The indent is room a phone does not have. */
@media (max-width: 40rem) {
  .entry__detail {
    padding-inline: var(--md-spacing-2);
  }
}

.entry__abstract,
.entry__note {
  margin: 0;
  max-width: 65ch;
}

.entry__fields {
  display: grid;
  grid-template-columns: minmax(6rem, max-content) minmax(0, 1fr);
  gap: var(--md-spacing-1) var(--md-spacing-4);
  margin: 0;
}

.entry__fields dt,
.entry__label {
  margin: 0;
  color: var(--md-sys-color-on-surface-variant);
}

.entry__fields dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.entry__rights {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-spacing-2);
  margin: 0;
}

.entry__section {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-2);
}

.entry__heading {
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-title-small-size);
  line-height: 1.4;
  font-weight: var(--md-sys-typescale-weight-medium);
}

.entry__files {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.entry__files li {
  overflow-wrap: anywhere;
}

.entry__download {
  margin-inline-start: var(--md-spacing-3);
}
</style>
