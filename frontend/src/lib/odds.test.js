import { describe, expect, it } from 'vitest'
import { HASH_TEXT, MAX_TEXT, bookmarklet, isBookmakerUrl, readHash, readMessage } from './odds.js'

describe('odds bookmark', () => {
  it('knows the bookmakers and nothing else', () => {
    expect(isBookmakerUrl('https://www.stoiximan.gr/apodoseis/x/1/')).toBe(true)
    expect(isBookmakerUrl('https://superbet.gr/')).toBe(true)
    expect(isBookmakerUrl('https://www.bet365.com/#/AC/')).toBe(true)
    expect(isBookmakerUrl('https://stoiximan.gr.evil.com/')).toBe(false)
    expect(isBookmakerUrl('https://basketnews.com/')).toBe(false)
    expect(isBookmakerUrl('not a url')).toBe(false)
  })

  it('is a javascript: link that opens our import page', () => {
    const link = bookmarklet('http://localhost:5173')
    expect(link.startsWith('javascript:(function(){')).toBe(true)
    const code = decodeURIComponent(link)
    expect(code).toContain('"http://localhost:5173/odds/import"')
    expect(code).toContain(`slice(0,${MAX_TEXT})`)
    expect(code).toContain(`slice(0,${HASH_TEXT})`)
    expect(code).toContain("JSON.stringify({stoiximan_event:ev})")  // Stoiximan: the page's own data
    // The page's text goes only to our own origin.
    expect(code).toContain('w.postMessage({greenstats:\'odds\',u:u,t:t},"http://localhost:5173")')
  })

  it('takes a posted page only from the bookmaker window that opened it', () => {
    const opener = {}
    const good = { source: opener, origin: 'https://www.stoiximan.gr',
                   data: { greenstats: 'odds', u: 'https://www.stoiximan.gr/apodoseis/a-b/1/', t: 'Άρης 1.85' } }
    expect(readMessage(good, opener)).toEqual({ url: good.data.u, text: 'Άρης 1.85' })
    expect(readMessage({ ...good, source: {} }, opener)).toBeNull()
    expect(readMessage({ ...good, origin: 'https://evil.example' }, opener)).toBeNull()
    expect(readMessage({ ...good, data: { ...good.data, u: 'https://evil.example/' } }, opener)).toBeNull()
    expect(readMessage(good, null)).toBeNull()
  })

  it('reads the fallback address', () => {
    const sent = { u: 'https://superbet.gr/odds/x', t: 'Over 158.5 1.90' }
    expect(readHash('#' + encodeURIComponent(JSON.stringify(sent)))).toEqual({ url: sent.u, text: sent.t })
    expect(readHash('#' + encodeURIComponent(JSON.stringify({ ...sent, u: 'https://evil.example' })))).toBeNull()
    expect(readHash('#nonsense')).toBeNull()
    expect(readHash('')).toBeNull()
  })
})
