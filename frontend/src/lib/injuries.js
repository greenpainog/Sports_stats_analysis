// Basketnews's injury reports. The app reads them from the file the injury script saves
// (ingestion/injury_report.py); here: where each league's report and each team's part of it are,
// for the buttons that open them.

/** The report's article per league (the Euroleague's is one page Basketnews keeps updating). */
export const REPORT_URLS = {
  euroleague: 'https://basketnews.com/news-212393-euroleague-injury-report-updated.html',
}
export const BASKETNEWS = 'https://basketnews.com/'
/** Who writes a league's report, as shown after "per". The NBA's comes through PropLine (ingestion/nba_injuries.py). */
export function reportName(competition) {
  return competition === 'nba' ? "the NBA's injury report and ESPN" : 'Basketnews'
}
/** Leagues whose injuries Basketnews lists on each team's own page (their address comes with the stored report). */
export const TEAM_PAGE_LEAGUES = ['greek_league']
/** A league's report, else Basketnews's front page. */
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

/** Counted as out though the report only calls him unsure: no bookmaker has a line on him (the page's own list aside). */
export function unpriced(status, outFrom) {
  return outFrom === 'report' && ['questionable', 'doubtful'].includes(status)
}

export const UNPRICED_TITLE = "The report isn't sure about him, and no bookmaker has a line on him while they price his "
  + 'teammates, so he counts as out.'
