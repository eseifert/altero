<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import AppIcon from '@/components/AppIcon.vue'
import AppMenu from '@/components/AppMenu.vue'
import Collapse from '@/components/Collapse.vue'
import SidebarIcon from '@/components/SidebarIcon.vue'
import { useMedia } from '@/layout'
import type { CollectionNode } from '@/stores/library'

const { t } = useI18n()

/**
 * One level of the collection tree, recursing into itself.
 *
 * Expansion is local state rather than something the store holds: which
 * branches a person has opened is a property of this view, and moving it into
 * the store would mean rebuilding it every time the library reloads.
 */
const props = defineProps<{
  nodes: CollectionNode[]
  selected: string | null
  depth?: number
  /** Whether to offer the controls that change the tree. Off for a library
   *  this account may only read, which the server decides. */
  editable?: boolean
  /** Whether something is being carried, and could be dropped on a row here. */
  carrying?: boolean
  /** The row a carry is over, as the view names it, so one row lights up. */
  over?: string | null
  /** A destination whose drop has finished saving. */
  confirmed?: string | null
}>()

const emit = defineEmits<{
  select: [key: string]
  add: [node: CollectionNode]
  settings: [node: CollectionNode]
  /** `Delete` on a row, which asks the same question the dialog's Delete does. */
  remove: [node: CollectionNode]
  /** A press that may become a carry. The view decides whether it does. */
  carry: [held: { node: CollectionNode; event: PointerEvent }]
}>()

/** How the view names this row while something is being dragged over it. */
function target(node: CollectionNode): string {
  return `collection:${node.key}`
}

/** Nothing to point with, so nothing to reveal: the errands go in a menu. */
const touch = useMedia('(hover: none)')

const expanded = ref<Set<string>>(new Set())

/** Whether ``node`` or anything under it is ``key``. */
function holds(node: CollectionNode, key: string): boolean {
  return node.key === key || node.children.some((child) => holds(child, key))
}

/*
 * Open the branch the selection is in.
 *
 * A collection can be selected by something other than a click on its row --
 * making one inside a collapsed parent selects it, and so would a link into the
 * tree -- and a selection nobody can see is worse than no selection at all.
 * Each level opens only its own node; the level below mounts with the selection
 * already set and does the same, so the chain unfolds one step at a time.
 *
 * It stays a normal expansion, so it can be collapsed again afterwards.
 */
watch(
  () => props.selected,
  (key) => {
    if (!key) return
    const containing = props.nodes.filter((node) => node.children.length && holds(node, key))
    if (containing.length) {
      expanded.value = new Set([...expanded.value, ...containing.map((node) => node.key)])
    }
  },
  { immediate: true },
)

function toggle(key: string): void {
  const next = new Set(expanded.value)
  if (next.has(key)) {
    next.delete(key)
  } else {
    next.add(key)
  }
  expanded.value = next
}
</script>

<template>
  <ul class="tree">
    <li v-for="node in nodes" :key="node.key">
      <!--
        Dropping an item here files it in this collection: adding rather than
        moving, which is Zotero's rule, unless Shift is held. Dropping a
        collection here puts that collection inside this one.
      -->
      <div
        class="tree__row"
        :class="{ 'tree__row--over': carrying && over === target(node), 'drop-confirmed': confirmed === target(node) }"
        :style="{ paddingInlineStart: `${(depth ?? 0) * 0.9 + 0.15}rem` }"
        :data-drop="target(node)"
      >
        <button
          v-if="node.children.length"
          class="tree__twisty"
          type="button"
          :aria-label="expanded.has(node.key) ? t('Collapse') : t('Expand')"
          :aria-expanded="expanded.has(node.key)"
          @click="toggle(node.key)"
        >
          <AppIcon
            name="chevron-right"
            :size="18"
            :class="['tree__chevron', { 'tree__chevron--open': expanded.has(node.key) }]"
          />
        </button>
        <span v-else class="tree__twisty tree__twisty--empty" aria-hidden="true"></span>

        <button
          type="button"
          :class="['tree__name', { 'tree__name--selected': selected === node.key }]"
          :aria-current="selected === node.key ? 'true' : undefined"
          @click="emit('select', node.key)"
          @keydown.delete.prevent="editable && emit('remove', node)"
          @pointerdown="emit('carry', { node, event: $event })"
        >
          <SidebarIcon name="collection" />
          <span class="tree__label" dir="auto">{{ node.data.name }}</span>
          <span
            v-if="node.meta.numItems"
            class="tree__count count-badge"
            :aria-label="t('{count} item | {count} items', node.meta.numItems)"
          >{{ node.meta.numItems }}</span>
        </button>

        <!--
          Two controls, and the pencil is the one that leads everywhere else:
          renaming, moving and deleting are all this collection's settings, and
          a row has room for a pair of icons rather than a menu of them. The
          plus is beside it because it makes a *different* collection, which is
          not a setting of this one.

          Kept in the document rather than shown on hover alone: a control that
          exists only under a pointer is a control a keyboard cannot reach.
          What hovering and focusing change is whether they are drawn, not
          whether they are there.
        -->
        <AppMenu
          v-if="editable && touch"
          class="tree__menu"
          :label="node.data.name"
          :button-label="t('Settings for “{name}”', { name: node.data.name })"
          icon="more"
          :icon-size="20"
          plain
          :entries="[
            { id: 'add', label: t('New collection'), kind: 'action', icon: 'plus' },
            { id: 'settings', label: t('Collection settings'), kind: 'action', icon: 'edit' },
          ]"
          @choose="$event === 'add' ? emit('add', node) : emit('settings', node)"
        />
        <span v-else-if="editable" class="tree__actions">
          <button
            class="tree__action"
            type="button"
            :aria-label="t('New subcollection inside “{name}”', { name: node.data.name })"
            :title="t('New subcollection inside “{name}”', { name: node.data.name })"
            @click="emit('add', node)"
          >
            <AppIcon name="plus" :size="18" />
          </button>
          <button
            class="tree__action"
            type="button"
            :aria-label="t('Settings for “{name}”', { name: node.data.name })"
            :title="t('Settings for “{name}”', { name: node.data.name })"
            @click="emit('settings', node)"
          >
            <AppIcon name="edit" :size="18" />
          </button>
        </span>
      </div>

      <Collapse>
        <CollectionTree
          v-if="node.children.length && expanded.has(node.key)"
          :nodes="node.children"
          :selected="selected"
          :depth="(depth ?? 0) + 1"
          :editable="editable"
          :carrying="carrying"
          :over="over"
          :confirmed="confirmed"
          @select="emit('select', $event)"
          @add="emit('add', $event)"
          @settings="emit('settings', $event)"
          @remove="emit('remove', $event)"
          @carry="emit('carry', $event)"
        />
      </Collapse>
    </li>
  </ul>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.tree {
  margin: 0;
  padding: 0;
  list-style: none;
}

.tree__row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 0.15rem;
  border-radius: var(--md-sys-shape-corner-small);
}

/* An outline rather than a fill, so a row being dragged over does not look
   like the row that is selected. */
.tree__row--over {
  outline: 2px solid var(--md-sys-color-primary);
  outline-offset: -1px;
}

.tree__twisty {
  display: grid;
  place-items: center;
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: var(--md-sys-color-on-surface-variant);
  cursor: pointer;
}

.tree__twisty--empty {
  cursor: default;
}

.tree__chevron {
  transition: transform 120ms ease;
}

.tree__chevron--open {
  --icon-angle: 90deg;
}

.tree__name {
  display: flex;
  flex: 1;
  align-items: center;
  gap: var(--md-spacing-2);
  min-width: 0;
  padding: 0.3rem 0.4rem;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: inherit;
  font: inherit;
  text-align: start;
  cursor: pointer;
}

.tree__name:hover {
  background: var(--md-sys-state-hover-surface);
}

.tree__name--selected {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

.tree__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree__count {
  margin-inline-start: auto;
}

/* Over the end of the row rather than beside it: held open in every row, the
   room for them is room the names do not have. In the document all along, so
   that a keyboard reaches them. */
.tree__actions {
  position: absolute;
  inset-inline-end: 0.25rem;
  display: flex;
  gap: 0.1rem;
  opacity: 0;
  transition: opacity 120ms ease;
}

.tree__row:hover .tree__actions,
.tree__row:focus-within .tree__actions {
  opacity: 1;
}

/* The count steps aside for them, and the name stops short of them. */
.tree__row:hover .tree__name:not(:last-child),
.tree__row:focus-within .tree__name:not(:last-child) {
  padding-inline-end: 3.6rem;
}

.tree__row:hover .tree__name:not(:last-child) .tree__count,
.tree__row:focus-within .tree__name:not(:last-child) .tree__count {
  visibility: hidden;
}

.tree__action {
  display: grid;
  place-items: center;
  /* 24 CSS pixels square: the smallest target WCAG 2.2 accepts (2.5.8). */
  width: 1.5rem;
  height: 1.5rem;
  padding: 0;
  border: none;
  border-radius: var(--md-sys-shape-corner-small);
  background: none;
  color: var(--md-sys-color-on-surface-variant);
  cursor: pointer;
}

.tree__action:hover {
  background: var(--md-sys-state-hover-surface);
  color: var(--md-sys-color-on-surface);
}

@media (hover: none) {
  .tree__row:hover .tree__name:not(:last-child),
  .tree__row:focus-within .tree__name:not(:last-child) {
    padding-inline-end: 0.4rem;
  }

  .tree__row:hover .tree__name:not(:last-child) .tree__count,
  .tree__row:focus-within .tree__name:not(:last-child) .tree__count {
    visibility: visible;
  }
}

/*
 * A fingertip covers about ten times what a pointer tip does, so the controls
 * grow to something it can hit and the rows grow to something it can aim at.
 * The icons inside them do not: this is about the area that answers, not about
 * making the sidebar shout.
 */
@media (pointer: coarse) {
  .tree__action,
  .tree__twisty {
    width: 2.25rem;
    height: 2.25rem;
  }

  .tree__name {
    padding: 0.55rem 0.4rem;
  }
}

/* A press held on a row is a carry, and a browser's own answer to a held
   press -- select the word, offer to copy the link -- would land on top of it. */
.tree__name {
  user-select: none;
  -webkit-touch-callout: none;
}
</style>
