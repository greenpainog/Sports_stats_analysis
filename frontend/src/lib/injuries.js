// The "Send to GreenStats" bookmark. Basketnews blocks scripts (Cloudflare), so the app never
// fetches it: the user opens the injury report in their own browser and clicks this bookmark.
// It takes the article's text (or the selected text) and opens the app's /injuries/import page
// with it in the address's #fragment, which browsers never send to any server. That page
// sends it to POST /injuries. Handing over through an opened page (not a request from
// basketnews.com to our API) keeps the browser's cross-site and local-network rules happy.

/** The report's article per league (the Euroleague's is one page Basketnews keeps updating). */
export const REPORT_URLS = {
  euroleague: 'https://basketnews.com/news-212393-euroleague-injury-report-updated.html',
}
export const BASKETNEWS = 'https://basketnews.com/'
export const MAX_TEXT = 50000

// localStorage keys: what the Update button was clicked for, and the last import's result
// (the preview tab listens for it and reloads).
export const CONTEXT_KEY = 'greenstats.injuryImport'
export const RESULT_KEY = 'greenstats.injuryResult'

/** The bookmark's address: a javascript: link that sends the open Basketnews article to `origin`. */
export function bookmarklet(origin) {
  const target = JSON.stringify(`${origin}/injuries/import`)
  const code = [
    "if(!/(^|\.)basketnews\.com$/.test(location.hostname)){alert('Open a Basketnews injury report first, then click Send to GreenStats.');return}",
    "var s=String(getSelection()||'').trim();",
    "var a=document.querySelector('article')||document.querySelector('main')||document.body;",
    `var t=(s.length>40?s:a.innerText).slice(0,${MAX_TEXT});`,
    `window.open(${target}+'#'+encodeURIComponent(JSON.stringify({u:location.href,t:t})),'_blank')`,
  ].join('')
  return `javascript:(function(){${encodeURIComponent(code)}})()`
}

/** What the bookmark handed over: '#%7B"u":...,"t":...%7D' -> { url, text }, or null. */
export function readImport(hash) {
  try {
    const data = JSON.parse(decodeURIComponent((hash ?? '').replace(/^#/, '')))
    if (typeof data?.u === 'string' && typeof data?.t === 'string' && data.t.trim()) {
      return { url: data.u, text: data.t.slice(0, MAX_TEXT) }
    }
  } catch {
    // not ours, or cut short
  }
  return null
}

/** Where the Update button sends the user for a league: its report, else Basketnews's front page. */
export function reportUrl(competition) {
  return REPORT_URLS[competition] ?? BASKETNEWS
}

// Each EuroLeague team's table on the report has an anchor ('#panathinaikos'). A word of our
// team name (lower case) -> the anchor; read from the report page on 2026-12-12. Basketnews's
// names can differ from ours (Fenerbahce Beko, Barça), so match on the word, not the whole name.
const TEAM_ANCHORS = [
  ['efes', 'anadolu-efes-istanbul'], ['olimpia', 'armani-olimpia-milan'], ['barcelona', 'barça'],
  ['besiktas', 'besiktas-istanbul'], ['zvezda', 'crvena-zvezda-meridianbet'], ['dubai', 'dubai-basketball'],
  ['bayern', 'fc-bayern-munich'], ['fenerbahce', 'fenerbahce-beko-istanbul'], ['hapoel', 'hapoel-ibi-tel-aviv'],
  ['baskonia', 'kosner-baskonia'], ['asvel', 'ldlc-asvel-villeurbanne'], ['maccabi', 'maccabi-rapyd-tel-aviv'],
  ['olympiacos', 'olympiacos'], ['panathinaikos', 'panathinaikos'], ['paris', 'paris-basketball'],
  ['partizan', 'partizan-mozzart-bet'], ['real madrid', 'real-madrid'], ['valencia', 'valencia-basket'],
  ['virtus', 'virtus-bologna'], ['zalgiris', 'zalgiris-kaunas'],
]

/** One team's part of its league's Basketnews report ('...html#panathinaikos'); null if unknown. */
export function teamReportUrl(competition, teamName) {
  const report = REPORT_URLS[competition]
  if (!report) return null
  const name = (teamName ?? '').toLowerCase()
  const found = TEAM_ANCHORS.find(([word]) => name.includes(word))
  return found ? `${report}#${encodeURIComponent(found[1])}` : report
}

/** The popup's size and place: one team's table, centred on the current window. */
export const POPUP = { width: 720, height: 760 }
export function popupFeatures(win) {
  const left = Math.max(0, Math.round(win.screenX + (win.outerWidth - POPUP.width) / 2))
  const top = Math.max(0, Math.round(win.screenY + (win.outerHeight - POPUP.height) / 2))
  return `popup,width=${POPUP.width},height=${POPUP.height},left=${left},top=${top}`
}
