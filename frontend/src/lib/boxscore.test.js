import { describe, expect, it } from 'vitest'
import { boxColumns, boxWinner, cell, didNotPlay, minutesText, periodLabel, shooting } from './boxscore.js'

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
