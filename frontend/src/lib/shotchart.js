// The box score popup: one player's game by quarter, and his shots on a half court.
// Court sizes are FIBA's, in cm, in the shot list's own coordinates: the basket at
// (0, 0), x sideways, y towards half court; the baseline is 157.5 cm behind the basket.
import { minutesText, shooting } from './boxscore.js'
import { formatNumber } from './stats.js'

export const COURT = {
  halfWidth: 750,
  baseline: -157.5,
  halfCourt: 1242.5, // 14 m from the baseline
  three: { radius: 675, side: 660 }, // the arc, and the straight lines 0.9 m from the sidelines
  paint: { halfWidth: 245, front: 422.5 }, // 4.9 m wide, 5.8 m deep
  freeThrowCircle: 180,
  restricted: 125,
  rim: 22.5,
  backboard: { y: -37.5, halfWidth: 90 },
  centerCircle: 180,
}

/** Where the corner three's straight line meets the arc (y), about 1.4 m in front of the basket. */
export const cornerY = Math.sqrt(COURT.three.radius ** 2 - COURT.three.side ** 2)

/** The quarter buttons for a game: All, Q1-Q4, and OT when there was one. */
export function periodOptions(periods) {
  if (!periods?.length) return []
  const options = [{ id: 'all', label: 'All' }, ...[1, 2, 3, 4].map((q) => ({ id: q, label: `Q${q}` }))]
  if (periods.some((p) => p.period >= 5)) options.push({ id: 'ot', label: 'OT' })
  return options
}

const inPeriod = (period, wanted) => wanted === 'all' || (wanted === 'ot' ? period >= 5 : period === wanted)

/** The shots of the chosen period ('all', 1-4 or 'ot'). */
export const shotsIn = (shots, wanted) => shots.filter((s) => inPeriod(s.period, wanted))

/** His line for the chosen period: the box score for 'all', else the quarter lines added up. */
export function lineFor(game, wanted) {
  if (wanted === 'all') return game.stats
  const line = {}
  for (const p of game.periods.filter((p) => inPeriod(p.period, wanted))) {
    for (const [stat, value] of Object.entries(p.stats)) line[stat] = (line[stat] ?? 0) + value
  }
  return line
}

/** The popup's stat boxes. PIR (the NBA: EFF) and +/- exist for the whole game only (the box score has them). */
export function lineCells(line, wanted, competition) {
  const cells = [
    { label: 'MIN', value: line.minutes === null ? '–' : line.minutes ? minutesText(line.minutes, competition) : competition === 'nba' ? '0' : '0:00' },
    { label: 'PTS', value: formatNumber(line.points ?? 0), strong: true },
    { label: 'REB', value: formatNumber(line.total_rebounds ?? 0) },
    { label: 'AST', value: formatNumber(line.assists ?? 0) },
    { label: 'STL', value: formatNumber(line.steals ?? 0) },
    { label: 'BLK', value: formatNumber(line.blocks ?? 0) },
    { label: 'TOV', value: formatNumber(line.turnovers ?? 0) },
    { label: 'FG', value: shooting(withZeros(line), 'fg') },
    { label: '3P', value: shooting(withZeros(line), 'fg3') },
    { label: 'FT', value: shooting(withZeros(line), 'ft') },
  ]
  if (wanted === 'all') {
    if (line.plus_minus != null) cells.push({ label: '+/-', value: `${line.plus_minus > 0 ? '+' : ''}${formatNumber(line.plus_minus)}` })
    if (line.pir != null) cells.push({ label: 'PIR', value: formatNumber(line.pir) })
    if (line.efficiency != null) cells.push({ label: 'EFF', value: formatNumber(line.efficiency) })
  }
  return cells
}

function withZeros(line) {
  const keys = ['fg2_made', 'fg2_attempted', 'fg3_made', 'fg3_attempted', 'ft_made', 'ft_attempted']
  return { ...line, ...Object.fromEntries(keys.map((k) => [k, line[k] ?? 0])) }
}

/** "5/9 FG · 2/4 3P" style counts of the shots shown. */
export function shotCounts(shots) {
  const made = shots.filter((s) => s.made).length
  const threes = shots.filter((s) => s.value === 3)
  return { made, missed: shots.length - made, threesMade: threes.filter((s) => s.made).length, threes: threes.length }
}

/** The SVG path of the three-point line: corner, arc, corner. */
export function threePointPath() {
  const { radius, side } = COURT.three
  return `M ${-side} ${COURT.baseline} L ${-side} ${cornerY} A ${radius} ${radius} 0 0 0 ${side} ${cornerY} L ${side} ${COURT.baseline}`
}
