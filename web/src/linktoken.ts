/**
 * The token a link carries: an emailed password reset, address confirmation
 * or group invitation, or the desktop client's request to be connected.
 *
 * Links put it in the fragment, which a browser never sends, so it reaches the
 * server only in a request body and stays out of access logs and proxies. A
 * link mailed before that carried it in the query; it is still read, since
 * the request for this page has logged it already. Either way it is taken out
 * of the address bar, so it is not left in history or carried onwards.
 */
import { ref } from 'vue'
import type { RouteLocationNormalized, Router } from 'vue-router'

const INVITATION = 'altero.invitation'
const CLIENT_LINK = 'altero.client-link'

function linkToken(route: RouteLocationNormalized): string | null {
  const fromHash = new URLSearchParams(route.hash.replace(/^#/, '')).get('token')
  const fromQuery = typeof route.query.token === 'string' ? route.query.token : null
  if (fromHash === null && fromQuery === null) return null
  return fromHash || fromQuery || ''
}

/**
 * How many links were opened on a page already showing one.
 *
 * A second link pasted into the tab changes only the fragment, so the browser
 * loads nothing and the router keeps the page, which has read its token. The
 * application starts the view afresh whenever this moves.
 */
export const reopenedLinks = ref(0)

export function noteReopenedLink(to: RouteLocationNormalized, from: RouteLocationNormalized): void {
  if (to.meta.link && to.path === from.path && linkToken(to) !== null) reopenedLinks.value += 1
}

export async function takeLinkToken(
  route: RouteLocationNormalized,
  router: Router,
): Promise<string> {
  const token = linkToken(route)
  if (token === null) return ''
  const { token: _token, ...query } = route.query
  await router.replace({ path: route.path, query, hash: '' })
  return token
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

/* The desktop client's request is approved once signed in, and confirming
   who one is may leave the page for a directory and come back to it. Its token
   waits in this tab too, rather than in the address signing in returns to. */

export function rememberClientLink(token: string): void {
  sessionStorage.setItem(CLIENT_LINK, token)
}

export function rememberedClientLink(): string | undefined {
  return sessionStorage.getItem(CLIENT_LINK) ?? undefined
}

export function forgetClientLink(): void {
  sessionStorage.removeItem(CLIENT_LINK)
}

/** Where signing in should return to: the client's request without its
    token, which is set aside in this tab first. */
export function withoutClientLink(to: RouteLocationNormalized): string {
  const token = linkToken(to)
  if (to.name !== 'link-client' || !token) return to.fullPath
  rememberClientLink(token)
  return to.path
}
