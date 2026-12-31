// A league page's Projections tab (components/RoundProjections.vue): a round's picks, best first.
import { matchupText, sideOrder } from './matchup.js'
import { percent } from './projection.js'

const num = (value) => (Number.isInteger(value) ? String(value) : value.toFixed(1))

/** The rounds before and after `key` in the list: { before, after } (null at the ends). */
export function neighbours(rounds, key) {
  const at = rounds.findIndex((r) => r.key === key)
  return { before: at > 0 ? rounds[at - 1].key : null, after: at >= 0 && at < rounds.length - 1 ? rounds[at + 1].key : null }
}

/** What the number behind a team pick is: "Projection 46.9 · league average 55.2", "by 7.6, projected". */
export function pickDetail(pick) {
  if (pick.kind === 'win' || pick.kind === 'most') return `by ${num(pick.mean)}, projected`
  return `Projection ${num(pick.mean)} · league average ${num(pick.usual)}`
}

/** A team pick's outcome: { won, text: 'Final 38-31' }, or null before the result is in. */
export function outcome(pick, competition) {
  if (pick.result == null) return null
  let { actual } = pick
  // The API writes home-away; US leagues are shown away first.
  if ((pick.kind === 'win' || pick.kind === 'most') && sideOrder(competition)[0] === 'away') actual = actual.split('-').reverse().join('-')
  return { won: pick.result, text: `Final ${actual}` }
}

/** "9 of 15 came in" for a list with results; '' before any. */
export function tally(picks) {
  const known = picks.filter((p) => p.result === true || p.result === false)
  return known.length ? `${known.filter((p) => p.result).length} of ${known.length} came in` : ''
}

/** How a list did this season: "Season so far: 199 of 285 came in (70%); the model said 71%". */
export function recordText(record) {
  if (!record?.picks) return ''
  return `Season so far: ${record.won} of ${record.picks} came in (${percent(record.won / record.picks)}); the model said ${percent(record.expected)}`
}

/** The player picks' record, with what the bookmakers' own prices said. */
export function playerRecordText(record) {
  if (!record?.picks) return 'No results yet: every pick is saved before tip-off and scored after its game.'
  const back = record.returned / record.picks - 1
  return `So far: ${record.won} of ${record.picks} came in (${percent(record.won / record.picks)}); the model said `
    + `${percent(record.expected)}, the bookmakers ${percent(record.book_expected)}. At those prices: `
    + `${back >= 0 ? '+' : '−'}${Math.abs(back * 100).toFixed(1)}% per pick.`
}

export const playerOutcome = (pick) => (pick.result == null ? null
  : pick.result === 'void' ? { won: null, text: "Didn't play" } : { won: pick.result === 'won', text: `Got ${num(pick.actual)}` })

/** Where a pick's game opens: its box score once played, its preview before. */
export const gameLink = (game) => (game.game_id ? { name: 'game', params: { id: game.game_id } }
  : { name: 'preview', params: { league: game.competition, id: game.source_game_id } })
export const gameName = (game) => matchupText(game.competition, game.home.name, game.away.name)

/** A game's projected stats as rows, in the order the sides are shown: [{ key, name, values: [35.1, 33.9] }]. */
export function statRows(entry, stats) {
  return stats.filter((s) => entry.stats[s.key]).map((s) => ({ key: s.key, name: s.name,
    values: sideOrder(entry.game.competition).map((side) => entry.stats[s.key][side === 'home' ? 0 : 1].toFixed(1)) }))
}
