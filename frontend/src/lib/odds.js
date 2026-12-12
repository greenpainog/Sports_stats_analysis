// The "Odds to GreenStats" bookmark. Stoiximan and bet365 block scripts, so the app never fetches a
// bookmaker: the user opens a game's page in their own browser and clicks this bookmark. It opens
// the app's /odds/import page and hands it the page's text with postMessage (a game page is too long
// for an address); when the bookmaker's site cuts the link between the two windows, it falls back to
// a shorter text in the address's #fragment, which browsers never send to any server. The import
// page sends it to POST /odds/page. Odds are kept on the user's PC only.

export const MAX_TEXT = 1000000
export const HASH_TEXT = 150000
export const READY = 'greenstats-odds-ready'
export const BOOKMAKER_HOSTS = ['stoiximan.gr', 'superbet.gr', 'bet365.gr', 'bet365.com']
const HOST_PATTERN = '(^|\\.)(stoiximan\\.gr|superbet\\.gr|bet365\\.gr|bet365\\.com)$'

/** Is this address (or origin) one of the bookmakers' sites? */
export function isBookmakerUrl(url) {
  try {
    return new RegExp(HOST_PATTERN).test(new URL(url).hostname.toLowerCase())
  } catch {
    return false
  }
}

/** The bookmark's address: a javascript: link that sends the open bookmaker page to `origin`. */
export function bookmarklet(origin) {
  const target = JSON.stringify(`${origin}/odds/import`)
  const code = [
    `if(!new RegExp(${JSON.stringify(HOST_PATTERN)}).test(location.hostname)){alert('Open a game page on Stoiximan, Superbet or bet365 first, then click Odds to GreenStats.');return}`,
    // Stoiximan keeps the whole game's markets in window.initial_state: send that, not the visible text.
    "var st=window['initial_state'],ev=st&&st.data&&st.data.event;",
    `var t=ev?JSON.stringify({stoiximan_event:ev}):String(document.body.innerText||'').replace(/[ \\t]+/g,' ').replace(/\\n\\s*\\n+/g,'\\n').slice(0,${MAX_TEXT});`,
    `var h=ev?t:t.slice(0,${HASH_TEXT});`,
    'var u=location.href;',
    `var w=window.open(${target},'_blank');`,
    "if(!w){alert('Allow pop-ups for this site, then click the bookmark again.');return}",
    'var done=false;',
    `function f(e){if(e.source===w&&e.data===${JSON.stringify(READY)}){done=true;removeEventListener('message',f);w.postMessage({greenstats:'odds',u:u,t:t},${JSON.stringify(origin)})}}`,
    "addEventListener('message',f);",
    `setTimeout(function(){if(!done){removeEventListener('message',f);w.location.href=${target}+'#'+encodeURIComponent(JSON.stringify({u:u,t:h}))}},6000)`,
  ].join('')
  return `javascript:(function(){${encodeURIComponent(code)}})()`
}

/** The page the bookmark posted: a message from the bookmaker's window -> { url, text }, or null. */
export function readMessage(event, opener) {
  const data = event?.data
  if (!opener || event.source !== opener || !isBookmakerUrl(event.origin)) return null
  if (data?.greenstats !== 'odds' || typeof data.u !== 'string' || typeof data.t !== 'string') return null
  if (!isBookmakerUrl(data.u) || !data.t.trim()) return null
  return { url: data.u, text: data.t.slice(0, MAX_TEXT) }
}

/** The fallback: '#%7B"u":...,"t":...%7D' -> { url, text }, or null. */
export function readHash(hash) {
  try {
    const data = JSON.parse(decodeURIComponent((hash ?? '').replace(/^#/, '')))
    if (typeof data?.u === 'string' && typeof data?.t === 'string' && data.t.trim() && isBookmakerUrl(data.u)) {
      return { url: data.u, text: data.t.slice(0, MAX_TEXT) }
    }
  } catch {
    // not ours, or cut short
  }
  return null
}
