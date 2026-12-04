import { describe, expect, it } from 'vitest'
import {
  addDays, addMonths, dayKey, dayLabel, fromDayKey, groupByDay, isDayKey, monthGrid, monthLabel, monthRange, nearestDay,
} from './dates.js'
import { byLeague, cardFooter, initials, statusLabel, teamHue, winner } from './scores.js'

// Dates are built in local time, so these tests pass in any time zone.
const at = (y, m, d, h = 0, min = 0) => new Date(y, m - 1, d, h, min).toISOString()

describe('day keys', () => {
  it('round-trips and steps over month and year ends', () => {
    expect(dayKey(fromDayKey('2026-12-05'))).toBe('2026-12-05')
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2027-03-01', -1)).toBe('2027-02-28')
    expect(addMonths('2026-12', 1)).toBe('2027-01')
    expect(addMonths('2027-01', -1)).toBe('2026-12')
  })

  it('checks keys from the address bar', () => {
    expect(isDayKey('2026-12-05')).toBe(true)
    expect(isDayKey('2026-02-30')).toBe(false)
    expect(isDayKey('yesterday')).toBe(false)
    expect(isDayKey(undefined)).toBe(false)
  })

  it('asks for a month from local midnight to the next 1st', () => {
    expect(monthRange('2026-12')).toEqual({ start: at(2026, 12, 1), end: at(2027, 1, 1) })
  })
})

describe('calendar grid', () => {
  it('fills whole weeks from Sunday, greying the days around the month', () => {
    const grid = monthGrid('2026-12') // 1 Dec 2026 is a Tuesday
    expect(grid.length % 7).toBe(0)
    expect(grid.slice(0, 3).map((d) => [d.key, d.inMonth])).toEqual([
      ['2026-11-29', false], ['2026-11-30', false], ['2026-12-01', true]])
    expect(grid.filter((d) => d.inMonth)).toHaveLength(31)
    expect(grid.at(-1)).toEqual({ key: '2027-01-02', day: 2, inMonth: false })
  })

  it('needs no extra week when the month ends on a Saturday', () => {
    const grid = monthGrid('2027-07') // 31 Jul 2027 is a Saturday
    expect(grid.at(-1).key).toBe('2027-07-31')
  })

  it('labels months', () => {
    expect(monthLabel('2026-12')).toBe('December 2026')
  })
})

describe('days with games', () => {
  const games = [
    { id: 'late', start_time: at(2026, 12, 5, 21, 0) },
    { id: 'early', start_time: at(2026, 12, 5, 17, 0) },
    { id: 'next', start_time: at(2026, 12, 8, 19, 30) },
  ]

  it('groups by the local day, in start order', () => {
    const days = groupByDay(games)
    expect(Object.keys(days).sort()).toEqual(['2026-12-05', '2026-12-08'])
    expect(days['2026-12-05'].map((g) => g.id)).toEqual(['early', 'late'])
  })

  it('finds the previous and next game day', () => {
    const days = ['2026-12-08', '2026-12-03', '2026-12-05']
    expect(nearestDay(days, '2026-12-05', 1)).toBe('2026-12-08')
    expect(nearestDay(days, '2026-12-04', -1)).toBe('2026-12-03')
    expect(nearestDay(days, '2026-12-08', 1)).toBeNull()
  })

  it('says today, yesterday and tomorrow, and the year only when it differs', () => {
    expect(dayLabel('2026-12-04', '2026-12-04')).toBe('Today')
    expect(dayLabel('2026-12-03', '2026-12-04')).toBe('Yesterday')
    expect(dayLabel('2026-12-05', '2026-12-04')).toBe('Tomorrow')
    expect(dayLabel('2026-12-08', '2026-12-04')).toBe('Tuesday, December 8')
    expect(dayLabel('2025-12-08', '2026-12-04')).toBe('Monday, December 8, 2025')
  })
})

describe('game cards', () => {
  const game = (extra) => ({
    competition: 'euroleague', start_time: at(2026, 12, 5, 19, 45), time_confirmed: true, status: 'scheduled',
    home_score: null, away_score: null, phase: 'regular_season', round_number: 15, venue: null, ...extra,
  })

  it('shows the state or the local start time', () => {
    expect(statusLabel(game())).toBe('19:45')
    expect(statusLabel(game({ time_confirmed: false }))).toBe('Time TBA')
    expect(statusLabel(game({ status: 'final' }))).toBe('Final')
    expect(statusLabel(game({ status: 'in_progress' }))).toBe('In progress')
    expect(statusLabel(game({ status: 'awaiting_result' }))).toBe('Result pending')
  })

  it('marks the winner of final games only', () => {
    expect(winner(game({ status: 'final', home_score: 80, away_score: 85 }))).toBe('away')
    expect(winner(game({ status: 'final', home_score: 90, away_score: 85 }))).toBe('home')
    expect(winner(game())).toBeNull()
  })

  it('makes badge initials and steady colors', () => {
    expect(initials('Real Madrid')).toBe('RM')
    expect(initials('Olympiacos')).toBe('OLY')
    expect(initials('PAOK')).toBe('PAOK')
    expect(initials('FC Bayern Munich')).toBe('FBM')
    expect(initials('Anadolu Efes Istanbul')).toBe('AEI')
    expect(teamHue('Real Madrid')).toBe(teamHue('Real Madrid'))
    expect(teamHue('Real Madrid')).toBeGreaterThanOrEqual(0)
  })

  it('writes the footer from phase, round and venue', () => {
    expect(cardFooter(game({ venue: 'PAOK SPORTS ARENA' }))).toBe('Round 15 · PAOK SPORTS ARENA')
    expect(cardFooter(game({ phase: 'playoffs', round_number: 2 }))).toBe('Playoffs · Round 2')
    expect(cardFooter(game({ round_number: null }))).toBe('')
  })

  it('groups games by league in the sidebar order', () => {
    const groups = byLeague([game({ competition: 'greek_league' }), game(), game({ competition: 'greek_league' })])
    expect(groups.map((g) => [g.league.id, g.games.length])).toEqual([['euroleague', 1], ['greek_league', 2]])
  })
})
