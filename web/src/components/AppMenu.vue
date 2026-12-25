<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import SidebarIcon from '@/components/SidebarIcon.vue'

/*
 * A button and the list that opens under it: the one menu there is here.
 *
 * Each entry says what it is: an action, a page to go to, one of a set (a
 * radio) or something that combines (a check), so a screen reader announces
 * the state that a mark shows. The keys are a menu's: up and down, Home and
 * End, Escape back to the button, and Tab on past it. Left and right are kept
 * from a toolbar around it, which would otherwise move on to the next button
 * with the menu still open.
 *
 * A key press opens it on the entry in force; a pointer leaves the focus on
 * the button, so that no entry is lit before one has been pointed at.
 */

export interface MenuEntry {
  id: string
  label: string
  /** `radio` for one of a set, `check` for one that combines. */
  kind: 'action' | 'link' | 'radio' | 'check'
  checked?: boolean
  /** Where a `link` goes. */
  to?: RouteLocationRaw
  /** What a screen reader hears, where the words alone lean on the heading. */
  name?: string
  /** A glyph before the label, from the controls or from the sidebar. */
  icon?: string
  sidebarIcon?: string
  /** A color swatch before the label. */
  swatch?: string
  /** Starts a new group, with a rule above it. */
  separated?: boolean
  /** Words over the group this entry starts. */
  heading?: string
  /** Takes something away. */
  danger?: boolean
  disabled?: boolean
  /** Drawn in the style it applies, as the desktop's Format menu draws it. */
  sample?: string
}

const props = defineProps<{
  label: string
  entries: MenuEntry[]
  /** The button's own name, where it says more than the list's. */
  buttonLabel?: string
  icon?: string
  sidebarIcon?: string
  disabled?: boolean
  /** The color bar under a color button's glyph. */
  bar?: string | null
  /** Words on the button in place of the glyph, as the floating bar shows the
   *  block the cursor is in. The button's name then carries them too. */
  text?: string
  /** The glyph's size, where the button sits among smaller ones. */
  iconSize?: number
  /** No chevron, for a glyph that already says that a menu opens. */
  plain?: boolean
}>()

const emit = defineEmits<{ choose: [id: string]; open: [] }>()

const open = ref(false)
/** Where the list is drawn, worked out from the button when it opens. */
const place = ref<Record<string, string>>({})
const root = ref<HTMLElement | null>(null)
const list = ref<HTMLElement | null>(null)
const button = ref<HTMLButtonElement | null>(null)
let anchor: DOMRect | null = null

/** One column of marks for the whole list, or none where nothing has one. */
const marked = computed(() =>
  props.entries.some((entry) => entry.kind === 'radio' || entry.kind === 'check'),
)

/*
 * The browser's own popover, where a click on the button is part of it: in the
 * top layer nothing can clip or cover the list, and Android's back button
 * closes it. Without that the same list is drawn fixed to the window.
 */
const native =
  typeof HTMLElement !== 'undefined' &&
  'popover' in HTMLElement.prototype &&
  typeof HTMLElement.prototype.showPopover === 'function' &&
  typeof ToggleEvent !== 'undefined' &&
  'source' in ToggleEvent.prototype

function items(): HTMLElement[] {
  return Array.from(list.value?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])
}

/** Native focus can scroll an ancestor toolbar even though the menu is fixed.
 *  Keep the document still, and reveal the focused entry within the list only. */
function focusItem(item: HTMLElement | undefined): void {
  const menu = list.value
  if (!item || !menu) return
  item.focus({ preventScroll: true })
  const bottom = item.offsetTop + item.offsetHeight
  if (item.offsetTop < menu.scrollTop) menu.scrollTop = item.offsetTop
  else if (bottom > menu.scrollTop + menu.clientHeight) menu.scrollTop = bottom - menu.clientHeight
}

async function toggle(event: MouseEvent): Promise<void> {
  if (open.value) close()
  else await show(event.detail === 0 ? 'current' : null)
}

/** Opens the list, with the focus on one of its entries or on the button. */
async function show(on: 'current' | 'first' | 'last' | null): Promise<void> {
  if (!open.value) {
    emit('open')
    open.value = true
    await nextTick()
    if (!open.value || !list.value || !button.value) return
    if (native && !list.value.matches(':popover-open')) {
      // The source keeps the button in the popover's own light dismissal.
      // TypeScript's DOM declarations predate this option.
      const menu = list.value as HTMLElement & {
        showPopover(options: { source: HTMLElement }): void
      }
      menu.showPopover({ source: button.value })
    }
    position()
  }
  const all = items()
  if (on === null) button.value?.focus({ preventScroll: true })
  else if (on === 'last') focusItem(all[all.length - 1])
  else if (on === 'first') focusItem(all[0])
  else focusItem(all.find((item) => item.getAttribute('aria-checked') === 'true') ?? all[0])
}

/*
 * The list is fixed to the window rather than hung under the button, because
 * a toolbar can scroll sideways and so clip whatever hangs out of it. It
 * opens below the button where there is room and above it where there is not
 * -- on a phone the note toolbar sits on the keyboard, at the bottom of the
 * screen.
 */
function position(): void {
  const rect = button.value?.getBoundingClientRect()
  if (!rect) return
  anchor = rect
  const height = window.visualViewport?.height ?? window.innerHeight
  const below = height - rect.bottom
  const above = rect.top
  const style: Record<string, string> = {}
  const wanted = Math.min(320, (list.value?.scrollHeight || 320) + 12)
  if (below >= Math.min(wanted, above)) {
    style.top = `${rect.bottom + 4}px`
    style.maxHeight = `${Math.max(below - 12, 120)}px`
  } else {
    style.bottom = `${window.innerHeight - rect.top + 4}px`
    style.maxHeight = `${Math.max(above - 12, 120)}px`
  }
  const width = list.value?.offsetWidth ?? 0
  const rtl = getComputedStyle(button.value!).direction === 'rtl'
  // The page's width without its scrollbar, which a menu must not run under.
  const across = document.documentElement.clientWidth || window.innerWidth
  /* Hung from the button's far edge when it would not fit from the near one,
     as a menu at the end of a pane opens back towards the page. */
  const fits = rtl ? rect.right - width >= 8 : rect.left + width <= across - 8
  const start = fits === rtl ? rect.right - width : rect.left
  style.left = `${Math.max(8, Math.min(start, across - width - 8))}px`
  place.value = style
  // At once as well: focus could scroll the unpositioned list into view and
  // dismiss it through the document's scroll handler.
  Object.assign(list.value?.style ?? {}, style)
}

/** A scroll that brought the button into view can arrive after the click.
 *  Dismiss only when the button moves, not on that queued notification. */
function scrolled(event: Event): void {
  if (list.value?.contains(event.target as Node)) return
  const rect = button.value?.getBoundingClientRect()
  if (rect && anchor && rect.top === anchor.top && rect.left === anchor.left
      && rect.bottom === anchor.bottom && rect.right === anchor.right) return
  close({ refocus: false })
}

function close({ refocus = true } = {}): void {
  if (!open.value) return
  if (refocus) button.value?.focus({ preventScroll: true })
  if (native && list.value?.matches(':popover-open')) list.value.hidePopover()
  open.value = false
}

function choose(entry: MenuEntry): void {
  close()
  emit('choose', entry.id)
}

/** The browser dismissed it: a press outside, or Android's back button. */
function toggled(event: Event): void {
  // A queued event for a replaced list must not close its successor.
  if (event.currentTarget !== list.value) return
  if ((event as ToggleEvent).newState === 'closed') open.value = false
}

function keydown(event: KeyboardEvent): void {
  const all = items()
  const at = all.indexOf(document.activeElement as HTMLElement)
  const to: Record<string, number> = {
    ArrowDown: (at + 1) % all.length,
    ArrowUp: (at - 1 + all.length) % all.length,
    Home: 0,
    End: all.length - 1,
  }
  if (event.key in to) {
    event.preventDefault()
    focusItem(all[to[event.key]!])
  } else if (event.key === 'Tab') {
    // Native Tab navigation goes on from the button, in either direction.
    close()
  }
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') event.stopPropagation()
}

function escape(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  close()
}

/** Pressed or focused elsewhere, which is where the focus then stays. */
function outside(event: Event): void {
  if (!root.value?.contains(event.target as Node)) close({ refocus: false })
}

function listen(on: boolean): void {
  const change = on ? 'addEventListener' : 'removeEventListener'
  document[change]('pointerdown', outside)
  document[change]('focusin', outside)
  // First, so that Escape closes this and not also what is around it.
  document[change]('keydown', escape as EventListener, true)
  window[change]('scroll', scrolled, true)
  window[change]('resize', resized)
}

function resized(): void {
  close({ refocus: false })
}

// Listened for only while the menu is open: a handler per mounted menu,
// running on every key and every scroll, is a cost for nothing.
watch(open, listen)
onBeforeUnmount(() => listen(false))

defineExpose({ button })
</script>

<template>
  <div ref="root" class="app-menu">
    <button
      ref="button"
      class="icon-button app-menu__button"
      :class="{ 'app-menu__button--plain': plain }"
      type="button"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-label="buttonLabel ?? (text ? `${label}: ${text}` : label)"
      :title="label"
      :disabled="disabled"
      @click="toggle"
      @keydown.down.prevent="show('first')"
      @keydown.up.prevent="show('last')"
    >
      <span v-if="text" class="app-menu__text">{{ text }}</span>
      <span v-else class="app-menu__glyph">
        <SidebarIcon v-if="sidebarIcon" :name="sidebarIcon" :size="iconSize ?? 22" />
        <AppIcon v-else-if="icon" :name="icon" :size="iconSize ?? 22" />
        <span v-if="bar !== undefined" class="app-menu__bar" :style="{ background: bar ?? 'currentColor' }"></span>
      </span>
      <AppIcon v-if="!plain" name="chevron-down" :size="12" />
    </button>
    <ul
      v-if="open"
      ref="list"
      class="menu app-menu__list"
      :style="place"
      role="menu"
      :popover="native ? 'auto' : undefined"
      :aria-label="label"
      @keydown="keydown"
      @toggle="toggled"
    >
      <template v-for="entry in entries" :key="entry.id">
        <li v-if="entry.separated" role="separator" class="app-menu__separator"></li>
        <li v-if="entry.heading" role="none" class="app-menu__heading">
          <span aria-hidden="true" dir="auto">{{ entry.heading }}</span>
        </li>
        <li role="none">
          <component
            :is="entry.kind === 'link' ? RouterLink : 'button'"
            class="menu__item app-menu__item"
            :class="{ 'app-menu__item--danger': entry.danger }"
            :role="entry.kind === 'radio' ? 'menuitemradio' : entry.kind === 'check' ? 'menuitemcheckbox' : 'menuitem'"
            :aria-checked="entry.kind === 'radio' || entry.kind === 'check' ? Boolean(entry.checked) : undefined"
            :aria-label="entry.name"
            tabindex="-1"
            v-bind="entry.kind === 'link' ? { to: entry.to } : { type: 'button', disabled: entry.disabled }"
            @click="choose(entry)"
          >
            <span v-if="marked" class="app-menu__mark" aria-hidden="true">
              <AppIcon v-if="entry.checked" name="check" :size="16" />
            </span>
            <SidebarIcon v-if="entry.sidebarIcon" :name="entry.sidebarIcon" :size="20" />
            <AppIcon v-else-if="entry.icon" class="app-menu__icon" :name="entry.icon" :size="20" />
            <span v-if="entry.swatch" class="app-menu__swatch" :style="{ background: entry.swatch }" aria-hidden="true"></span>
            <span
              class="app-menu__label"
              :class="entry.sample ? `app-menu__sample--${entry.sample}` : undefined"
            >{{ entry.label }}</span>
          </component>
        </li>
      </template>
    </ul>
  </div>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.app-menu {
  position: relative;
  flex: none;
}

/* Wider than a plain icon button by its chevron, which is what says that a
   menu opens rather than something being done at once. */
.app-menu__button {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.05rem;
  width: auto;
  min-width: 2.25rem;
  padding-inline: 0.35rem 0.25rem;
}

.app-menu__button--plain {
  padding-inline: 0.35rem;
}

.app-menu__button[aria-expanded='true'] {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

@media (pointer: coarse) {
  .app-menu__button {
    min-width: 2.5rem;
  }
}

.app-menu__text {
  max-width: 9rem;
  overflow: hidden;
  padding-inline-start: 0.25rem;
  font: inherit;
  font-size: var(--md-sys-typescale-body-medium-size);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-menu__glyph {
  display: grid;
  place-items: center;
}

/* The color last chosen, under the glyph, as every editor draws its color
   buttons; `currentColor` when none has been. */
.app-menu__bar {
  width: 1rem;
  height: 0.2rem;
  margin-block-start: -0.2rem;
  border-radius: 0.1rem;
}

/* `inset` and `margin` take off the browser's own centering of a popover; the
   coordinates are set on the element when it opens. */
.app-menu__list {
  position: fixed;
  inset: auto;
  z-index: 30;
  box-sizing: border-box;
  inline-size: max-content;
  max-inline-size: calc(100vw - 1rem);
  margin: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  color: var(--md-sys-color-on-surface);
}

.app-menu__heading {
  padding: 0.35rem 0.9rem 0.15rem;
  max-inline-size: 18rem;
  overflow: hidden;
  color: var(--md-sys-color-on-surface-variant);
  font-size: var(--md-sys-typescale-body-small-size);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-menu__item {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  text-decoration: none;
  white-space: nowrap;
}

.app-menu__label {
  overflow: hidden;
  text-overflow: ellipsis;
}

.app-menu__item--danger {
  color: var(--md-sys-color-error);
}

.app-menu__item--danger :deep(.sidebar-icon) {
  color: inherit;
}

.app-menu__icon {
  flex: none;
  color: var(--md-sys-color-on-surface-variant);
}

.app-menu__mark {
  display: grid;
  flex: none;
  place-items: center;
  width: 1rem;
}

.app-menu__swatch {
  flex: none;
  width: 0.9rem;
  height: 0.9rem;
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: 50%;
}

.app-menu__separator {
  height: 1px;
  margin-block: 0.25rem;
  background: var(--md-sys-color-outline-variant);
}

.app-menu__sample--h1 { font-size: 1.35em; font-weight: 600; }
.app-menu__sample--h2 { font-size: 1.2em; font-weight: 600; }
.app-menu__sample--h3 { font-size: 1.05em; font-weight: 600; }
.app-menu__sample--code { font-family: ui-monospace, monospace; }
.app-menu__sample--strong { font-weight: 700; }
.app-menu__sample--em { font-style: italic; }
.app-menu__sample--underline { text-decoration: underline; }
.app-menu__sample--strike { text-decoration: line-through; }
</style>
