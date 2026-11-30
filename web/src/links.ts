/**
 * Where a link drawn from an item's own data may point.
 *
 * An item's URL is whatever a client wrote, and Vue binds `href` as given: a
 * `javascript:` address in a group item, or in one shown on a public profile or
 * a shared collection, ran on this origin for whoever followed it. Only
 * absolute web and mail addresses are links; anything else stays text.
 */

const SCHEMES = new Set(['http:', 'https:', 'mailto:'])

/** The address to link to, or `undefined`, which leaves the `href` out. */
export function externalHref(text: unknown): string | undefined {
  if (typeof text !== 'string') return undefined
  try {
    const url = new URL(text.trim())
    return SCHEMES.has(url.protocol) ? url.href : undefined
  } catch {
    return undefined
  }
}

/** The link for an item field: a DOI resolves at doi.org, a URL is checked. */
export function fieldHref(name: string, value: string): string | undefined {
  return name === 'DOI' ? externalHref(`https://doi.org/${value}`) : externalHref(value)
}
