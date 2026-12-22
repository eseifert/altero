import type { RouteLocationNormalized, Router } from 'vue-router'

import { i18n } from '@/i18n'
import { useToastStore } from '@/stores/toasts'

/**
 * Say so when a page's own code could not be fetched.
 *
 * The router then stays where it is: after signing in that was the sign-in
 * form, with nothing to tell that the sign-in had worked. The offer loads the
 * page asked for from the server, since some browsers remember a failed import
 * and would fail it again without asking.
 */
export function reportUnloadedPages(
  router: Router,
  open: (address: string) => void = (address) => window.location.assign(address),
): void {
  router.onError((_error: unknown, to: RouteLocationNormalized) => {
    useToastStore().show(i18n.global.t('This page could not be loaded.'), {
      label: i18n.global.t('Reload'),
      run: () => open(router.resolve(to.fullPath).href),
    })
  })
}
