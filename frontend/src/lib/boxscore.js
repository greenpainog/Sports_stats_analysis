// The box score page: turning a GET /games/{id}/boxscore answer into table cells.
import { formatNumber } from './stats.js'

/** Decimal minutes as the box score clock: 15.22 -> '15:13', 26 -> '26:00'. */
export function minutesText(minutes) {
  if (minutes == null) return ''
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
const COLUMNS = [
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
  return COLUMNS.filter((c) => lines.some((s) => s[c.needs ?? c.key] != null))
}

/** One cell's text. */
export function cell(column, stats) {
  if (column.value) return column.value(stats)
  return stats[column.key] == null ? '' : formatNumber(stats[column.key])
}

/** True when a listed player didn't get on the floor (shown as "Did not play"). */
export const didNotPlay = (player) => !player.stats.minutes

export const periodLabel = (period) => (period === 'ot' ? 'OT' : period.toUpperCase())

/** 'home', 'away' or null. */
export function boxWinner(box) {
  const { home, away } = box
  if (home.score == null || away.score == null || home.score === away.score) return null
  return home.score > away.score ? 'home' : 'away'
}
