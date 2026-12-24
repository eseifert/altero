import { describe, expect, it } from 'vitest'

import { cleanBibliography, cleanNote } from './sanitize'

describe('cleaning a note', () => {
  it('chooses direction per displayed block while keeping explicit author directions', () => {
    const root = document.createElement('div')
    root.innerHTML = cleanNote('<p>שלום</p><p>English</p><ul dir="rtl"><li>English</li></ul>')
    expect(root.querySelectorAll('p[dir="auto"]')).toHaveLength(2)
    expect(root.querySelector('ul')?.getAttribute('dir')).toBe('rtl')
    expect(root.querySelector('li')?.getAttribute('dir')).toBeNull()
  })

  it.each([
    ['an image handler', '<p>Hi</p><img src="x" onerror="alert(1)">', /onerror/i],
    ['a script', '<p>Hi</p><script>alert(1)</script>', /<script/i],
    ['a javascript: link', '<a href="javascript:alert(1)">go</a>', /javascript:/i],
    ['a script inside SVG', '<svg><script>alert(1)</script></svg>', /<script|<svg/i],
    ['a frame', '<iframe src="https://example.org"></iframe>', /<iframe/i],
    ['a form', '<form action="https://example.org"><input name="password"></form>', /<form|<input/i],
    ['a stylesheet', '<style>body { display: none }</style><p>Hi</p>', /<style/i],
    ['a background image', '<p style="background-image: url(https://example.org/x)">Hi</p>', /url\(/i],
    ['a covering overlay', '<div style="position: fixed; inset: 0">Hi</div>', /position|inset/i],
  ])('drops %s', (_, html, forbidden) => {
    expect(cleanNote(html)).not.toMatch(forbidden)
  })

  it('keeps what the note editor writes', () => {
    const html =
      '<div data-schema-version="9"><h1>Title</h1><p><strong>bold</strong> <em>it</em></p>' +
      '<p><span class="highlight" data-annotation="%7B%7D">quoted</span> ' +
      '<span class="citation" data-citation="%7B%7D">(Doe, 2019)</span></p>' +
      '<p style="text-align: center"><span style="color: #ff2020">red</span></p>' +
      '<ul><li>one</li></ul><table><tbody><tr><td>cell</td></tr></tbody></table></div>'

    const cleaned = cleanNote(html)

    expect(cleaned).toContain('data-schema-version="9"')
    expect(cleaned).toContain('<span class="highlight" data-annotation="%7B%7D">quoted</span>')
    expect(cleaned).toContain('data-citation="%7B%7D"')
    expect(cleaned).toContain('style="text-align: center"')
    expect(cleaned).toContain('style="color: #ff2020"')
    expect(cleaned).toContain('<td dir="auto">cell</td>')
  })

  it("drops a class that would borrow the interface's own", () => {
    expect(cleanNote('<p class="modal highlight">Hi</p>')).toBe('<p class="highlight" dir="auto">Hi</p>')
    expect(cleanNote('<p class="modal">Hi</p>')).toBe('<p dir="auto">Hi</p>')
  })

  it('opens a link elsewhere and tells it nothing', () => {
    const cleaned = cleanNote('<a href="https://example.org">site</a>')

    expect(cleaned).toContain('href="https://example.org"')
    expect(cleaned).toContain('target="_blank"')
    expect(cleaned).toContain('rel="noopener noreferrer"')
  })

  it.each([
    ['an image from this server', '<img src="/web/libraries/1/archive">'],
    ['an image from another', '<img src="https://example.org/pixel.png">'],
    ['an image set', '<img src="data:image/png;base64,AAAA" srcset="/web/libraries/1/archive 2x">'],
    ['a video', '<video src="/web/libraries/1/archive" poster="/web/libraries/1/archive"></video>'],
    ['an audio source', '<audio><source src="/web/libraries/1/archive"></audio>'],
    ['a picture source', '<picture><source srcset="/web/libraries/1/archive"><img alt=""></picture>'],
    ['a table background', '<table background="/web/libraries/1/archive"><tr><td>x</td></tr></table>'],
  ])('fetches nothing for %s', (_, html) => {
    const root = document.createElement('div')
    root.innerHTML = cleanNote(html)
    expect(root.innerHTML).not.toMatch(/\/web\/|example\.org/)
    expect(root.querySelector('video, audio, source, track, [poster], [background], [srcset]')).toBeNull()
  })

  it("drops a data attribute the interface's own handlers look for", () => {
    const cleaned = cleanNote(
      '<p data-drop="trash:">a</p><p data-file-drop="item:ABCD2345">b</p>' +
        '<p data-row="ABCD2345" data-modal-fallback="">c</p>',
    )

    expect(cleaned).not.toMatch(/data-/)
  })

  it('keeps the data attributes Zotero notes carry', () => {
    const html =
      '<div data-schema-version="9" data-citation-items="%5B%5D"><p data-indent="1">x</p>' +
      '<img data-attachment-key="ABCD2345" data-annotation="%7B%7D" alt="">' +
      '<table><tbody><tr><td data-colwidth="100">y</td></tr></tbody></table></div>'

    const cleaned = cleanNote(html)

    for (const attribute of [
      'data-schema-version="9"',
      'data-citation-items="%5B%5D"',
      'data-indent="1"',
      'data-attachment-key="ABCD2345"',
      'data-annotation="%7B%7D"',
      'data-colwidth="100"',
    ]) {
      expect(cleaned).toContain(attribute)
    }
  })

  it('keeps an image pasted into the note', () => {
    const cleaned = cleanNote('<p><img src="data:image/png;base64,AAAA" alt="figure"></p>')

    expect(cleaned).toContain('<img src="data:image/png;base64,AAAA" alt="figure">')
  })

  it('answers an empty string for no note', () => {
    expect(cleanNote(undefined)).toBe('')
    expect(cleanNote('')).toBe('')
  })
})

describe('cleaning a bibliography', () => {
  it('keeps the layout the renderer wrote', () => {
    const html =
      '<div class="csl-bib-body" style="line-height: 1.35; padding-left: 2em; text-indent:-2em;">' +
      '<div class="csl-entry">Doe, J. <i>A study</i>.</div></div>'

    const cleaned = cleanBibliography(html)

    expect(cleaned).toContain('class="csl-bib-body"')
    expect(cleaned).toContain('line-height: 1.35; padding-left: 2em; text-indent: -2em')
    expect(cleaned).toContain('<div class="csl-entry" dir="auto">Doe, J. <i>A study</i>.</div>')
  })

  it('keeps the number of an entry in a column beside it', () => {
    const cleaned = cleanBibliography(
      '<div class="csl-entry" style="clear: left; ">' +
        '<div class="csl-left-margin" style="float: left; padding-right: 0.5em; text-align: right; width: 1em;">[1]</div>' +
        '<div class="csl-right-inline" style="margin: 0 .4em 0 1.5em;">J. Doe</div></div>',
    )

    expect(cleaned).toContain('style="clear: left"')
    expect(cleaned).toContain('style="float: left; padding-right: 0.5em; text-align: right; width: 1em"')
    expect(cleaned).toContain('style="margin: 0 .4em 0 1.5em"')
  })

  it('drops a handler however it got there', () => {
    expect(cleanBibliography('<div class="csl-entry"><img src=x onerror="alert(1)"></div>')).not.toMatch(
      /onerror/i,
    )
  })

  it('fetches nothing for an image', () => {
    expect(cleanBibliography('<div class="csl-entry"><img src="/web/libraries/1/archive"></div>')).not.toContain('/web/')
  })
})
