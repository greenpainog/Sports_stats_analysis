// What the NBA's box score, team and player pages do differently.
import { describe, expect, it } from 'vitest'
import { boxColumns, cell, didNotPlay } from './boxscore.js'
import { gameRows as playerGames, seasonRows, splits } from './player.js'
import { lineCells } from './shotchart.js'
import { firstSeason, hasPreviews, leagueColumns } from './stats.js'
import { GAME_COLUMNS, gameRows, historyRows, placeLine } from './team.js'

describe('box score', () => {
  const player = (stats) => ({ stats })
  const box = (competition) => ({ competition, away: { players: [] },
    home: { players: [player({ minutes: 34, efficiency: 30, pir: competition === 'nba' ? null : 30 })] } })
  it('has efficiency and whole minutes', () => {
    const columns = boxColumns(box('nba'))
    expect(columns.map((c) => c.label)).toEqual(['MIN', 'EFF'])
    expect(cell(columns[0], { minutes: 34 })).toBe('34')
    expect(boxColumns(box('euroleague')).map((c) => c.label)).toEqual(['MIN', 'PIR'])
  })
  it('counts 0 minutes as a few seconds on the floor', () => {
    expect(didNotPlay(player({ minutes: 0 }), 'nba')).toBe(false)
    expect(didNotPlay(player({}), 'nba')).toBe(true)
  })
  it('shows them in the player popup too', () => {
    const cells = Object.fromEntries(lineCells({ minutes: 34, efficiency: 30 }, 'all', 'nba').map((c) => [c.label, c.value]))
    expect(cells).toMatchObject({ MIN: '34', EFF: '30' })
  })
})

describe('team page', () => {
  it('writes @ away and the place in the conference', () => {
    const game = { game_id: 1, start_time: '2026-12-01T00:00:00Z', phase: 'regular_season', venue: 'away', opponent: {},
      team_score: 100, opponent_score: 90, wins: 1, losses: 0, stats: { efficiency: 120 } }
    expect(gameRows([game], 'nba')[0]).toMatchObject({ at: '@', cells: { efficiency: '120' } })
    expect(gameRows([game], 'euroleague')[0].at).toBe('at')
    expect(placeLine({ competition: 'nba', standing: { rank: 4 }, standings: { name: 'East' } })).toBe('4th in the East')
    expect(leagueColumns(GAME_COLUMNS, 'nba').at(-1)).toMatchObject({ key: 'efficiency', label: 'EFF', title: 'Efficiency' })
  })
  it('says how far each season went', () => {
    const season = { season: '2024-25', wins: 84, losses: 25, regular_wins: 68, regular_losses: 14, rank: 1, group: 'West',
      teams_in_table: 15, furthest: 'playoffs', points_per_game: 120, allowed_per_game: 107, margin_per_game: 13 }
    const [title, second, early, out] = historyRows([
      { ...season, playoff_rounds: 4, champion: true }, { ...season, playoff_rounds: 2, champion: false },
      { ...season, wins: 69, losses: 15, furthest: 'play_in', playoff_rounds: null, champion: false },
      { ...season, wins: 68, losses: 14, furthest: 'regular_season', playoff_rounds: null, champion: false }], 'nba')
    expect(title).toMatchObject({ record: '68-14', regular: '16-11', place: '1st in the West', furthest: 'Champion', finalFour: true })
    expect(second).toMatchObject({ furthest: 'Conference semifinals', finalFour: false })
    expect(early).toMatchObject({ regular: '1-1', furthest: 'Play-in' })
    expect(out).toMatchObject({ regular: '–', furthest: 'Regular season' })
  })
})

describe('player page', () => {
  const averages = { games: 2, wins: 1, losses: 1, per_game: { efficiency: 25 }, shooting: {} }
  it('has a playoffs row beside the regular season', () => {
    const row = (phase) => ({ competition: 'nba', season: '2025-26', phase, teams: [], averages })
    const rows = seasonRows({ seasons: [row('regular_season'), row('playoffs')], career: [] })
    expect(rows.map((r) => r.label)).toEqual(['2025-26', '2025-26 playoffs'])
    expect(new Set(rows.map((r) => r.key)).size).toBe(2)
    expect(rows[0].cells.efficiency).toBe('25.0')
  })
  it('splits by phase', () => {
    const game = (phase) => ({ game_id: 1, competition: 'nba', start_time: '2026-04-10T00:00:00Z', venue: 'home', phase,
      opponent: {}, team_score: 100, opponent_score: 90, stats: { minutes: 0, points: 10 } })
    const phases = splits([game('playoffs'), game('regular_season')]).find((g) => g.title === 'Phase')
    expect(phases.rows.map((r) => r.label)).toEqual(['Regular season', 'Playoffs'])
    expect(playerGames([game('playoffs')])[0].cells.minutes).toBe('0')
  })
})

it('has no previews yet, and three seasons', () => {
  expect([hasPreviews('nba'), hasPreviews('eurocup')]).toEqual([false, true])
  expect([firstSeason('nba'), firstSeason('greek_league')]).toEqual(['2024-25', '2007-08'])
})
