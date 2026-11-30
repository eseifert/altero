import { describe, expect, it } from 'vitest'

import { externalHref, fieldHref } from './links'

describe('externalHref', () => {
  it.each(['https://example.org/a?b=c', 'http://example.org/', 'mailto:ada@example.org'])(
    'links to %s',
    (address) => {
      expect(externalHref(address)).toBe(new URL(address).href)
    },
  )

  it.each(['javascript:alert(1)', ' JavaScript:alert(1)', 'data:text/html,x', 'vbscript:x', 'relative/path', '', null])(
    'does not link to %s',
    (address) => {
      expect(externalHref(address)).toBeUndefined()
    },
  )
})

describe('fieldHref', () => {
  it('resolves a DOI at doi.org', () => {
    expect(fieldHref('DOI', '10.1000/xyz')).toBe('https://doi.org/10.1000/xyz')
  })

  it('checks a URL', () => {
    expect(fieldHref('url', 'javascript:alert(1)')).toBeUndefined()
  })
})
