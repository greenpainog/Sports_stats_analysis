import { describe, expect, it } from 'vitest'
import { cornerY, courtOf, lineCells, lineFor, periodOptions, placed, shotCounts, shotsIn, threePointPath } from './shotchart.js'

const line = (stats) => ({ minutes: 0, points: 0, total_rebounds: 0, assists: 0, fg2_made: 0, fg2_attempted: 0,
  fg3_made: 0, fg3_attempted: 0, ft_made: 0, ft_attempted: 0, ...stats })
const game = {
  stats: { minutes: 20.68, points: 14, total_rebounds: 5, assists: 0, fg2_made: 3, fg2_attempted: 6, fg3_made: 2,
    fg3_attempted: 3, ft_made: 2, ft_attempted: 2, plus_minus: 9, pir: 15 },
  periods: [
    { period: 1, stats: line({ minutes: 10, points: 7, fg2_made: 1, fg2_attempted: 3, fg3_made: 1, fg3_attempted: 1, ft_made: 2, ft_attempted: 2 }) },
    { period: 2, stats: line({ minutes: 0.68 }) },
    { period: 3, stats: line({ minutes: 10, points: 7, fg2_made: 2, fg2_attempted: 3, fg3_made: 1, fg3_attempted: 2 }) },
    { period: 4, stats: line({}) },
    { period: 5, stats: line({ minutes: 5, points: 3, fg3_made: 1, fg3_attempted: 1 }) },
  ],
  shots: [
    { x: 0, y: 50, value: 2, made: true, period: 1 }, { x: 600, y: 300, value: 3, made: false, period: 3 },
    { x: -100, y: 700, value: 3, made: true, period: 5 },
  ],
}

describe('quarters', () => {
  it('offers All, the four quarters and OT when there was one', () => {
    expect(periodOptions(game.periods).map((o) => o.label)).toEqual(['All', 'Q1', 'Q2', 'Q3', 'Q4', 'OT'])
    expect(periodOptions(game.periods.slice(0, 4)).map((o) => o.label)).toEqual(['All', 'Q1', 'Q2', 'Q3', 'Q4'])
    expect(periodOptions([])).toEqual([]) // Greek league: no buttons
  })
  it('gives the box score line for All and the quarter line otherwise', () => {
    expect(lineFor(game, 'all')).toBe(game.stats)
    expect(lineFor(game, 3)).toMatchObject({ points: 7, fg3_attempted: 2 })
    expect(lineFor(game, 'ot')).toMatchObject({ points: 3, minutes: 5 })
  })
  it('shows +/- and PIR for the whole game only', () => {
    const all = lineCells(game.stats, 'all')
    expect(all.map((c) => `${c.label} ${c.value}`)).toEqual([
      'MIN 20:41', 'PTS 14', 'REB 5', 'AST 0', 'STL 0', 'BLK 0', 'TOV 0', 'FG 5/9', '3P 2/3', 'FT 2/2', '+/- +9', 'PIR 15'])
    expect(lineCells(lineFor(game, 1), 1).map((c) => c.label)).not.toContain('PIR')
    expect(lineCells(lineFor(game, 4), 4).find((c) => c.label === 'MIN').value).toBe('0:00')
  })
})

describe('shot chart', () => {
  it('sets shots from the same spot side by side, within the rounding of the NBA\'s whole feet', () => {
    const [first, other, second] = placed([{ x: 0, y: 30 }, { x: 61, y: 30 }, { x: 0, y: 30 }])
    expect([first.px, first.py, other.px]).toEqual([0, 30, 61])
    expect(Math.hypot(second.px, second.py - 30)).toBeCloseTo(15)
  })
  it('filters shots by period and counts them', () => {
    expect(shotsIn(game.shots, 'all')).toHaveLength(3)
    expect(shotsIn(game.shots, 3)).toEqual([game.shots[1]])
    expect(shotsIn(game.shots, 'ot')).toEqual([game.shots[2]])
    expect(shotCounts(game.shots)).toEqual({ made: 2, missed: 1, threesMade: 1, threes: 2 })
  })
  it('draws the three-point line from the corners round the arc', () => {
    expect(Math.round(cornerY(courtOf('euroleague')))).toBe(142)
    expect(Math.round(cornerY(courtOf('nba')))).toBe(273) // the NBA's corners are longer
    expect(threePointPath(courtOf('euroleague'))).toMatch(/^M -660 -157.5 L -660 141\.\d+ A 675 675 0 0 0 660 141\.\d+ L 660 -157.5$/)
  })
})
