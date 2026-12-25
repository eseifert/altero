<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import AppButton from '@/components/AppButton.vue'

/*
 * A question asked where the action was taken, and the two answers to it.
 *
 * Every confirmation outside a dialog is one of these: the question, what
 * goes wrong if anything does, and then Cancel before the button that goes
 * ahead, which is named for what it does.
 */

const { t } = useI18n()

defineProps<{
  /** What the button that goes ahead says: the action, never "OK". */
  action?: string
  /** Takes something away, so the button that does it is red. */
  danger?: boolean
  busy?: boolean
  error?: string | null
}>()

const emit = defineEmits<{ confirm: []; cancel: [] }>()
</script>

<template>
  <div class="confirm" :class="{ 'confirm--danger': danger }">
    <div class="confirm__question"><slot /></div>
    <p v-if="error" class="confirm__error" role="alert">{{ error }}</p>
    <div class="confirm__actions">
      <AppButton data-cancel variant="text" :disabled="busy" @click="emit('cancel')">
        <slot name="cancel">{{ t('Cancel') }}</slot>
      </AppButton>
      <AppButton data-confirm :danger="danger" :loading="busy" @click="emit('confirm')">
        <slot name="action">{{ action }}</slot>
      </AppButton>
    </div>
  </div>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: var(--md-spacing-2) var(--md-spacing-4);
  margin: 0;
  padding: var(--md-spacing-3) var(--md-spacing-4);
  border-radius: var(--md-sys-shape-corner-small);
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.confirm--danger {
  background: var(--md-sys-color-error-container);
  color: var(--md-sys-color-on-error-container);
}

.confirm__question {
  flex: 1 1 14rem;
  min-width: 0;
  overflow-wrap: anywhere;
}

.confirm__question :deep(p),
.confirm__question :deep(ul) {
  margin-block: 0 var(--md-spacing-1);
}

.confirm__question :deep(ul) {
  padding-inline-start: var(--md-spacing-4);
}

.confirm__error {
  flex-basis: 100%;
  margin: 0;
  font-weight: var(--md-sys-typescale-weight-medium);
}

.confirm__actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--md-spacing-2);
}

/* Cancel is on a fill here, so it takes the fill's own text color. */
.confirm__actions :deep(.app-button--text) {
  color: inherit;
}
</style>
