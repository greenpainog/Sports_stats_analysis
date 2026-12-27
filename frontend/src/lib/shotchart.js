// The box score popup: one player's game by quarter, and his shots on a half court.
// Court sizes in cm, in the shot list's own coordinates: the basket at (0, 0), x sideways,
// y towards half court; FIBA's baseline is 157.5 cm behind the basket, the NBA's 160.
import { minutesText, shooting } from './boxscore.js'
import { formatNumber } from './stats.js'

const FIBA = {
  shown: 900, // from the baseline: nearly every shot is inside; the rare longer one is pinned to the edge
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

const NBA = {
  shown: 1130, // threes from 9 m are common
  halfWidth: 762,
  baseline: -160,
  halfCourt: 1272.5,
  three: { radius: 724, side: 670.5 }, // 23 ft 9 in, and 22 ft in the corners
  paint: { halfWidth: 244, front: 419 }, // 16 ft wide, 19 ft deep
  freeThrowCircle: 183,
  restricted: 122,
  rim: 22.9,
  backboard: { y: -38, halfWidth: 91.5 },
  centerCircle: 183,
}

/** A league's court. */
export const courtOf = (competition) => (competition === 'nba' ? NBA : FIBA)

/** Where the corner three's straight line meets the arc (y): about 1.4 m in front of the basket (NBA: 2.7). */
export const cornerY = (court) => Math.sqrt(court.three.radius ** 2 - court.three.side ** 2)

/**
 * The shots with a place to draw them ({ px, py }). The NBA's spots are in whole feet, so several of a player's
 * can be the same: those after the first go around it, closer than the rounding, to be seen one by one.
 */
export function placed(shots) {
  const seen = new Map()
  return shots.map((s) => {
    const key = `${s.x}/${s.y}`
    const n = seen.get(key) ?? 0
    seen.set(key, n + 1)
    const angle = n * 2.4
    const away = 15 * Math.sqrt(n)
    return { ...s, px: s.x + away * Math.cos(angle), py: s.y + away * Math.sin(angle) }
  })
}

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
export function threePointPath(court) {
  const { radius, side } = court.three
  const y = cornerY(court)
  return `M ${-side} ${court.baseline} L ${-side} ${y} A ${radius} ${radius} 0 0 0 ${side} ${y} L ${side} ${court.baseline}`
}
