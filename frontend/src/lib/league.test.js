import { describe, expect, it } from 'vitest'
import { performanceLine, record, roundHeading, signed, stripGames, zone, zonesOf } from './league.js'

// Dates are built in local time, so these tests pass in any time zone.
const at = (y, m, d, h = 19) => new Date(y, m - 1, d, h).toISOString()

describe('games strip', () => {
  const game = (id, day, status) => ({ id, start_time: at(2026, 12, day), status })
  const games = [
    game('next2', 10, 'scheduled'), game('old', 1, 'final'), game('late', 4, 'final'),
    game('pending', 5, 'awaiting_result'), game('next1', 9, 'scheduled'), game('mid', 3, 'final'),
  ]

  it('puts the latest results first, then the games not finished yet, each oldest first', () => {
    const { played, coming } = stripGames(games)
    expect(played.map((g) => g.id)).toEqual(['old', 'mid', 'late'])
    expect(coming.map((g) => g.id)).toEqual(['pending', 'next1', 'next2'])
  })

  it('keeps only the most recent results and the soonest games', () => {
    const { played, coming } = stripGames(games, 2)
    expect(played.map((g) => g.id)).toEqual(['mid', 'late'])
    expect(coming.map((g) => g.id)).toEqual(['pending', 'next1'])
  })
})

describe('performances', () => {
  const round = { phase: 'regular_season', round_number: 15, games_played: 7, games_in_round: 10 }

  it('says how much of the round is played', () => {
    expect(roundHeading(round)).toBe('Round 15 · 7 of 10 games played')
    expect(roundHeading({ ...round, games_played: 10 })).toBe('Round 15 · all 10 games played')
  })

  it('gives the dates when there are no round numbers', () => {
    const playoffs = { phase: 'playoffs', round_number: null, games_played: 2, games_in_round: null,
      first_game: at(2027, 5, 20), last_game: at(2027, 5, 24) }
    expect(roundHeading(playoffs)).toBe('Playoffs · May 20 – May 24')
    expect(roundHeading({ ...playoffs, last_game: playoffs.first_game })).toBe('Playoffs · May 20')
  })

  it('describes a line from the player\'s side, with the game\'s other stats', () => {
    const line = {
      team: { name: 'Paris' }, opponent: { name: 'Bayern' }, home: false, team_score: 87, opponent_score: 77,
      stats: { points: 22, pir: 25, total_rebounds: 4, assists: 11, minutes: 26.4 },
    }
    expect(performanceLine(line, 'assists')).toEqual({
      matchup: 'at Bayern', result: 'W 87-77', also: '22 PTS · 25 PIR · 4 REB',
    })
    expect(performanceLine({ ...line, home: true, team_score: 70 }, 'points').result).toBe('L 70-77')
  })
})

describe('standings', () => {
  it('marks the playoff and play-in places of leagues with a known format', () => {
    expect([1, 6, 7, 10, 11].map((rank) => zone('euroleague', rank))).toEqual(
      ['playoffs', 'playoffs', 'play-in', 'play-in', null])
    expect([8, 9].map((rank) => zone('greek_league', rank))).toEqual(['playoffs', null])
    expect(zone('eurocup', 1)).toBeNull()
    expect(zonesOf('euroleague')).toEqual(['playoffs', 'play-in'])
    expect(zonesOf('eurocup')).toEqual([])
  })

  it('formats records and differences', () => {
    expect(record(11, 3)).toBe('11-3')
    expect([signed(128), signed(-8), signed(0)]).toEqual(['+128', '-8', '0'])
  })
})
