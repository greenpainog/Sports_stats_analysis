// The box score page: turning a GET /games/{id}/boxscore answer into table cells.
import { formatNumber, leagueColumns } from './stats.js'
import { statValue } from './team.js'

/** Decimal minutes as the box score clock: 15.22 -> '15:13', 26 -> '26:00'. The NBA's come as whole minutes: '26'. */
export function minutesText(minutes, competition) {
  if (minutes == null) return ''
  if (competition === 'nba') return String(Math.round(minutes))
  const seconds = Math.round(minutes * 60)
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** Made/attempted: shooting(stats, 'fg3') -> '2/5'; 'fg' adds twos and threes. */
export function shooting(stats, kind) {
  const pick = (k) => stats[`${k}_made`] ?? null
  const tries = (k) => stats[`${k}_attempted`] ?? null
  const made = kind === 'fg' ? sum(pick('fg2'), pick('fg3')) : pick(kind)
  const attempted = kind === 'fg' ? sum(tries('fg2'), tries('fg3')) : tries(kind)
  return made == null || attempted == null ? '' : `${made}/${attempted}`
}

const sum = (a, b) => (a == null || b == null ? null : a + b)

/**
 * The box score's columns. `value(stats)` gives a cell; columns whose stat no player
 * has (plus-minus in Greek games) are left out by boxColumns().
 */
export const BOX_COLUMNS = [
  { key: 'minutes', label: 'MIN', title: 'Minutes', value: (s) => minutesText(s.minutes) },
  { key: 'points', label: 'PTS', title: 'Points', strong: true },
  { key: 'fg', label: 'FG', title: 'Field goals made/attempted', value: (s) => shooting(s, 'fg'), needs: 'fg2_made' },
  { key: 'fg3', label: '3P', title: 'Three-pointers made/attempted', value: (s) => shooting(s, 'fg3'), needs: 'fg3_made' },
  { key: 'ft', label: 'FT', title: 'Free throws made/attempted', value: (s) => shooting(s, 'ft'), needs: 'ft_made' },
  { key: 'offensive_rebounds', label: 'OREB', title: 'Offensive rebounds', wide: true },
  { key: 'defensive_rebounds', label: 'DREB', title: 'Defensive rebounds', wide: true },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds' },
  { key: 'assists', label: 'AST', title: 'Assists' },
  { key: 'steals', label: 'STL', title: 'Steals' },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers' },
  { key: 'blocks', label: 'BLK', title: 'Blocks' },
  { key: 'fouls_committed', label: 'PF', title: 'Fouls' },
  { key: 'plus_minus', label: '+/-', title: 'Plus-minus', value: (s) => signedOrBlank(s.plus_minus) },
  { key: 'pir', label: 'PIR', title: 'Performance index rating' },
]

function signedOrBlank(n) {
  if (n == null) return ''
  return n > 0 ? `+${n}` : String(n)
}

/** The columns to show for a game: only stats that some player of either team has. */
export function boxColumns(box) {
  const lines = [...box.home.players, ...box.away.players].map((p) => p.stats)
  const columns = leagueColumns(BOX_COLUMNS, box.competition).map((c) => (
    c.key === 'minutes' ? { ...c, value: (s) => minutesText(s.minutes, box.competition) } : c))
  return columns.filter((c) => lines.some((s) => s[c.needs ?? c.key] != null))
}

/** One cell's text. */
export function cell(column, stats) {
  if (column.value) return column.value(stats)
  return stats[column.key] == null ? '' : formatNumber(stats[column.key])
}

/** True when a listed player didn't get on the floor (shown as "Did not play"). In the NBA's files 0 minutes is a
 *  few seconds on it. */
export const didNotPlay = (player, competition) => (
  competition === 'nba' ? player.stats.minutes == null : !player.stats.minutes)

export const periodLabel = (period) => (period === 'ot' ? 'OT' : period.toUpperCase())

/** 'home', 'away' or null. */
export function boxWinner(box) {
  const { home, away } = box
  if (home.score == null || away.score == null || home.score === away.score) return null
  return home.score > away.score ? 'home' : 'away'
}

// The Team stats tab: both teams' numbers for the game, side by side, in groups.
// [key, label, how]: how = 'count' (a total), 'shots' (made/attempted plus no mark) or a
// stat for lib/team.js statValue (percentages, ratings). Numbers from box.{side}.totals, or
// .advanced for the ratings the server computed (analysis/boxscore.py).
const TEAM_GROUPS = [
  { title: 'Shooting', rows: [
    ['fg', 'Field goals', 'shots'], ['fg_pct', 'FG%'], ['fg2', '2-pointers', 'shots'], ['fg2_pct', '2P%'],
    ['fg3', '3-pointers', 'shots'], ['fg3_pct', '3P%'], ['ft', 'Free throws', 'shots'], ['ft_pct', 'FT%'],
    ['efg_pct', 'eFG%'], ['ts_pct', 'True shooting %'], ['ft_rate', 'FT rate'],
  ] },
  { title: 'Rebounding', rows: [
    ['total_rebounds', 'Rebounds', 'count'], ['offensive_rebounds', 'Offensive rebounds', 'count'],
    ['defensive_rebounds', 'Defensive rebounds', 'count'], ['oreb_pct', 'Offensive rebound %'],
    ['dreb_pct', 'Defensive rebound %'],
  ] },
  { title: 'Ball control', rows: [
    ['assists', 'Assists', 'count'], ['turnovers', 'Turnovers', 'count'], ['ast_to', 'Assists per turnover'],
    ['tov_pct', 'Turnover %'],
  ] },
  { title: 'Defense and fouls', rows: [
    ['steals', 'Steals', 'count'], ['blocks', 'Blocks', 'count'], ['fouls_committed', 'Fouls', 'count'],
    ['fouls_received', 'Fouls drawn', 'count'],
  ] },
  { title: 'Points', rows: [
    ['paint_points', 'In the paint', 'count'], ['fastbreak_points', 'Fast-break', 'count'],
    ['second_chance_points', 'Second-chance', 'count'], ['points_off_turnovers', 'Off turnovers', 'count'],
    ['bench_points', 'Bench', 'count'],
  ] },
  { title: 'Overall', rows: [
    ['possessions', 'Possessions'], ['pace', 'Pace'], ['off_rating', 'Points per 100 possessions'],
    ['def_rating', 'Allowed per 100 possessions'], ['net_rating', 'Net rating'], ['pir', 'PIR', 'count'],
    ['efficiency', 'Efficiency', 'count'],
  ] },
]
// Fewer is better here; for possessions and pace neither side is "better".
const LOWER_IS_BETTER = new Set(['turnovers', 'fouls_committed', 'tov_pct', 'def_rating'])
const NO_BETTER = new Set(['possessions', 'pace'])
const PERCENTS = { fg_pct: ['fg2', 'fg3'], fg2_pct: ['fg2'], fg3_pct: ['fg3'], ft_pct: ['ft'] }

const ratio = (made, attempted) => (made == null || !attempted ? null : (100 * made) / attempted)

/** Points by players who didn't start, when the game says who started (null otherwise). */
function benchPoints(team) {
  if (!team.players.some((p) => p.started != null)) return null
  return team.players.filter((p) => p.started === false).reduce((n, p) => n + (p.stats.points ?? 0), 0)
}

/** One team's raw number for a row (null when the game doesn't have it). */
function rawValue(team, key) {
  const t = team.totals
  if (key === 'bench_points') return benchPoints(team)
  if (PERCENTS[key]) {
    const kinds = PERCENTS[key]
    const made = kinds.reduce((n, k) => (n == null || t[`${k}_made`] == null ? null : n + t[`${k}_made`]), 0)
    const tries = kinds.reduce((n, k) => (n == null || t[`${k}_attempted`] == null ? null : n + t[`${k}_attempted`]), 0)
    return ratio(made, tries)
  }
  if (key in (team.advanced ?? {})) return team.advanced[key]
  return t[key] ?? null
}

/**
 * The Team stats tab's groups: [{ title, rows }], each row { stat, label, home, away, better }
 * with home/away = { value, rank: '', tone: '' } as components/VersusCard.vue shows them.
 * Rows neither team has are left out (the Greek league has no paint or fast-break points).
 */
export function teamStatGroups(box) {
  return TEAM_GROUPS.map((g) => ({
    title: g.title,
    rows: g.rows.flatMap(([key, label, how]) => {
      if (how === 'shots') {
        const text = (side) => shooting(box[side].totals, key)
        if (!text('home') && !text('away')) return []
        const cellOf = (side) => ({ value: text(side) || '–', rank: '', tone: '' })
        return [{ stat: key, label, home: cellOf('home'), away: cellOf('away'), better: null }]
      }
      const home = rawValue(box.home, key)
      const away = rawValue(box.away, key)
      if (home == null && away == null) return []
      const show = (v) => (v == null ? '–' : how === 'count' ? formatNumber(v) : statValue(key, v))
      let better = null
      if (home != null && away != null && home !== away && !NO_BETTER.has(key)) {
        better = (home > away) !== LOWER_IS_BETTER.has(key) ? 'home' : 'away'
      }
      return [{ stat: key, label, home: { value: show(home), rank: '', tone: '' },
        away: { value: show(away), rank: '', tone: '' }, better }]
    }),
  })).filter((g) => g.rows.length)
}
