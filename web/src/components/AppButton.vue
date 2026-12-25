<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'

/**
 * A Material 3 button.
 *
 * Sentence case, never uppercased -- Material 2 shouted its labels and Material
 * 3 does not, and a capitalised string is read out letter by letter by some
 * screen readers.
 *
 * It looks the same whatever carries it out: a button, a link to another page
 * of this interface (`to`), or an address the browser has to follow itself,
 * such as a download or another service's sign-in (`href`).
 *
 * `filled` is the one thing a form is for, `tonal` opens something, `outlined`
 * and `text` are everything beside them. `danger` marks what takes something
 * away, in any of them.
 */
const props = withDefaults(
  defineProps<{
    variant?: 'filled' | 'tonal' | 'outlined' | 'text'
    type?: 'button' | 'submit'
    size?: 'medium' | 'small'
    danger?: boolean
    disabled?: boolean
    /** Shows a spinner and blocks input without changing the button's width. */
    loading?: boolean
    fullWidth?: boolean
    href?: string
    to?: RouteLocationRaw
  }>(),
  {
    variant: 'filled',
    type: 'button',
    size: 'medium',
    danger: false,
    disabled: false,
    loading: false,
    fullWidth: false,
    href: undefined,
    to: undefined,
  },
)

const element = computed(() => (props.to ? RouterLink : props.href !== undefined ? 'a' : 'button'))

/** What only one of the three elements understands. */
const own = computed(() => {
  if (props.to) return { to: props.to }
  if (props.href !== undefined) return { href: props.href }
  return {
    type: props.type,
    disabled: props.disabled || props.loading,
    'aria-busy': props.loading,
  }
})
</script>

<template>
  <component
    :is="element"
    v-bind="own"
    :class="[
      'app-button',
      `app-button--${variant}`,
      {
        'app-button--small': size === 'small',
        'app-button--danger': danger,
        'app-button--block': fullWidth,
      },
    ]"
  >
    <span v-if="loading" class="app-button__spinner" aria-hidden="true" />
    <span class="app-button__label"><slot /></span>
  </component>
</template>

<style scoped>
.app-button {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--md-spacing-2);
  min-height: var(--control-height);
  padding: 0 1.25rem;
  border: none;
  border-radius: var(--md-sys-shape-corner-full);
  font-family: inherit;
  font-size: var(--md-sys-typescale-label-large-size);
  line-height: var(--md-sys-typescale-label-large-line);
  font-weight: var(--md-sys-typescale-weight-medium);
  text-transform: none;
  text-decoration: none;
  cursor: pointer;
  transition:
    background-color var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard),
    box-shadow var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
}

/* The M3 state layer: a wash of the foreground colour over the button. */
.app-button::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background: currentColor;
  opacity: 0;
  transition: opacity var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
  pointer-events: none;
}

.app-button:hover:not(:disabled)::after {
  opacity: var(--md-sys-state-hover-opacity);
}

.app-button:active:not(:disabled)::after,
.app-button[data-touch-pressed]:not(:disabled)::after {
  opacity: var(--md-sys-state-pressed-opacity);
}

.app-button:disabled {
  cursor: not-allowed;
  opacity: 0.38;
}

.app-button--block {
  width: 100%;
}

.app-button--small {
  min-height: var(--control-height-small);
  padding: 0 0.875rem;
}

.app-button--filled {
  background: var(--md-sys-color-primary);
  color: var(--md-sys-color-on-primary);
}

.app-button--tonal {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}

.app-button--outlined {
  background: transparent;
  color: var(--md-sys-color-primary);
  box-shadow: inset 0 0 0 1px var(--md-sys-color-outline);
}

.app-button--text {
  background: transparent;
  color: var(--md-sys-color-primary);
  padding: 0 var(--md-spacing-3);
}

/* What takes something away: red words, and red behind them only where the
   button is the one that does it. */
.app-button--danger {
  color: var(--md-sys-color-error);
}

.app-button--danger.app-button--filled {
  background: var(--md-sys-color-error);
  color: var(--md-sys-color-on-error);
}

.app-button--danger.app-button--tonal {
  background: var(--md-sys-color-error-container);
  color: var(--md-sys-color-on-error-container);
}

.app-button__spinner {
  width: 16px;
  height: 16px;
  border: 2px solid currentColor;
  border-top-color: transparent;
  border-radius: var(--md-sys-shape-corner-full);
  animation: app-button-spin 700ms linear infinite;
}

@keyframes app-button-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
