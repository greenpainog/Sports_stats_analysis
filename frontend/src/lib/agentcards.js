// Cards under the agent's answer, drawn from the data each lookup returned (AgentStep.data),
// not from the agent's text: the numbers come straight from the database.
// - Two teams side by side (a matchup, two team lookups in a row, or one lookup comparing two
//   sides of a team): a VersusCard, grouped like the preview's Compare tab.
// - Rankings, lineups, a player's profile, comparisons of 3-4 sides or of players: the tables
//   /ask shows (lib/results.js).
// - One team's or player's stats on their own: a one-row table.
// Plain functions (no Vue), so they are easy to test.
import { COMPARE_GROUPS } from './compare.js'
import { comparisonTable, rankingTable } from './results.js'
import { formatAverage, longLabel, toFixed } from './stats.js'
import { ordinal, rankTone } from './team.js'
import { signed } from './player.js'

export const MAX_CARDS = 4

// Less is better for a team's own number (the same rule as analysis/teams.py).
const LOWER_IS_BETTER = new Set(['turnovers', 'fouls_committed', 'blocks_against', 'tov_pct', 'def_rating', 'points_against'])
// What opponents did: less is better, except these (more is better: forced, drawn, blocked).
const ALLOWED_HIGHER_IS_BETTER = new Set(['turnovers', 'fouls_committed', 'blocks_against', 'forced_turnovers', 'forced_tov_pct'])
// Neither good nor bad.
const NEUTRAL = new Set(['pace', 'possessions', 'fg3a_rate', 'minutes', 'games'])

// Stats the Compare tab doesn't list, and the group they go in.
const MORE = {
  win_pct: ['Overall', 'Win %'], possessions: ['Overall', 'Possessions'], plus_minus: ['Overall', '+/-'],
  fg3a_rate: ['Shooting', '3PA rate'], ast_pct: ['Ball control', 'Assist %'],
  forced_turnovers: ['Defense', 'Turnovers forced'], forced_tov_pct: ['Defense', 'Forced turnover %'],
  stl_pct: ['Defense', 'Steal %'], blk_pct: ['Defense', 'Block %'],
  paint_fg_made: ['Scoring', 'Paint shots made'], paint_fg_attempted: ['Scoring', 'Paint shots'],
  paint_fg_pct: ['Scoring', 'Paint FG%'], pts_from_paint_pct: ['Scoring', 'Share of points in the paint'],
  points_q1: ['By quarter', '1st quarter'], points_q2: ['By quarter', '2nd quarter'],
  points_q3: ['By quarter', '3rd quarter'], points_q4: ['By quarter', '4th quarter'],
  points_first_half: ['By quarter', '1st half'], points_second_half: ['By quarter', '2nd half'],
}
const GROUP_ORDER = [...COMPARE_GROUPS.map((g) => g.title), 'By quarter', 'Other']
const KNOWN = new Map(COMPARE_GROUPS.flatMap((g) => g.rows.map(([stat, label]) => [stat, [g.title, label]])))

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

/** Which side is better: 'a', 'b' or null (equal, missing or neither good nor bad). */
export function betterSide(stat, a, b, allowed = false) {
  if (NEUTRAL.has(stat) || a === null || a === undefined || b === null || b === undefined || a === b) return null
  const lower = allowed ? !ALLOWED_HIGHER_IS_BETTER.has(stat) : LOWER_IS_BETTER.has(stat)
  return (lower ? a < b : a > b) ? 'a' : 'b'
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
    const i = COMPARE_GROUPS.flatMap((g) => g.rows.map(([s]) => s)).indexOf(stat)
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

/** The cards for an agent answer's steps, at most MAX_CARDS. */
export function agentCards(steps = []) {
  const cards = []
  const withData = steps.map((s) => s.data).filter((d) => d && d.result)
  const isTeam = (d) => d.kind === 'query' && d.result.subject_type === 'team' && !d.result.comparison?.length
  for (let i = 0; i < withData.length; i += 1) {
    const d = withData[i]
    const r = d.result
    if (d.kind === 'matchup') {
      cards.push(matchupCard(d))
    } else if (isTeam(d) && withData[i + 1] && isTeam(withData[i + 1])) {
      const next = withData[i + 1]
      cards.push(pairCard([d, next], r, next.result))
      // Both under 5 games: last season was added to each; show it too.
      if (d.previous_result && next.previous_result) {
        const before = pairCard([d, next], d.previous_result, next.previous_result)
        cards.push({ ...before, title: `${d.fallback_season ?? 'Last season'} · per game` })
      }
      i += 1
    } else if (d.kind === 'query' && r.comparison?.length === 2 && r.subject_type === 'team') {
      const [x, y] = r.comparison
      cards.push(pairCard([d, d], x.result, y.result, [x.label, y.label]))
    } else if (d.kind === 'query' && r.comparison?.length) {
      cards.push(tableCard(r.subject, comparisonTable(r), 'SPLIT'))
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
  return cards.filter(Boolean).slice(0, MAX_CARDS)
}
