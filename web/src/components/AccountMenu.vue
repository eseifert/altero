<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import AppMenu, { type MenuEntry } from '@/components/AppMenu.vue'
import { useAuthStore } from '@/stores/auth'
import { useThemeStore } from '@/stores/theme'
import { themeEntries, themeOf } from '@/themeentries'

/**
 * Everything that is about whoever is signed in rather than about a library:
 * the pages it leads to, the color theme, and the way out.
 *
 * One menu rather than a row of glyphs, because each of these is wanted now
 * and then and the row was on screen all the time.
 */
const emit = defineEmits<{ signOut: [] }>()

const { t } = useI18n()
const auth = useAuthStore()
const theme = useThemeStore()

const entries = computed<MenuEntry[]>(() => {
  const name = auth.user?.displayName || auth.user?.username
  const themes = themeEntries(t, theme.preference).map((entry) => ({
    ...entry,
    // "Dark" under a heading a screen reader does not reach says too little.
    name: t('Color theme: {name}', { name: entry.label }),
  }))
  return [
    {
      id: 'groups',
      kind: 'link',
      label: t('Groups'),
      sidebarIcon: 'group',
      to: { name: 'groups' },
      heading: name,
    },
    { id: 'settings', kind: 'link', label: t('Settings'), icon: 'settings', to: { name: 'settings' } },
    /* Only for an account that administers the instance, which is usually
       nobody on a personal server. The server refuses those screens to
       everybody else regardless; this keeps a door nobody may open out of
       everybody's way. */
    ...(auth.user?.administrator
      ? [{
          id: 'admin',
          kind: 'link' as const,
          label: t('Administration'),
          sidebarIcon: 'server',
          to: { name: 'admin' },
        }]
      : []),
    { ...themes[0], separated: true, heading: t('Color theme') },
    ...themes.slice(1),
    { id: 'sign-out', kind: 'action', label: t('Sign out'), separated: true, icon: 'sign-out' },
  ]
})

function choose(id: string): void {
  const preference = themeOf(id)
  if (preference) theme.setPreference(preference)
  else if (id === 'sign-out') emit('signOut')
}
</script>

<template>
  <AppMenu
    class="account-menu"
    plain
    :label="t('Account')"
    sidebar-icon="account"
    :icon-size="24"
    :entries="entries"
    @choose="choose"
  />
</template>
