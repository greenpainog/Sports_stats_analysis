import { describe, expect, it } from 'vitest'
import { gameRounds, gameTeams, groupTitle, performanceLine, performanceStats, record, signed, stripGames, zone, zonesOf } from './league.js'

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

describe('games by round', () => {
  const game = (id, month, day, phase, round, home = 1, away = 2) => ({
    id, start_time: at(2027, month, day), phase, round_number: round,
    home: { id: home, name: `Team ${home}` }, away: { id: away, name: `Team ${away}` } })
  const games = [
    game('p2', 5, 24, 'playoffs', null), game('r1b', 1, 6, 'regular_season', 1), game('r1a', 1, 5, 'regular_season', 1),
    game('late', 1, 20, 'regular_season', 1), // put off: still in its own round
    game('r2', 1, 12, 'regular_season', 2, 3, 1), game('p1', 5, 20, 'playoffs', null),
  ]

  it('puts the last round and its last game first for the match history', () => {
    const rounds = gameRounds(games, { latest: true })
    expect(rounds.map((r) => r.title)).toEqual(['Playoffs', 'Round 2', 'Round 1'])
    expect(rounds.map((r) => r.days)).toEqual(['May 20 – May 24', 'Jan 12', 'Jan 5 – Jan 20'])
    expect(rounds.map((r) => r.games.map((g) => g.id))).toEqual([['p2', 'p1'], ['r2'], ['late', 'r1b', 'r1a']])
  })

  it('goes forward for the schedule, and names later phases with their round', () => {
    expect(gameRounds(games).map((r) => r.games[0].id)).toEqual(['r1a', 'r2', 'p1'])
    expect(gameRounds([game('f', 5, 30, 'final_four', 47)])[0].title).toBe('Final Four · Round 47')
    expect(gameRounds([])).toEqual([])
  })

  it('goes by day for the NBA, which has no rounds', () => {
    const nba = [game('a', 12, 5, 'regular_season', null), game('b', 12, 5, 'regular_season', null),
      game('c', 12, 7, 'cup_final', null)].map((g) => ({ ...g, competition: 'nba' }))
    expect(gameRounds(nba).map((d) => [d.title, d.games.length])).toEqual([['Sun, Dec 5', 2], ['NBA Cup final · Tue, Dec 7', 1]])
    expect(gameRounds(nba, { latest: true }).map((d) => d.games.map((g) => g.id))).toEqual([['c'], ['b', 'a']])
  })

  it('lists each team once, by name', () => {
    expect(gameTeams(games).map((t) => t.name)).toEqual(['Team 1', 'Team 2', 'Team 3'])
  })
})

describe('performances', () => {
  it('describes a line from the player\'s side, with the game\'s other stats', () => {
    const line = {
      team: { name: 'Paris' }, opponent: { name: 'Bayern' }, home: false, team_score: 87, opponent_score: 77,
      stats: { points: 22, pir: 25, total_rebounds: 4, assists: 11, minutes: 26.4 },
    }
    expect(performanceLine(line, 'assists')).toEqual({
      matchup: 'at Bayern', result: 'W 87-77', also: '22 PTS · 25 PIR · 4 REB',
    })
    expect(performanceLine({ ...line, stats: { points: 22, efficiency: 30 } }, 'points', 'nba')).toEqual({
      matchup: '@ Bayern', result: 'W 87-77', also: '30 EFF' })
    expect(performanceStats('nba').map((s) => s.key)).toEqual(['points', 'efficiency', 'total_rebounds', 'assists'])
    expect(performanceStats('eurocup')[1].key).toBe('pir')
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

  it('follows the format of the season shown', () => {
    expect(zonesOf('euroleague', '2023-24')).toEqual(['playoffs', 'play-in'])
    expect([8, 9].map((rank) => zone('euroleague', rank, '2018-19'))).toEqual(['playoffs', null])
    expect(zonesOf('euroleague', '2012-13')).toEqual([]) // groups
    expect(zonesOf('euroleague', '2019-20')).toEqual([]) // stopped: no playoffs
    expect(zone('greek_league', 8, '2007-08')).toBe('playoffs')
    expect(zonesOf('greek_league', '2019-20')).toEqual([])
    expect([6, 10, 11].map((rank) => zone('nba', rank, '2025-26'))).toEqual(['playoffs', 'play-in', null])
  })

  it('names the groups', () => {
    expect([groupTitle('eurocup', 'A'), groupTitle('nba', 'East'), groupTitle('euroleague', null)]).toEqual(
      ['Group A', 'Eastern Conference', ''])
  })

  it('formats records and differences', () => {
    expect(record(11, 3)).toBe('11-3')
    expect([signed(128), signed(-8), signed(0)]).toEqual(['+128', '-8', '0'])
  })
})
