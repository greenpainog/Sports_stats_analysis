// The Projections tab's Player picks (components/PlayerPicks.vue): each player's projected line, where the
// stats lean against his season average, and both sides of any bookmaker's line.
// The chance of a line comes from the same count curve as analysis/player_projections.py: a negative
// binomial with the projection as its mean (a Poisson when it isn't wider), pulled toward 50-50 by the
// market's shrink (fitted on the backtest).

// The markets in the order shown: the main ones and the combos first.
export const MARKET_ORDER = [
  'points', 'rebounds', 'assists', 'pra', 'points_rebounds', 'points_assists', 'rebounds_assists', 'threes',
  'threes_attempted', 'twos', 'twos_attempted', 'free_throws', 'free_throws_attempted', 'steals', 'blocks', 'turnovers',
]
// The team tables' columns.
export const TABLE_MARKETS = [
  { key: 'points', label: 'PTS' }, { key: 'rebounds', label: 'REB' }, { key: 'assists', label: 'AST' },
  { key: 'threes', label: '3PM' }, { key: 'pra', label: 'PRA' },
]
// A projection this many spreads from his season average is marked up or down (the picks' rule,
// PICK_MIN_MOVE in analysis/player_projections.py).
export const MOVE = 0.2

/** P(X = 0..upTo) for a count with this mean and variance. */
function terms(mean, variance, upTo) {
  if (mean <= 0) return [1, ...Array(upTo).fill(0)]
  const out = []
  if (variance <= mean * 1.0001) {
    let p = Math.exp(-mean)
    out.push(p)
    for (let k = 0; k < upTo; k += 1) {
      p *= mean / (k + 1)
      out.push(p)
    }
    return out
  }
  const r = (mean * mean) / (variance - mean)
  const q = mean / variance
  let p = Math.exp(r * Math.log(q))
  out.push(p)
  for (let k = 0; k < upTo; k += 1) {
    p *= ((k + r) / (k + 1)) * (1 - q)
    out.push(p)
  }
  return out
}

/** P(X <= k). */
function atMost(mean, variance, k) {
  if (k < 0) return 0
  return Math.min(1, terms(mean, variance, k).reduce((a, b) => a + b, 0))
}

/**
 * Both sides of a line for one market ({ mean, variance, shrink }): { over, under, push } (push: a
 * whole-number line landing exactly), or null without a spread or a usable line.
 */
export function lineChances(market, line) {
  const value = Number(line)
  if (market?.variance == null || line === '' || line == null || !Number.isFinite(value) || value < 0) return null
  const over = 1 - atMost(market.mean, market.variance, Math.floor(value))
  const under = atMost(market.mean, market.variance, Math.ceil(value) - 1)
  const push = Math.max(0, 1 - over - under)
  const even = (1 - push) / 2
  const k = market.shrink ?? 1
  return { over: even + k * (over - even), under: even + k * (under - even), push }
}

/** The half point next to his season average (2.5 for 2.3; 20 -> 20.5), or null without one. */
export function averageLine(average) {
  if (average == null) return null
  return Math.floor(average) + 0.5
}

/** How far the projection moved from his season average, in spreads (null without both). */
export function move(market) {
  if (market?.variance == null || market.season_average == null) return null
  return (market.mean - market.season_average) / Math.sqrt(Math.max(market.variance, 1e-9))
}

/** 'up', 'down' or '' for a market's projection against his season average. */
export function direction(market) {
  const m = move(market)
  if (m == null || Math.abs(m) < MOVE) return ''
  return m > 0 ? 'up' : 'down'
}

/** 19.79 -> "19.8"; 2 -> "2.0". */
export function one(value) {
  return value == null ? '–' : Number(value).toFixed(1)
}

/** A team's table rows: { player, minutes, minutesTitle, note, injury, moved, movedTitle, cells: { key: { text, dir, title } } }. */
export function tableRows(team) {
  return (team?.players ?? []).map((p) => {
    const byKey = Object.fromEntries(p.markets.map((m) => [m.market, m]))
    const cells = {}
    for (const c of TABLE_MARKETS) {
      const m = byKey[c.key]
      const range = m.low != null ? ` (80%: ${m.low}–${m.high})` : ''
      const season = m.season_average != null ? ` · season ${one(m.season_average)}` : ' · no games this season'
      const everyone = m.everyone_mean != null ? ` · ${one(m.everyone_mean)} if everyone played` : ''
      const defence = m.without_opponent != null ? ` · ${one(m.without_opponent)} without the opponent's defence` : ''
      cells[c.key] = {
        text: one(m.mean), dir: direction(m),
        title: `${m.label}: projection ${one(m.mean)}${range}${season}${everyone}${defence}`,
      }
    }
    const moved = p.everyone_minutes != null ? p.minutes - p.everyone_minutes : null
    const blowout = p.blowout_minutes != null ? `; ${one(p.blowout_minutes)} off for blowout risk` : ''
    return {
      player: p.player, minutes: one(p.minutes), note: p.note, injury: p.injury ?? null, cells,
      minutesTitle: `${one(p.minutes)} projected minutes${blowout}`,
      moved: moved != null && Math.abs(moved) >= 0.05 ? `${moved > 0 ? '+' : '−'}${one(Math.abs(moved))}` : null,
      movedTitle: moved != null ? `${one(p.everyone_minutes)} minutes if everyone played` : '',
    }
  })
}

/**
 * A team's blowout risk ({ margin, share } or null) as a line: "The team model has Aris winning by 19.5: starters
 * sit the end of lopsided games, so 29% of each player's minutes above 18 come off."; null when nothing moves.
 */
export function blowoutText(blowout, teamName) {
  if (!blowout) return null
  const how = blowout.margin > 0 ? 'winning' : 'losing'
  return `The team model has ${teamName} ${how} by ${one(Math.abs(blowout.margin))}: starters sit the end of `
    + `lopsided games, so ${Math.round(blowout.share * 100)}% of each player's minutes above 18 come off.`
}

// What an opponent allows: changes this big (in %) or bigger are shown, the biggest first.
export const ALLOWS_FROM = 3
export const ALLOWS_SHOWN = 4

/**
 * The notable parts of a team's `opponent_allows` ({ games, items: [{ position, label, change }] }):
 * [{ text: 'guards +17% 3-pointers made', dir: 'up' }], biggest changes first; [] when nothing stands out.
 */
export function allowsChips(allows) {
  return (allows?.items ?? [])
    .filter((a) => Math.abs(a.change) >= ALLOWS_FROM)
    .sort((a, b) => Math.abs(b.change) - Math.abs(a.change) || a.position.localeCompare(b.position))
    .slice(0, ALLOWS_SHOWN)
    .map((a) => ({
      text: `${a.position.toLowerCase()}s ${a.change > 0 ? '+' : '−'}${Math.round(Math.abs(a.change))}% ${a.label.toLowerCase()}`,
      dir: a.change > 0 ? 'up' : 'down',
    }))
}

/** The "out" query value after marking a player out (in = false) or back in (in = true): ids joined by commas. */
export function toggleOut(missingIds, playerId, back) {
  const ids = new Set(missingIds)
  if (back) ids.delete(playerId)
  else ids.add(playerId)
  return [...ids].sort((a, b) => a - b).join(',')
}

/** A player's markets in MARKET_ORDER, each with its season-average line for the box's placeholder. */
export function marketRows(player) {
  const byKey = Object.fromEntries((player?.markets ?? []).map((m) => [m.market, m]))
  return MARKET_ORDER.filter((k) => byKey[k]).map((k) => ({ ...byKey[k], averageLine: averageLine(byKey[k].season_average) }))
}

/** A game's bookmaker lines (getPlayerOdds) by "player id/market", each list in the bookmakers' order. */
export function oddsByMarket(odds) {
  const found = new Map()
  for (const line of odds?.lines ?? []) {
    const key = `${line.player_id}/${line.market}`
    found.set(key, [...(found.get(key) ?? []), line])
  }
  return found
}

/** A line with its prices: "20.5 · over 1.78, under 1.93". */
export function priceText(line) {
  const sides = [['over', line.over_price], ['under', line.under_price]]
    .filter(([, price]) => price != null).map(([side, price]) => `${side} ${price.toFixed(2)}`)
  return [String(line.line), sides.join(', ')].filter(Boolean).join(' · ')
}

/**
 * A pick against the bookmakers' own lines: [{ bookmaker, line, price, chance }] for the pick's side, the model's
 * chance worked out at each bookmaker's line (it can be far from the season average the pick was made on).
 */
export function pickOffers(pick, player, offers) {
  const market = player?.markets?.find((m) => m.market === pick.market)
  return (offers ?? []).map((o) => ({
    bookmaker: o.bookmaker, line: o.line, price: pick.side === 'over' ? o.over_price : o.under_price,
    chance: lineChances(market, o.line)?.[pick.side] ?? null,
  })).filter((o) => o.price != null)
}

/** The backtest in one sentence, or '' without one. */
export function picksTrackText(record, league) {
  if (!record?.picks) return ''
  return `Tested on the ${record.season} ${league} games so far (${record.player_games.toLocaleString('en-GB')} `
    + `player-games): picks like these came in ${record.hit_pct}% of the time (${record.picks.toLocaleString('en-GB')} `
    + `picks), where the model said ${record.expected_pct}%.`
}

/** [25, 19, 2.5] -> "25, 19, 2.5"; [] -> "–". */
export function counts(values) {
  return values?.length ? values.map((v) => (Number.isInteger(v) ? String(v) : v.toFixed(1))).join(', ') : '–'
}
