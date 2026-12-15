/**
 * The token an emailed link carries: a password reset, an address
 * confirmation or a group invitation.
 *
 * Links put it in the fragment, which a browser never sends, so it reaches the
 * server only in a request body and stays out of access logs and proxies. A
 * link mailed before that carried it in the query; it is still read, since
 * the request for this page has logged it already. Either way it is taken out
 * of the address bar, so it is not left in history or carried onwards.
 */
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'

const INVITATION = 'altero.invitation'

export async function takeLinkToken(
  route: RouteLocationNormalizedLoaded,
  router: Router,
): Promise<string> {
  const fromHash = new URLSearchParams(route.hash.replace(/^#/, '')).get('token')
  const fromQuery = typeof route.query.token === 'string' ? route.query.token : null
  if (fromHash === null && fromQuery === null) return ''
  const { token: _token, ...query } = route.query
  await router.replace({ path: route.path, query, hash: '' })
  return fromHash || fromQuery || ''
}

/* An invitation is answered after signing in or registering, which may leave
   the page -- for a directory's sign-in, say -- and come back to it. The token
   waits in this tab rather than in the address it returns to. */

export function rememberInvitation(token: string): void {
  sessionStorage.setItem(INVITATION, token)
}

export function rememberedInvitation(): string | undefined {
  return sessionStorage.getItem(INVITATION) ?? undefined
}

export function forgetInvitation(): void {
  sessionStorage.removeItem(INVITATION)
}
