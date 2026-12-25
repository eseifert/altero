import { i18n } from '@/i18n'
import { useToastStore } from '@/stores/toasts'

/**
 * Says that an edit was not saved, once the pane it was made in is gone.
 *
 * While its pane is there, a refused edit is shown beside what was typed. One
 * that is refused afterwards has no place of its own on the page, and saying
 * nothing would leave the reader believing it was saved. ``conflict`` is
 * whether that was because somebody else had changed the same thing.
 */
export function sayNotSaved(conflict: boolean): void {
  const { t } = i18n.global
  useToastStore().show(
    conflict
      ? `${t('Not saved.')} ${t('Changed elsewhere while you were editing.')}`
      : t('Not saved.'),
  )
}
