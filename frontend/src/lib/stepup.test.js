import { describe, expect, it } from 'vitest'
import {
  STEP_UP_COLUMNS, absentChoices, absentSummary, defaultAbsent, leagueChoices, stepUpRows, teamSummary,
} from './stepup.js'

const values = (fga, points, extra = {}) => ({
  points, fg2_made: 0, fg2_attempted: fga, fg3_made: 0, fg3_attempted: 0, ft_made: 0, ft_attempted: 0,
  total_rebounds: 0, assists: 0, steals: 0, blocks: 0, turnovers: 0, fg_attempted: fga, ...extra,
})
const line = (games, minutes, fga, points, share, extra) => ({ games, minutes, values: values(fga, points, extra), shot_share: share })

const DATA = {
  team: { id: 1, name: 'Olympiacos' },
  player: { id: 9, name: 'Sasha Vezenkov' },
  season: '2026-27',
  competition: 'all',
  seasons: ['2026-27', '2025-26'],
  leagues: ['euroleague', 'greek_league'],
  absent: line(24, 27.4, 12, 18.9, 18.7, { ft_attempted: 4, total_rebounds: 5.6, assists: 1 }),
  missed: {
    games: 1,
    note: null,
    team_with: { games: 24, wins: 20, losses: 4, points_for: 88.5, points_against: 77.9 },
    team_without: { games: 1, wins: 0, losses: 1, points_for: 76, points_against: 83 },
    teammates: [
      { player: { id: 2, name: 'Evan Fournier' }, position: 'Guard', small_sample: true,
        with_him: line(17, 26.5, 12.2, 15.5, 18.6), without_him: line(1, 32.2, 15, 21, 30) },
      { player: { id: 3, name: 'Kid' }, position: null, small_sample: true,
        with_him: null, without_him: line(1, 10, 2, 4, 4) },
    ],
  },
  on_floor: {
    games: 15,
    note: null,
    team_with: { games: 15, minutes: 411.1, points_for: 931, points_against: 803, off_rating: 122.3, def_rating: 105.4, net_rating: 16.8 },
    team_without: { games: 15, minutes: 203.8, points_for: 432, points_against: 416, off_rating: 115.2, def_rating: 110.9, net_rating: 4.3 },
    teammates: [
      { player: { id: 4, name: 'Mbaye Ndiaye' }, position: 'Forward', small_sample: false,
        with_him: line(10, 55.7, 6.5, 15.1, 10.1), without_him: line(15, 190.4, 12.6, 19.3, 19.2) },
    ],
  },
}

describe('stepUpRows', () => {
  it('shows the number without him and the change from with him', () => {
    const [fournier, kid] = stepUpRows(DATA.missed, 'missed')
    expect(fournier.cells.fg_attempted).toMatchObject({ text: '15.0', change: '+2.8', up: true, down: false })
    expect(fournier.cells.minutes).toMatchObject({ text: '32.2', change: '+5.7' })
    expect(fournier.cells.shot_share).toMatchObject({ text: '30.0%', change: '+11.4%' })
    expect(fournier.cells.fg_attempted.title).toBe('Field-goal attempts (2PA + 3PA) per game: 15.0 without him, 12.2 with him')
    expect(fournier).toMatchObject({ games: 1, small: true, gamesTitle: '1 game(s) without him, 17 with him' })
    expect(Object.keys(fournier.cells)).toEqual(STEP_UP_COLUMNS.map((c) => c.key))
    // Never played with him: no change, and the title says so.
    expect(kid.cells.points).toMatchObject({ text: '4.0', change: null })
    expect(kid.cells.points.title).toContain('never with him')
  })

  it('gives minutes in all, without a change, when he sat', () => {
    const [ndiaye] = stepUpRows(DATA.on_floor, 'on_floor')
    expect(ndiaye.cells.minutes).toMatchObject({ text: '190.4', change: null })
    expect(ndiaye.cells.minutes.title).toBe('190.4 minutes on the floor with him on the bench, 55.7 with him on the floor')
    expect(ndiaye.cells.points).toMatchObject({ text: '19.3', change: '+4.2' })
    expect(ndiaye.cells.points.title).toContain('per 40 minutes')
  })

  it('marks a drop', () => {
    const view = { teammates: [{ ...DATA.missed.teammates[0], without_him: line(1, 20, 9, 8, 12) }] }
    expect(stepUpRows(view, 'missed')[0].cells.fg_attempted).toMatchObject({ change: '−3.2', up: false, down: true })
  })
})

describe('sentences', () => {
  it('says what he gives the team', () => {
    expect(absentSummary(DATA)).toBe('Sasha Vezenkov, 2026-27: 24 games, 27.4 min, 18.9 pts, 12.0 FGA (18.7% of the '
      + "team's shots), 4.0 FTA, 5.6 reb, 1.0 ast per game.")
    expect(absentSummary({ ...DATA, absent: null })).toBe('Sasha Vezenkov played no 2026-27 games for them in these leagues.')
  })

  it('compares the team with and without him', () => {
    expect(teamSummary(DATA.missed, 'missed', 'Olympiacos')).toBe('Olympiacos in the games he missed: 0-1, 76.0 scored '
      + 'and 83.0 allowed per game. With him: 20-4, 88.5 scored and 77.9 allowed per game.')
    expect(teamSummary(DATA.on_floor, 'on_floor', 'Olympiacos')).toBe('Olympiacos with him on the bench: 203.8 minutes, '
      + 'net +4.3 (115.2 scored, 110.9 allowed per 100 possessions). With him on the floor: 411.1 minutes, net +16.8 '
      + '(122.3 scored, 105.4 allowed per 100 possessions).')
    expect(teamSummary({ team_without: null }, 'missed', 'Olympiacos')).toBeNull()
  })
})

describe('choices', () => {
  const team = {
    injuries: [
      { player: { id: 9, name: 'Sasha Vezenkov' }, status: 'out' },
      { player: { id: 5, name: 'Moustapha Fall' }, status: 'probable' },
    ],
    players: [
      { player: { id: 2, name: 'Evan Fournier' }, averages: { per_game: { minutes: 26 } } },
      { player: { id: 9, name: 'Sasha Vezenkov' }, averages: { per_game: { minutes: 27 } } },
      { player: { id: 4, name: 'Mbaye Ndiaye' }, averages: { per_game: { minutes: 17 } } },
    ],
  }

  it('lists the injury report first, then the roster by minutes', () => {
    expect(absentChoices(team, { out: 'Out', probable: 'Probable' })).toEqual([
      { id: 9, name: 'Sasha Vezenkov', status: 'out', label: 'Out' },
      { id: 5, name: 'Moustapha Fall', status: 'probable', label: 'Probable' },
      { id: 2, name: 'Evan Fournier', status: null, label: null },
      { id: 4, name: 'Mbaye Ndiaye', status: null, label: null },
    ])
  })

  it('starts with a player who may miss the game, never a probable one', () => {
    expect(defaultAbsent(team)).toBe(9)
    expect(defaultAbsent({ ...team, injuries: [team.injuries[1]] })).toBeNull()
    expect(defaultAbsent({ players: [] })).toBeNull()
  })

  it('offers each league he played in', () => {
    expect(leagueChoices(DATA)).toEqual([{ id: 'all', label: 'All leagues' }, { id: 'euroleague', label: 'EL' },
      { id: 'greek_league', label: 'GBL' }])
  })
})
