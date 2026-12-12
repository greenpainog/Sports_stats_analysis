import { describe, expect, it } from 'vitest'
import {
  averageCells, averagesOf, bioFacts, gameRows, logSeasons, nextGameLine, seasonRows, splits, versusLine,
} from './player.js'

const team = (id, name) => ({ id, name, image: null })
const game = (id, day, competition, venue, us, them, stats) => ({
  game_id: id, start_time: `${day}T19:00:00Z`, competition, season: '2026-27', team: team(1, 'Alpha'),
  opponent: team(2, 'Beta'), venue, team_score: us, opponent_score: them, started: true, stats,
})
// Newest first, like the API. The Greek game has no plus_minus.
const games = [
  game(3, '2026-12-02', 'euroleague', 'away', 70, 80,
    { points: 20, total_rebounds: 4, assists: 3, minutes: 30.5, fg2_made: 5, fg2_attempted: 8, fg3_made: 2, fg3_attempted: 6,
      ft_made: 4, ft_attempted: 4, plus_minus: -6, pir: 15 }),
  game(2, '2026-11-20', 'greek_league', 'home', 90, 60,
    { points: 10, total_rebounds: 2, minutes: 20, fg2_made: 2, fg2_attempted: 4, fg3_made: 2, fg3_attempted: 4,
      ft_made: 0, ft_attempted: 0, plus_minus: null, pir: 12 }),
  game(1, '2026-11-10', 'euroleague', 'home', 85, 80,
    { points: 0, total_rebounds: 0, minutes: 0, fg2_made: 0, fg2_attempted: 0, fg3_made: 0, fg3_attempted: 0,
      ft_made: 0, ft_attempted: 0, plus_minus: 4, pir: 0 }),
]

describe('bio', () => {
  it('lists the facts it has, with age and birth day', () => {
    const facts = bioFacts({ position: 'Forward', jersey: '14', height_cm: 206, weight_kg: 102, birth_date: '1995-08-06',
      age: 31, birth_country: 'Cyprus', country: 'Greece' })
    expect(facts.map((f) => `${f.label}: ${f.value}`)).toEqual([
      'Position: Forward', 'Number: #14', 'Height: 206 cm', 'Weight: 102 kg', 'Age: 31 (born 6 Aug 1995)',
      'Nationality: Greece', 'Born in: Cyprus'])
  })
  it('is empty for a Greek-league-only player', () => {
    expect(bioFacts({ position: null, jersey: null, height_cm: null, weight_kg: null, birth_date: null, age: null,
      birth_country: null, country: null })).toEqual([])
  })
})

describe('game log', () => {
  const rows = gameRows(games)
  it('shows league, opponent, result and the line', () => {
    expect(rows[0]).toMatchObject({ id: 3, league: 'EL', at: 'at', result: 'L 70-80', won: false, date: '2 Dec 2026' })
    expect(rows[0].cells).toMatchObject({ minutes: '30:30', points: '20', fg: '7/14', fg3: '2/6', ft: '4/4', plus_minus: '-6' })
    expect(rows[2].cells.plus_minus).toBe('+4')
  })
  it('shows a dash for what a league does not record', () => {
    expect(rows[1].league).toBe('GBL')
    expect(rows[1].cells.plus_minus).toBe('–')
  })
})

describe('averages and splits', () => {
  it('averages a stat only over the games that recorded it', () => {
    const avg = averagesOf(games)
    expect(avg).toMatchObject({ games: 3, wins: 2, losses: 1 })
    expect(avg.per_game.points).toBe(10)
    expect(avg.per_game.plus_minus).toBe(-1)  // (-6 + 4) / 2: the Greek game isn't a 0
    expect(avg.shooting.fg_pct).toEqual({ made: 11, attempted: 22, pct: 50 })
    expect(averageCells(avg)).toMatchObject({ games: '3', record: '2-1', points: '10.0', fg_pct: '50.0', plus_minus: '-1.0' })
  })
  it('splits by location, result, league and month', () => {
    const groups = splits(games)
    expect(groups.map((g) => g.title)).toEqual(['Overall', 'Location', 'Result', 'League', 'Month'])
    const rows = Object.fromEntries(groups.flatMap((g) => g.rows.map((r) => [r.label, r.cells.games])))
    expect(rows).toEqual({ 'All games': '3', Home: '2', Away: '1', Wins: '2', Losses: '1', Euroleague: '2',
      'Greek League': '1', 'December 2026': '1', 'November 2026': '2' })
  })
  it('has no League group for one league', () => {
    expect(splits(games.filter((g) => g.competition === 'euroleague')).map((g) => g.title)).not.toContain('League')
  })
})

describe('seasons and next game', () => {
  const avg = averagesOf(games)
  const page = {
    seasons: [{ competition: 'euroleague', season: '2026-27', teams: [team(1, 'Alpha')], averages: avg },
      { competition: 'greek_league', season: '2026-27', teams: [team(1, 'Alpha')], averages: avg },
      { competition: 'euroleague', season: '2025-26', teams: [team(5, 'Gamma'), team(1, 'Alpha')], averages: avg }],
    career: [{ competition: 'euroleague', season: 'career', teams: [], averages: avg }],
  }
  it('lists seasons, then career rows', () => {
    expect(seasonRows(page).map((r) => [r.label, r.league, r.teams, r.career])).toEqual([
      ['2026-27', 'EL', 'Alpha', false], ['2026-27', 'GBL', 'Alpha', false], ['2025-26', 'EL', 'Gamma, Alpha', false],
      ['Career', 'EL', '', true]])
    expect(logSeasons(page)).toEqual(['2026-27', '2025-26'])
  })
  it('describes the next game and his record against that team', () => {
    const next = { competition: 'euroleague', start_time: '2026-12-11T19:15:00Z', time_confirmed: false, venue: 'away',
      opponent: team(2, 'Beta'), versus: avg }
    expect(nextGameLine(next)).toBe('Fri 11 Dec, time to be confirmed · Euroleague · at Beta')
    expect(versusLine(next)).toBe(
      'In 3 games against them: 10.0 points, 2.0 rebounds, 3.0 assists per game; his team went 2-1.')
    expect(versusLine({ ...next, versus: null })).toBe(null)
  })
})
