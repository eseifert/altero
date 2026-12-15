import { request } from '@/api/client'

/**
 * Send the browser to a sign-in service to connect it to this account, or to
 * prove again that whoever is at the browser holds the account.
 *
 * Both act on the signed-in account, so they are started by a request carrying
 * the CSRF token rather than by a link any other site could send the browser
 * on. The server answers with the directory's address; the browser then
 * navigates there, since the directory has to see it and sends it back.
 */
export async function goToDirectory(slug: string, purpose: 'link' | 'reauth', next: string): Promise<void> {
  const { redirect } = await request<{ redirect: string }>(
    `/web/auth/sso/${encodeURIComponent(slug)}/start`,
    { method: 'POST', body: { purpose, next } },
  )
  window.location.assign(redirect)
}
