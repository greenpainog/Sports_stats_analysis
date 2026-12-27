// Cards under the agent's answer, drawn from the data each lookup returned (AgentStep.data),
// not from the agent's text: the numbers come straight from the database.
// - Two teams side by side (a matchup, two team lookups in a row, or one lookup comparing two
//   sides of a team): a VersusCard, grouped like the preview's Compare tab.
// - Rankings, lineups, a player's profile, comparisons of 3-4 sides or of players: the tables
//   /ask shows (lib/results.js).
// - One team's or player's stats on their own: always every game, one by one, with the average and
//   the total as its last rows (the user's rule); a one-row table only when there are no games.
// - A comparison: also each side's games when it is about its last N games, or when the agent
//   asked for them (data.show_games).
// Plain functions (no Vue), so they are easy to test.
import { ADVANCED_GROUPS, COMPARE_GROUPS } from './compare.js'
import { comparisonTable, matchupGames, rankingTable } from './results.js'
import { formatAverage, longLabel, toFixed } from './stats.js'
import { betterSide, ordinal, rankTone } from './team.js'
import { signed } from './player.js'

export const MAX_CARDS = 4 // the lists of games come on top: they are never cut

// The game preview's groups: Compare's box-score stats, then the Advanced tab's (the team's own
// numbers; an agent card's Allowed side is said in its title).
const GROUPS = [...COMPARE_GROUPS, ...ADVANCED_GROUPS.map((g) => ({ ...g, rows: g.rows.filter((r) => r[2] !== 'opponent') }))]

// Stats neither tab lists, and the group they go in.
const MORE = {
  win_pct: ['Overall', 'Win %'], plus_minus: ['Overall', '+/-'],
  paint_fg_made: ['Scoring and shooting', 'Paint shots made'], paint_fg_attempted: ['Scoring and shooting', 'Paint shots'],
  paint_fg_pct: ['Scoring and shooting', 'Paint FG%'],
  points_q1: ['By quarter', '1st quarter'], points_q2: ['By quarter', '2nd quarter'],
  points_q3: ['By quarter', '3rd quarter'], points_q4: ['By quarter', '4th quarter'],
  points_first_half: ['By quarter', '1st half'], points_second_half: ['By quarter', '2nd half'],
}
const GROUP_ORDER = [...GROUPS.map((g) => g.title), 'By quarter', 'Other']
const KNOWN = new Map(GROUPS.flatMap((g) => g.rows.map(([stat, label]) => [stat, [g.title, label]])))

function placeOf(stat) {
  if (KNOWN.has(stat)) return KNOWN.get(stat)
  if (MORE[stat]) return MORE[stat]
  const label = longLabel(stat)
  return ['Other', label.charAt(0).toUpperCase() + label.slice(1)]
}

/** A stat's value as shown: "48.3%", "1.37", "+4.2", "85.1". */
export function valueText(stat, value) {
  if (value === null || value === undefined) return '–'
  if (stat.endsWith('_pct') || stat === 'fg3a_rate') return `${formatAverage(value)}%`
  if (stat === 'ast_to' || stat === 'ft_rate') return toFixed(value, 2)
  if (stat === 'net_rating' || stat === 'plus_minus') return signed(value)
  return formatAverage(value)
}

/** Rows ({ stat, label, a, b, better }) into groups, in the Compare tab's order; titles only if there are several. */
function grouped(rows) {
  const byGroup = new Map()
  for (const row of rows) {
    const [group, label] = placeOf(row.stat)
    if (!byGroup.has(group)) byGroup.set(group, [])
    byGroup.get(group).push({ ...row, label })
  }
  const order = (stat) => {
    const i = GROUPS.flatMap((g) => g.rows.map(([s]) => s)).indexOf(stat)
    return i < 0 ? 999 : i
  }
  const groups = GROUP_ORDER.filter((g) => byGroup.has(g))
    .map((title) => ({ title, rows: byGroup.get(title).sort((x, y) => order(x.stat) - order(y.stat)) }))
  return groups.length > 1 ? groups : groups.map((g) => ({ rows: g.rows }))
}

const teamOf = (data, id, name) => data.teams?.[String(id)] ?? { id, name }
const plural = (n, word = 'game') => `${n} ${word}${n === 1 ? '' : 's'}`

/** A matchup result: both teams, each stat with its rank (1st = best). */
export function matchupCard(data) {
  const r = data.result
  const allowed = r.side === 'opponent'
  const n = r.team_count
  const nB = r.team_b_count ?? n // with venue_b, team B is ranked among the teams with games at its venue
  const cell = (t, stat, count) => {
    const rank = t.best_ranks?.[stat] ?? null
    return { value: valueText(stat, t.values[stat]), rank: rank ? ordinal(rank) : '', tone: rankTone(rank, count) }
  }
  const rows = r.stats.filter((s) => r.team_a.values[s] != null || r.team_b.values[s] != null).map((stat) => ({
    stat, a: cell(r.team_a, stat, n), b: cell(r.team_b, stat, nB),
    better: betterSide(stat, r.team_a.values[stat], r.team_b.values[stat], allowed),
  }))
  const { season, venue, venue_b: venueB, ...rest } = r.filters ?? {}
  // One venue for both teams goes in the title; a venue for each team goes under its name.
  const own = Boolean(venueB)
  const words = filterWords(own ? rest : { venue, ...rest })
  const caption = (where, t) => [where && (VENUE[where] ?? where), plural(t.games)].filter(Boolean).join(' · ')
  const ranksAmong = nB === n ? `${n} teams` : `${n} teams (${r.team_a.team}) and ${nB} (${r.team_b.team})`
  return {
    type: 'versus',
    title: [season, words, allowed ? 'allowed' : (r.per === 'total' ? 'totals' : 'per game')].filter(Boolean).join(' · '),
    teams: [teamOf(data, r.team_a.team_id, r.team_a.team), teamOf(data, r.team_b.team_id, r.team_b.team)],
    captions: own ? [caption(venue ?? 'all', r.team_a), caption(venueB, r.team_b)]
      : [plural(r.team_a.games), plural(r.team_b.games)],
    groups: grouped(rows),
    note: `Rank among ${ranksAmong}${own ? ', each at its own venue' : ''}, 1st = best${allowed ? ' (allowed the least; forced, drew or blocked the most)' : ''}.`,
  }
}

const raw = (s) => s?.pct ?? s?.per_game ?? s?.value ?? s?.total ?? null
function summaryText(stat, s) {
  if (!s) return '–'
  if (s.wins !== null && s.wins !== undefined) return `${s.wins}-${s.losses}`
  if (s.pct !== null && s.pct !== undefined) return `${formatAverage(s.pct)}%`
  return valueText(stat, s.per_game ?? s.value ?? s.total)
}

const VENUE = { home: 'Home', away: 'Away', neutral: 'Neutral court', all: 'All games' }
/** What a lookup's filters say, beyond the league and season: "Home", "Last 5", "vs Aris". */
export function filterWords(filters = {}) {
  const words = []
  if (filters.venue) words.push(VENUE[filters.venue] ?? filters.venue)
  if (filters.last_n) words.push(`Last ${filters.last_n}`)
  if (filters.opponent) words.push(`vs ${filters.opponent}`)
  if (filters.opponent_is) words.push(`vs teams with ${filters.opponent_is}`)
  if (filters.result) words.push(filters.result === 'won' ? 'Wins' : 'Losses')
  if (filters.phase) words.push(filters.phase.replace(/_/g, ' '))
  return words.join(', ')
}

/** Two team results (lookups, or two sides of one) as a versus card; no ranks. */
export function pairCard(data, first, second, labels = null) {
  const stats = [...new Set([...Object.keys(first.summary), ...Object.keys(second.summary)])]
  const rows = stats.map((stat) => ({
    stat,
    a: { value: summaryText(stat, first.summary[stat]), rank: '', tone: '' },
    b: { value: summaryText(stat, second.summary[stat]), rank: '', tone: '' },
    better: betterSide(stat, raw(first.summary[stat]), raw(second.summary[stat])),
  }))
  const caption = (res, label) => [label || filterWords(res.filters) || 'All games', plural(res.games.length)].join(' · ')
  const season = first.filters?.season === second.filters?.season ? first.filters?.season : null
  return {
    type: 'versus',
    title: [season, 'per game'].filter(Boolean).join(' · '),
    teams: [teamOf(data[0], first.subject_id, first.subject), teamOf(data[1], second.subject_id, second.subject)],
    captions: [caption(first, labels?.[0]), caption(second, labels?.[1])],
    groups: grouped(rows),
    note: '',
  }
}

function tableCard(title, table, nameLabel, showRank = false) {
  return table ? { type: 'table', title, ...table, nameLabel, showRank } : null
}

const RANKING_NAMES = { player_rankings: 'PLAYER', team_rankings: 'TEAM', player_profile: 'STAT', lineups: 'LINEUP' }

/** The games one by one, a table per result with games: for one side of a comparison, only if it is about its
 * last N games or a few chosen opponents. */
function gamesCards(data, alone = false) {
  const parts = data.result.comparison?.length ? data.result.comparison.map((s) => [s.label, s.result])
    : [[[data.result.filters?.season, filterWords(data.result.filters)].filter(Boolean).join(' · '), data.result]]
  return parts.filter(([, r]) => r.games.length && (alone || data.show_games || r.filters?.last_n || r.filters?.opponent || r.filters?.opponent_is))
    .map(([title, result]) => ({ type: 'games', title, result, note: result.notes?.find((n) => n.startsWith('Opponents with')) ?? '' }))
}

/** Two lookups of the same team over the same games: not two sides to compare. */
const sameGames = (a, b) => a.subject_id === b.subject_id && JSON.stringify(a.filters) === JSON.stringify(b.filters)

const single = (d) => d.kind === 'query' && !d.result.comparison?.length && d.result.games.length > 0

/** Lookups of the same subject over the same games (points, then rebounds) as one, so its games are listed once. */
function mergeSameGames(lookups) {
  const merged = []
  for (const d of lookups) {
    const at = single(d) ? merged.findIndex((m) => single(m) && m.result.subject_type === d.result.subject_type
      && sameGames(m.result, d.result) && m.result.games.length === d.result.games.length) : -1
    if (at < 0) { merged.push(d); continue }
    const first = merged[at]
    const more = new Map(d.result.games.map((g) => [g.game_id, g.values]))
    merged[at] = { ...first, show_games: first.show_games || d.show_games, result: { ...first.result,
      summary: { ...first.result.summary, ...d.result.summary },
      games: first.result.games.map((g) => ({ ...g, values: { ...g.values, ...more.get(g.game_id) } })) } }
  }
  return merged
}

/** The cards for an agent answer's steps: at most MAX_CARDS, and every list of games. */
export function agentCards(steps = []) {
  const cards = []
  const withData = mergeSameGames(steps.map((s) => s.data).filter((d) => d && d.result))
  const isTeam = (d) => d.kind === 'query' && d.result.subject_type === 'team' && !d.result.comparison?.length
  // Two players asked together: each list of games says whose it is.
  const several = new Set(withData.filter(single).map((d) => d.result.subject)).size > 1
  for (let i = 0; i < withData.length; i += 1) {
    const d = withData[i]
    const r = d.result
    if (d.kind === 'matchup') {
      cards.push(matchupCard(d), ...matchupGames(r))
    } else if (isTeam(d) && withData[i + 1] && isTeam(withData[i + 1]) && !sameGames(r, withData[i + 1].result)) {
      const next = withData[i + 1]
      cards.push(pairCard([d, next], r, next.result))
      // Both under 5 games: last season was added to each; show it too.
      if (d.previous_result && next.previous_result) {
        const before = pairCard([d, next], d.previous_result, next.previous_result)
        cards.push({ ...before, title: `${d.fallback_season ?? 'Last season'} · per game` })
      }
      cards.push(...gamesCards(d).map((c) => ({ ...c, title: r.subject })),
        ...gamesCards(next).map((c) => ({ ...c, title: next.result.subject })))
      i += 1
    } else if (d.kind === 'query' && r.comparison?.length === 2 && r.subject_type === 'team') {
      const [x, y] = r.comparison
      cards.push(pairCard([d, d], x.result, y.result, [x.label, y.label]), ...gamesCards(d))
    } else if (d.kind === 'query' && r.comparison?.length) {
      cards.push(tableCard(r.subject, comparisonTable(r), 'SPLIT'), ...gamesCards(d))
    } else if (single(d)) {
      cards.push(...gamesCards(d, true).map((c) => (several ? { ...c, title: [r.subject, c.title].filter(Boolean).join(' · ') } : c))) // its last rows are the average and the total
    } else if (d.kind === 'query') {
      const one = { summary: r.summary, comparison: [{ label: r.subject, result: r }] }
      const words = filterWords(r.filters)
      cards.push(tableCard([r.filters?.season, words].filter(Boolean).join(' · '), comparisonTable(one),
        r.subject_type === 'team' ? 'TEAM' : 'PLAYER'))
    } else {
      cards.push(tableCard('', rankingTable(d.kind, r), RANKING_NAMES[d.kind] ?? 'NAME',
        d.kind !== 'player_profile'))
    }
  }
  let others = 0
  return cards.filter((c) => c && (c.type === 'games' || (others += 1) <= MAX_CARDS))
}
