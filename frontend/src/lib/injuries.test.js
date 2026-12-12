import { describe, expect, it, vi } from 'vitest'
import { BASKETNEWS, REPORT_URLS, bookmarklet, readImport, reportUrl } from './injuries.js'

/** Run the bookmark's code as a browser would, on a fake page. */
function runBookmark(href, { hostname, selection = '', article = null, body = 'page text' }) {
  const code = decodeURIComponent(href.slice('javascript:'.length))
  const open = vi.fn()
  const alert = vi.fn()
  const document = {
    querySelector: (tag) => (tag === 'article' && article !== null ? { innerText: article } : null),
    body: { innerText: body },
  }
  const location = { hostname, href: `https://${hostname}/news-1.html` }
  new Function('location', 'document', 'getSelection', 'window', 'alert', code)(
    location, document, () => selection, { open }, alert)
  return { open, alert }
}

describe('the Send to GreenStats bookmark', () => {
  const href = bookmarklet('http://localhost:5173')

  it('sends the article text and address to the import page, in the #fragment', () => {
    const { open, alert } = runBookmark(href, { hostname: 'basketnews.com', article: 'Olympiacos\nVezenkov - out' })
    expect(alert).not.toHaveBeenCalled()
    const [url, target] = open.mock.calls[0]
    expect(target).toBe('_blank')
    expect(url.startsWith('http://localhost:5173/injuries/import#')).toBe(true)
    expect(readImport(url.slice(url.indexOf('#')))).toEqual({
      url: 'https://basketnews.com/news-1.html', text: 'Olympiacos\nVezenkov - out' })
  })

  it('prefers a selection, and works on www.basketnews.com', () => {
    const selection = 'Panathinaikos\nKendrick Nunn (ankle) - doubtful'
    const { open } = runBookmark(href, { hostname: 'www.basketnews.com', selection, article: 'whole article' })
    const url = open.mock.calls[0][0]
    expect(readImport(url.slice(url.indexOf('#'))).text).toBe(selection)
  })

  it('refuses other sites', () => {
    const { open, alert } = runBookmark(href, { hostname: 'basketnews.com.evil.example' })
    expect(open).not.toHaveBeenCalled()
    expect(alert).toHaveBeenCalledOnce()
  })
})

describe('reading what the bookmark sent', () => {
  it('ignores anything else', () => {
    expect(readImport('')).toBeNull()
    expect(readImport('#not-json')).toBeNull()
    expect(readImport(`#${encodeURIComponent(JSON.stringify({ u: 'x', t: '  ' }))}`)).toBeNull()
  })

  it('opens the league report, else Basketnews', () => {
    expect(reportUrl('euroleague')).toBe(REPORT_URLS.euroleague)
    expect(reportUrl('eurocup')).toBe(BASKETNEWS)
  })
})
