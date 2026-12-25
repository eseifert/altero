<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import AppMenu from '@/components/AppMenu.vue'
import { useThemeStore } from '@/stores/theme'
import { themeEntries, themeOf } from '@/themeentries'

/**
 * The color theme setting, as one icon that opens a menu.
 *
 * For whoever has no account menu to find it in: the sign-in screens and the
 * public pages. What it shows is the setting itself rather than the theme on
 * screen: with "System" chosen, the monitor glyph says the choice is being
 * deferred, where a sun would claim a decision nobody made.
 */
const { t } = useI18n()
const theme = useThemeStore()

const entries = computed(() => themeEntries(t, theme.preference))
const current = computed(() => entries.value.find((entry) => entry.checked) ?? entries.value[2])

function choose(id: string): void {
  const preference = themeOf(id)
  if (preference) theme.setPreference(preference)
}
</script>

<template>
  <AppMenu
    class="theme-menu"
    plain
    :label="t('Color theme')"
    :button-label="t('Color theme: {name}', { name: current.label })"
    :icon="current.icon"
    :icon-size="24"
    :entries="entries"
    @choose="choose"
  />
</template>
