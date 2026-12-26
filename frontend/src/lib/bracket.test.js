import { describe, expect, it } from 'vitest'
import { bracket, seriesResult } from './bracket.js'

const team = (id) => ({ id, name: `Team ${id}` })
let nextId = 0
/** A played game: teams by number, the day of May 2020, the score. */
const game = (home, away, day, homeScore, awayScore, extra = {}) => ({
  game_id: ++nextId, phase: 'playoffs', round_number: null, status: 'final',
  start_time: new Date(Date.UTC(2020, 4, day, 18)).toISOString(),
  home: team(home), away: team(away), home_score: homeScore, away_score: awayScore, ...extra,
})
/** A series of single wins: '1' the first team won, '2' the second, the home court changing each game. */
const series = (a, b, day, results, extra = {}) => [...results].map((r, i) => {
  const [x, y] = r === '1' ? [80, 70] : [70, 80]
  return i % 2 ? game(b, a, day + i, y, x, extra) : game(a, b, day + i, x, y, extra)
})

const EIGHT = [
  ...series(1, 8, 1, '11'), ...series(4, 5, 1, '212'), ...series(2, 7, 1, '11'), ...series(3, 6, 2, '11'),
  ...series(1, 5, 8, '111'), ...series(3, 2, 8, '2122'),
  ...series(5, 3, 15, '2'), // third place, before the final starts
  ...series(1, 2, 16, '1212'), game(1, 2, 21, 90, 91),
]
const names = (s) => s.teams.map((t) => t.id)

describe('playoff bracket', () => {
  it('works back from the final to the first round', () => {
    const b = bracket(EIGHT)
    expect(b.rounds).toEqual(['Quarterfinals', 'Semifinals', 'Final'])
    expect(b.champion.id).toBe(2)
    expect([names(b.final), seriesResult(b.final), b.final.games.length]).toEqual([[1, 2], [2, 3], 5])
    // Each side of the final comes from the semifinal of the team on that side.
    expect(b.final.from.map(names)).toEqual([[1, 5], [3, 2]])
    expect(b.final.from[1].from.map(names)).toEqual([[3, 6], [2, 7]])
    expect(b.final.from[0].from[0].from).toEqual([null, null])
    expect([names(b.thirdPlace), b.thirdPlace.winner]).toEqual([[5, 3], 1])
  })

  it('uses the NBA\'s names for its rounds', () => {
    expect(bracket(EIGHT.map((g) => ({ ...g, competition: 'nba' }))).rounds).toEqual(
      ['Conference semifinals', 'Conference finals', 'NBA Finals'])
  })

  it('gives scores from the first team\'s side whoever played at home', () => {
    const [first, second] = bracket(EIGHT).final.games
    expect([first.score, second.score]).toEqual([[80, 70], [70, 80]])
  })

  it('decides two legs on total points when the season does', () => {
    const b = bracket([
      game(1, 4, 1, 80, 70), game(4, 1, 8, 75, 70), // 150-145 to team 1
      game(2, 3, 1, 61, 61), game(3, 2, 8, 68, 66), // level, then lost: 127-129
      game(1, 3, 15, 80, 60), game(3, 1, 22, 60, 80),
    ])
    expect(b.final.from.map((s) => [names(s)[s.winner], s.aggregate, seriesResult(s)])).toEqual(
      [[1, true, [150, 145]], [3, true, [127, 129]]])
    expect(seriesResult(b.final)).toEqual([160, 120])
  })

  it('shows a team that skipped the first round, and the play-in apart', () => {
    const b = bracket([
      game(4, 5, 1, 80, 70, { phase: 'play_in' }), game(5, 6, 3, 90, 60, { phase: 'play_in' }),
      ...series(2, 5, 6, '11'), ...series(3, 4, 6, '12') // 1-1: another game decides
        .concat(game(3, 4, 9, 80, 60)),
      ...series(1, 3, 12, '11'), // team 1 had a bye
      ...series(2, 1, 20, '22'),
    ])
    expect(b.playIn.map(names)).toEqual([[4, 5], [5, 6]])
    expect(b.champion.id).toBe(1)
    expect(b.final.from.map((s) => names(s))).toEqual([[2, 5], [1, 3]])
    expect(b.final.from[1].from[0]).toBeNull()
    expect(b.rounds).toEqual(['Quarterfinals', 'Semifinals', 'Final'])
  })

  it('counts games without a result by the gap in the round numbers', () => {
    const rounds = [3, 5, 6]
    const semi = series(1, 4, 1, '121').map((g, i) => ({ ...g, round_number: rounds[i] }))
    const b = bracket([...semi, ...series(2, 3, 1, '11'), ...series(1, 2, 9, '11')])
    expect(b.final.from.map((s) => s.missing)).toEqual([1, 0])
  })

  it('has nothing to show before the playoffs are over', () => {
    expect(bracket([])).toBeNull()
    expect(bracket([game(1, 2, 1, 80, 70, { phase: 'regular_season' })])).toBeNull()
    expect(bracket(EIGHT.slice(0, 9))).toBeNull() // the quarterfinals alone
    expect(bracket([...EIGHT, { ...game(1, 2, 25, null, null), status: 'scheduled' }])).toBeNull()
    expect(bracket(EIGHT, new Date(Date.UTC(2020, 4, 23)))).toBeNull() // the last game was two days ago
  })

  it('shows no bracket when games are missing from it', () => {
    // Team 8 plays on after going out: its first series can't be right.
    expect(bracket([...EIGHT, ...series(8, 2, 28, '1')])).toBeNull()
  })
})
