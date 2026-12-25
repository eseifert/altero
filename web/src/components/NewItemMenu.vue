<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import AppMenu, { type MenuEntry } from '@/components/AppMenu.vue'
import { itemTypeLabel, regularItemTypes } from '@/items/labels'
import { newItemMenu, recentTypes, rememberType } from '@/items/newitemtypes'
import { useLocaleStore } from '@/stores/locale'

/*
 * The item list's *New Item* button and the menu of types under it.
 *
 * The desktop's menu: the five types used last, then every type, each part in
 * alphabetical order of the names the schema gives them. Choosing one says
 * which type to make; the view makes it.
 */

const { t } = useI18n()
const locale = useLocaleStore()

const props = defineProps<{ disabled?: boolean }>()

const emit = defineEmits<{ create: [itemType: string] }>()

const recent = ref<string[]>([])

const entries = computed<MenuEntry[]>(() => {
  const menu = newItemMenu(regularItemTypes(), recent.value, itemTypeLabel, locale.formatting)
  const entry = (part: string) => (name: string, index: number): MenuEntry => ({
    id: `${part}:${name}`,
    kind: 'action',
    label: itemTypeLabel(name),
    separated: part === 'all' && index === 0,
  })
  return [...menu.primary.map(entry('recent')), ...menu.all.map(entry('all'))]
})

function choose(id: string): void {
  const itemType = id.slice(id.indexOf(':') + 1)
  rememberType(itemType)
  emit('create', itemType)
}
</script>

<template>
  <AppMenu
    class="new-item"
    plain
    :label="t('New Item')"
    icon="plus"
    :entries="entries"
    :disabled="props.disabled"
    @open="recent = recentTypes()"
    @choose="choose"
  />
</template>
