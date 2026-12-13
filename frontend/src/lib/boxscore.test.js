import { describe, expect, it } from 'vitest'
import {
  boxColumns, boxWinner, cell, didNotPlay, minutesText, periodLabel, shooting, teamStatGroups,
} from './boxscore.js'

const line = {
  minutes: 15.22, points: 14, fg2_made: 5, fg2_attempted: 6, fg3_made: 1, fg3_attempted: 4,
  ft_made: 1, ft_attempted: 2, total_rebounds: 4, plus_minus: 3, pir: 21,
}

describe('box score cells', () => {
  it('shows minutes as a clock', () => {
    expect(minutesText(15.22)).toBe('15:13')
    expect(minutesText(11.23)).toBe('11:14')
    expect(minutesText(26)).toBe('26:00')
    expect(minutesText(null)).toBe('')
  })

  it('shows shooting as made/attempted, field goals being twos plus threes', () => {
    expect(shooting(line, 'fg')).toBe('6/10')
    expect(shooting(line, 'fg3')).toBe('1/4')
    expect(shooting(line, 'ft')).toBe('1/2')
    expect(shooting({}, 'ft')).toBe('')
  })

  it('leaves out columns no player has, such as plus-minus in Greek games', () => {
    const box = (stats) => ({ home: { players: [{ stats }] }, away: { players: [{ stats: {} }] } })
    const withPm = boxColumns(box(line)).map((c) => c.key)
    expect(withPm).toContain('plus_minus')
    expect(withPm).not.toContain('steals')
    const { plus_minus: _, ...greek } = line
    expect(boxColumns(box(greek)).map((c) => c.key)).not.toContain('plus_minus')
  })

  it('formats each cell', () => {
    const columns = Object.fromEntries(boxColumns({ home: { players: [{ stats: line }] }, away: { players: [] } })
      .map((c) => [c.key, c]))
    expect(cell(columns.minutes, line)).toBe('15:13')
    expect(cell(columns.plus_minus, line)).toBe('+3')
    expect(cell(columns.plus_minus, { plus_minus: -4 })).toBe('-4')
    expect(cell(columns.points, line)).toBe('14')
    expect(cell(columns.points, {})).toBe('')
  })
})

describe('box score game', () => {
  it('knows who did not play, the winner and the period names', () => {
    expect(didNotPlay({ stats: {} })).toBe(true)
    expect(didNotPlay({ stats: { minutes: 0 } })).toBe(true)
    expect(didNotPlay({ stats: { minutes: 3.5 } })).toBe(false)
    expect(boxWinner({ home: { score: 97 }, away: { score: 81 } })).toBe('home')
    expect(boxWinner({ home: { score: 80 }, away: { score: 81 } })).toBe('away')
    expect([periodLabel('q1'), periodLabel('ot')]).toEqual(['Q1', 'OT'])
  })
})

describe('the Team stats tab', () => {
  const team = (totals, advanced, players = []) => ({ totals, advanced, players })
  const shots = { fg2_made: 24, fg2_attempted: 33, fg3_made: 11, fg3_attempted: 32, ft_made: 19, ft_attempted: 21 }
  const player = (started, points) => ({ started, stats: { points } })
  const box = {
    home: team({ ...shots, points: 100, total_rebounds: 34, turnovers: 10, paint_points: 40 },
      { possessions: 71.5, off_rating: 139.9, def_rating: 102.1, efg_pct: 62.3 },
      [player(true, 26), player(false, 12), player(false, 7)]),
    away: team({ fg2_made: 20, fg2_attempted: 40, fg3_made: 7, fg3_attempted: 25, ft_made: 12, ft_attempted: 16,
      points: 73, total_rebounds: 30, turnovers: 14, paint_points: 30 },
    { possessions: 71.5, off_rating: 102.1, def_rating: 139.9, efg_pct: 46.9 }, [player(true, 13), player(false, 6)]),
  }
  const rows = Object.fromEntries(teamStatGroups(box).flatMap((g) => g.rows).map((r) => [r.stat, r]))

  it('writes shots as made/attempted and works out the percentages', () => {
    expect([rows.fg.home.value, rows.fg.away.value, rows.fg.better]).toEqual(['35/65', '27/65', null])
    expect([rows.fg_pct.home.value, rows.fg3_pct.away.value, rows.ft_pct.home.value]).toEqual(['53.8%', '28.0%', '90.5%'])
    expect(rows.fg_pct.better).toBe('home')
  })

  it('marks the better side, fewer turnovers and points allowed being better', () => {
    expect([rows.turnovers.better, rows.def_rating.better, rows.possessions.better]).toEqual(['home', 'home', null])
    expect([rows.off_rating.home.value, rows.efg_pct.away.value]).toEqual(['139.9', '46.9%'])
  })

  it('adds bench points when starters are known and leaves out what the game lacks', () => {
    expect([rows.bench_points.home.value, rows.bench_points.away.value]).toEqual(['19', '6'])
    expect(rows.fastbreak_points).toBeUndefined()
    const greek = { home: team({ points: 80 }, {}, [{ started: null, stats: { points: 80 } }]), away: team({ points: 70 }, {}) }
    expect(teamStatGroups(greek).flatMap((g) => g.rows).map((r) => r.stat)).toEqual([])
  })
})
