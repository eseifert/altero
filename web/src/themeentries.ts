import type { MenuEntry } from '@/components/AppMenu.vue'
import type { ThemePreference } from '@/stores/theme'

/**
 * The three color themes, as entries of a menu.
 *
 * In a file of its own because two menus offer them: the account's, and the
 * one a visitor without an account gets in its place.
 */

const PREFERENCES: readonly ThemePreference[] = ['light', 'dark', 'system']

type Translate = (key: string, named?: Record<string, unknown>) => string

export function themeEntries(t: Translate, preference: ThemePreference): MenuEntry[] {
  const labels: Record<ThemePreference, string> = {
    light: t('Light'),
    dark: t('Dark'),
    system: t('System'),
  }
  return PREFERENCES.map((value) => ({
    id: `theme:${value}`,
    kind: 'radio',
    label: labels[value],
    checked: preference === value,
    icon: `theme-${value}`,
  }))
}

/** The theme an entry stands for, or null for an entry of another kind. */
export function themeOf(id: string): ThemePreference | null {
  return PREFERENCES.find((value) => id === `theme:${value}`) ?? null
}
