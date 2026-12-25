<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import AppIcon from '@/components/AppIcon.vue'
import SidebarIcon from '@/components/SidebarIcon.vue'

/**
 * What the right-hand pane says when more than one row is picked out.
 *
 * Not a detail pane for several items. An item's fields belong to that item,
 * and five items' fields side by side would be five panes in the space of one;
 * what several rows have in common is not what they say but what can be done to
 * them. So this is a count and the errands, in the same words the detail pane
 * uses for one — a reader who has learnt "Move or copy…" on one row should not
 * meet a different phrase for the same thing on three.
 *
 * Fields are edited in the single-item detail pane. Publishing also needs one
 * item: the wizard's questions are about the item in front of it, so a selection
 * has no single set of answers to give it. Writing the rows out as a
 * file is here, and is the one errand that is not a write, so it appears in a
 * library this account may only read.
 */
defineProps<{
  /** How many rows are picked out. */
  count: number
  /** Whether the server would accept a change to every one of these rows. */
  writable: boolean
  /** Whether it would accept taking them out. Narrower than `writable` for a
   *  member who may add to a group library and not remove from it. */
  removable?: boolean
  /** Whether every one of them is already in the trash, which is what decides
   *  between throwing away and deleting for good. */
  trashed: boolean
  /** Whether any of them has a bibliography entry to write out. */
  exportable?: boolean
}>()

const emit = defineEmits<{
  move: []
  trash: []
  restore: []
  remove: []
  export: []
  close: []
}>()

const { t } = useI18n()
</script>

<template>
  <article class="selection">
    <header class="selection__header">
      <h2 class="selection__count">
        {{ t('{count} item selected | {count} items selected', count) }}
      </h2>
      <button
        class="icon-button selection__close"
        type="button"
        :aria-label="t('Clear the selection')"
        :title="t('Clear the selection')"
        @click="emit('close')"
      >
        <AppIcon name="close" :size="22" />
      </button>
    </header>

    <!-- The same errands as a drag, and the same glyphs the detail pane draws
         for one row: three rows picked out do not make trashing them a
         different errand. Writing them out is not a write, so it is offered in
         a library this account may only read. -->
    <div v-if="writable || exportable" class="selection__tools toolbar">
      <template v-if="writable">
        <button
          class="icon-button"
          type="button"
          :aria-label="t('Move or copy…')"
          :title="t('Move or copy…')"
          @click="emit('move')"
        >
          <SidebarIcon name="move" :size="22" />
        </button>
        <!-- Throwing away and deleting for good are both removals, and a
             member of a group who may add and not remove is offered neither.
             Restoring is not a removal and stays. -->
        <button
          v-if="!trashed"
          v-show="removable !== false"
          class="icon-button"
          type="button"
          :aria-label="t('Move to trash')"
          :title="t('Move to trash')"
          @click="emit('trash')"
        >
          <SidebarIcon name="trash" :size="22" />
        </button>
        <template v-else>
          <button
            class="icon-button"
            type="button"
            :aria-label="t('Restore to Library')"
            :title="t('Restore to Library')"
            @click="emit('restore')"
          >
            <SidebarIcon name="restore" :size="22" />
          </button>
          <button
            v-if="removable !== false"
            class="icon-button icon-button--danger"
            type="button"
            :aria-label="t('Delete')"
            :title="t('Delete')"
            @click="emit('remove')"
          >
            <SidebarIcon name="deleteforever" :size="22" />
          </button>
        </template>
      </template>

      <button
        v-if="exportable"
        class="icon-button"
        type="button"
        :aria-label="t('Export…')"
        :title="t('Export…')"
        @click="emit('export')"
      >
        <SidebarIcon name="export" :size="22" />
      </button>
    </div>

  </article>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.selection {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-4);
  padding: var(--md-spacing-4);
  align-items: flex-start;
}

.selection__header {
  display: flex;
  align-items: flex-start;
  gap: var(--md-spacing-3);
  width: 100%;
}

.selection__count {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-size: var(--md-sys-typescale-title-medium-size, 1.05rem);
  line-height: 1.35;
}

/* The close is an icon button standing on its own rather than in the toolbar:
   it dismisses the pane instead of acting on what is in it. */
.selection__close {
  border-radius: var(--md-sys-shape-corner-small);
}

/* Along the bottom of a phone, under the rows being picked out: one line, with
   the way out of it first, as such bars have it. */
@media (max-width: 40rem) {
  .selection {
    flex-direction: row;
    align-items: center;
    gap: var(--md-spacing-2);
    padding: var(--md-spacing-2);
  }

  .selection__header {
    flex: 1;
    align-items: center;
    min-width: 0;
    gap: var(--md-spacing-1);
  }

  .selection__count {
    font-size: var(--md-sys-typescale-body-medium-size);
  }

  .selection__close {
    order: -1;
  }
}

/* The toolbar's own row, plus the wrapping a narrow pane needs. */
.selection__tools {
  flex-wrap: wrap;
}

/* A finger cannot hit a 28-pixel target reliably, and nothing here is revealed
   by hovering, so the controls simply grow where the pointer is coarse. */
@media (pointer: coarse) {
  .selection__close {
    width: 2.5rem;
    height: 2.5rem;
  }

}
</style>
