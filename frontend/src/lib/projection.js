// The game page's Projections tab: the model's numbers next to a bookmaker's lines.
// Suggestions, not predictions: for every line both sides are shown with the model's chance and
// the bookmaker's, and the side the stats favour is marked, even when it's the underdog.

import { unpriced, UNPRICED_TITLE } from './injuries.js'

export const PERIODS = ['game', 'first_half', 'second_half', 'q1', 'q2', 'q3', 'q4']
export const PERIOD_LABELS = {
  game: 'Game', first_half: '1st half', second_half: '2nd half',
  q1: '1st quarter', q2: '2nd quarter', q3: '3rd quarter', q4: '4th quarter',
}
const KINDS = ['winner', 'handicap', 'total', 'team_total']
const KIND_LABELS = { winner: 'Winner', handicap: 'Handicap', total: 'Total points' }
const SIDES = ['home', 'away', 'over', 'under', 'home_over', 'home_under', 'away_over', 'away_under']

/** The standard normal distribution's P(X <= x) (Abramowitz-Stegun 7.1.26, error under 1e-7). */
export function normalCdf(x) {
  const t = 1 / (1 + 0.3275911 * Math.abs(x) / Math.SQRT2)
  const poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
  const erf = 1 - poly * Math.exp(-(x * x) / 2)
  return x >= 0 ? (1 + erf) / 2 : (1 - erf) / 2
}

/** Each team's chance to win a period, from the projected margin and its spread; null without a spread. */
export function winChance(period) {
  if (!period?.margin_sd) return null
  const home = normalCdf(period.margin / period.margin_sd)
  return { home, away: 1 - home }
}

/** 0.537 -> "54%"; null -> "–". */
export function percent(p) {
  return p == null ? '–' : `${Math.round(p * 100)}%`
}

/** 4.3 -> "+4.3"; -4.3 -> "−4.3" (true minus sign). */
export function signed(x, digits = 1) {
  const text = Math.abs(x).toFixed(digits)
  return x > 0 ? `+${text}` : x < 0 ? `−${text}` : text
}

/** The 80% range of a projected number: mean ± 1.2816 spreads ("137–181"). */
export function range80(mean, sd) {
  if (!sd) return ''
  const z = 1.2816
  return `${Math.round(mean - z * sd)}–${Math.round(mean + z * sd)}`
}

const team = (line) => (line.kind === 'team_total' ? line.side.split('_')[0] : '')

/** Lines of one market share this: the period, the kind and (team totals) the team. */
export function marketKey(line) {
  return `${line.period}|${line.kind}|${team(line)}`
}

/** The two sides of one line share this: handicaps by the home team's line (home -5.5 = away +5.5). */
export function pairKey(line) {
  if (line.kind === 'winner') return marketKey(line)
  const value = line.kind === 'handicap' && line.side === 'away' ? -line.line : line.line
  return `${marketKey(line)}|${value}`
}

function marketTitle(period, kind, side, names) {
  const what = kind === 'team_total' ? `${names[side] ?? side} points` : KIND_LABELS[kind]
  return `${PERIOD_LABELS[period] ?? period} · ${what}`
}

/**
 * A bookmaker's lines grouped into markets, both sides of each line together.
 *
 * names: { home, away } team names (for the team-total titles).
 * Returns [{ key, title, period, kind, modelled, rows, main }]; each row is { key, line, sides, favoured }
 * where sides is [first, second] (home before away, over before under), each side
 * { text, price, probability, fair, likely } (fair: the bookmaker's chance with its margin taken out,
 * shared over the two sides) and favoured is the index of the side the model gives more (null: no model
 * chance or a tie). main is the row with the closest prices (the bookmaker's main line).
 */
export function markets(lines, names = {}) {
  const pairs = new Map()
  for (const line of lines) {
    const key = pairKey(line)
    if (!pairs.has(key)) pairs.set(key, [])
    pairs.get(key).push(line)
  }
  const grouped = new Map()
  for (const [key, group] of pairs) {
    const sides = [...group].sort((a, b) => SIDES.indexOf(a.side) - SIDES.indexOf(b.side)).slice(0, 2)
    const implied = sides.map((s) => 1 / s.price)
    const sum = implied.reduce((a, b) => a + b, 0)
    const row = {
      key,
      line: sides[0].kind === 'handicap' ? (sides[0].side === 'away' ? -sides[0].line : sides[0].line) : sides[0].line,
      sides: sides.map((s, i) => ({
        text: s.text, line: s.line, price: s.price, probability: s.probability, likely: Boolean(s.likely),
        fair: sides.length === 2 ? implied[i] / sum : implied[i],
      })),
      favoured: null,
    }
    if (sides.length === 2 && sides.every((s) => s.probability != null) && sides[0].probability !== sides[1].probability) {
      row.favoured = sides[0].probability > sides[1].probability ? 0 : 1
    }
    const market = marketKey(sides[0])
    if (!grouped.has(market)) {
      grouped.set(market, { key: market, period: sides[0].period, kind: sides[0].kind, team: team(sides[0]),
        title: marketTitle(sides[0].period, sides[0].kind, team(sides[0]), names), rows: [] })
    }
    grouped.get(market).rows.push(row)
  }
  const result = [...grouped.values()]
  for (const m of result) {
    m.rows.sort((a, b) => (a.line ?? 0) - (b.line ?? 0))
    const complete = m.rows.filter((r) => r.sides.length === 2)
    m.main = complete.length
      ? complete.reduce((best, r) => (Math.abs(r.sides[0].price - r.sides[1].price) < Math.abs(best.sides[0].price - best.sides[1].price) ? r : best))
      : m.rows[0]
    m.modelled = m.rows.some((r) => r.sides.some((s) => s.probability != null))
  }
  const order = (m) => [PERIODS.indexOf(m.period), KINDS.indexOf(m.kind), m.team === 'away' ? 1 : 0]
  return result.sort((a, b) => {
    const [x, y] = [order(a), order(b)]
    return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]
  })
}

/**
 * One sentence per market on its main line: the side the stats favour, its price, the model's chance and
 * the bookmaker's ("PAOK Thessaloniki +5.5 at 1.85: stats 54%, bookmaker 52%"); underdog: the side is the
 * team the bookmaker doesn't favour (the longer price to win, or getting points on the handicap). Markets
 * the model can't price are left out.
 */
export function leans(marketList) {
  return marketList.filter((m) => m.modelled && m.main.favoured != null).map((m) => {
    const side = m.main.sides[m.main.favoured]
    const other = m.main.sides[1 - m.main.favoured]
    const underdog = m.kind === 'winner' ? side.price > other.price : m.kind === 'handicap' && side.line > 0
    return { key: m.key, title: m.title, text: side.text, price: side.price, probability: side.probability,
      fair: side.fair, edge: side.probability - side.fair, underdog }
  })
}

/**
 * The Odds API's lines for the Market lines card. market: the projection's `market` (null: none).
 * Returns null, or { books, fetchedAt, source, leans, record, bookmakers } where record is marketRecord()'s, leans are as leans() gives them
 * for the market lines, each with `books` (how many bookmakers offer that line), and bookmakers is
 * [{ name, text }]: each bookmaker's lines in one line of text ("Panathinaikos −1.5 1.87 · Over 160.5 1.90").
 */
export function marketCard(market, names = {}) {
  if (!market) return null
  const books = new Map(market.lines.map((l) => [l.kind, l.books]))
  const list = markets(market.lines, names)
  return {
    books: market.books,
    fetchedAt: market.fetched_at,
    source: market.source,
    record: marketRecord(market.record),
    leans: leans(list).map((l) => ({ ...l, books: books.get(list.find((m) => m.key === l.key)?.kind) ?? null })),
    bookmakers: market.bookmakers.map((b) => ({
      name: b.bookmaker,
      text: [...b.lines]
        .sort((x, y) => KINDS.indexOf(x.kind) - KINDS.indexOf(y.kind) || SIDES.indexOf(x.side) - SIDES.indexOf(y.side))
        .map((l) => `${l.text} ${l.price.toFixed(2)}`).join(' · '),
    })),
  }
}

/**
 * How often the side the stats favoured won against the market lines (the market's `record`; null: none).
 * Returns { season, games, replayed, small, rows } with a row per market and one for all of them:
 * { key, label, favoured, green }, each a { text: '4 of 6', returned: '+1.16' } (null: no such line yet).
 */
export function marketRecord(record) {
  if (!record?.games) return null
  const cell = (t) => {
    const n = t.won + t.lost + t.pushed
    if (!n) return null
    const pushes = t.pushed ? `, ${t.pushed} push${t.pushed === 1 ? '' : 'es'}` : ''
    return { text: `${t.won} of ${t.won + t.lost}${pushes}`, returned: signed(t.returned, 2) }
  }
  const sum = (key) => record.markets.reduce((all, m) => ({
    won: all.won + m[key].won, lost: all.lost + m[key].lost, pushed: all.pushed + m[key].pushed,
    returned: all.returned + m[key].returned,
  }), { won: 0, lost: 0, pushed: 0, returned: 0 })
  return {
    season: record.season, games: record.games, replayed: record.replayed, small: record.games < 50,
    rows: [
      ...record.markets.map((m) => ({ key: m.kind, label: KIND_LABELS[m.kind], favoured: cell(m.favoured), green: cell(m.green) })),
      { key: 'all', label: 'All', favoured: cell(sum('favoured')), green: cell(sum('green')) },
    ],
  }
}

/** The backtest in one sentence, or '' when there is none. */
export function trackText(record) {
  if (!record?.games) return ''
  const parts = []
  if (record.winner_pct != null) parts.push(`the team it favoured won ${record.winner_pct}%`)
  if (record.margin != null && record.base_margin != null) {
    parts.push(`the margin missed by ${record.margin.toFixed(1)} points on average (season averages alone: ${record.base_margin.toFixed(1)})`)
  }
  const head = `Tested on the ${record.season} games so far (${record.games})`
  const out = record.absence_games
  if (out?.games && out.margin != null) {
    parts.push(`in the ${out.games} with a top scorer out, ${out.margin.toFixed(1)} (${out.margin_without.toFixed(1)} `
      + `without counting the absences${out.games < 20 ? '; a small sample' : ''})`)
  }
  return parts.length ? `${head}: ${parts.join('; ')}.` : `${head}.`
}

/**
 * Who's missing and what it does to the projected score (the projection's `missing` and `absence_points`).
 * teams: per side in `order`, { side, team, shift, chips: [{ key, name, status, text, counts, title }] }.
 * counted: someone moves the score; without: the game's score without the absences.
 */
export function absenceRows(p, order) {
  const game = p?.periods?.find((x) => x.period === 'game')
  if (!game) return { any: false, counted: false, teams: [], without: null }
  const other = (side) => (side === 'home' ? 'away' : 'home')
  const teams = order.map((side) => {
    const t = p[side]
    const chips = (t.missing ?? []).map((m) => {
      const counts = m.own < 0
      const lately = m.presence != null && m.presence < 0.95 ? ` (he played ${Math.round(m.presence * 100)}% of its recent games)` : ''
      return {
        key: m.player.id, name: m.player.name, status: m.status, counts, unpriced: unpriced(m.status, p.out_from),
        text: counts ? signed(m.own) : 'no change',
        title: (unpriced(m.status, p.out_from) ? `${UNPRICED_TITLE} ` : '') + (counts
          ? `${m.points.toFixed(1)} points projected if he played${lately}: ${t.team.name} ${signed(m.own)}, `
            + `${p[other(side)].team.name} ${signed(m.opponent)}.`
          : m.note ?? ''),
      }
    })
    return { side, team: t.team, shift: t.absence_points ?? 0, chips }
  })
  const shift = { home: p.home.absence_points ?? 0, away: p.away.absence_points ?? 0 }
  const counted = shift.home !== 0 || shift.away !== 0
  const without = counted ? {
    home: game.home - shift.home, away: game.away - shift.away,
    margin: game.margin - shift.home + shift.away, total: game.total - shift.home - shift.away,
  } : null
  return { any: teams.some((t) => t.chips.length), counted, teams, without }
}

/** "2026-12-12T17:12:59Z" -> "12 Dec, 19:12" (local time). */
export function readAt(iso) {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
