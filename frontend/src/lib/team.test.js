import { describe, expect, it } from 'vitest'
import {
  gameRows, historyRows, keyStats, ordinal, placeLine, rankTone, rosterRows, roundText, splitCells, splits, statTables,
  statValue,
} from './team.js'

const game = (id, day, venue, mine, theirs, wins, losses, phase = 'regular_season', stats = {}) => ({
  game_id: id, start_time: `${day}T19:00:00Z`, phase, round_number: id, venue,
  opponent: { id: 100 + id, name: `Opp ${id}`, image: null }, team_score: mine, opponent_score: theirs, wins, losses,
  stats: { points: mine, total_rebounds: 30, assists: 20, turnovers: 10, fg3_made: 10, fg3_attempted: 25, ...stats },
})
const GAMES = [
  game(1, '2026-10-01', 'home', 80, 70, 1, 0),
  game(2, '2026-10-08', 'away', 75, 78, 1, 1),
  game(3, '2026-11-20', 'home', 90, 80, 2, 1, 'playoffs', { fg3_made: 5, fg3_attempted: 25 }),
]

describe('ordinal and values', () => {
  it('writes places', () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 101].map(ordinal)).toEqual(
      ['1st', '2nd', '3rd', '4th', '11th', '12th', '13th', '21st', '22nd', '101st'])
    expect(ordinal(null)).toBe('–')
  })
  it('formats each kind of stat', () => {
    expect(statValue('points', 85.66)).toBe('85.7')
    expect(statValue('fg3_pct', 36.25)).toBe('36.2%') // an exact half rounds to even, like the backend
    expect(statValue('net_rating', 10)).toBe('+10.0')
    expect(statValue('ast_to', 1.5)).toBe('1.50')
    expect(statValue('points', null)).toBe('–')
  })
  it('marks the best and worst quarter of the league', () => {
    expect([1, 5, 6, 15, 16, 20].map((r) => rankTone(r, 20))).toEqual(['top', 'top', '', '', 'bottom', 'bottom'])
    expect(rankTone(1, 20, 'pace')).toBe('')
  })
})

describe('stats', () => {
  const page = {
    team_count: 20, competition: 'euroleague',
    stats: [
      { stat: 'points', value: 85.7, rank: 13, opponent: 78.3, opponent_rank: 2 },
      { stat: 'net_rating', value: 10, rank: 2, opponent: null, opponent_rank: null },
    ],
  }
  it('splits box-score and advanced rows', () => {
    const { box, advanced } = statTables(page)
    expect(box).toHaveLength(1)
    expect(box[0]).toMatchObject({ label: 'PTS', value: '85.7', rank: '13th', opponent: '78.3', opponentRank: '2nd', opponentTone: 'top' })
    expect(advanced[0]).toMatchObject({ label: 'NRTG', value: '+10.0', rank: '2nd', tone: 'top' })
  })
  it('adds points allowed after points in the key stats', () => {
    expect(keyStats(page).map((c) => [c.label, c.value, c.rank])).toEqual([
      ['points', '85.7', '13th'], ['points allowed', '78.3', '2nd'], ['net rating', '+10.0', '2nd']])
  })
  it('says where it stands', () => {
    expect(placeLine({ ...page, standing: { rank: 2 }, standings: { name: null } })).toBe('2nd in the Euroleague')
    expect(placeLine({ ...page, competition: 'eurocup', standing: { rank: 1 }, standings: { name: 'B' } })).toBe('1st in group B')
    expect(placeLine({ ...page, standing: null })).toBeNull()
  })
})

describe('games and splits', () => {
  it('lists games newest first with the running record', () => {
    const rows = gameRows(GAMES)
    expect(rows.map((r) => [r.id, r.at, r.result, r.record, r.round])).toEqual([
      [3, 'vs', 'W 90-80', '2-1', 'Playoffs'], [2, 'at', 'L 75-78', '1-1', 'R2'], [1, 'vs', 'W 80-70', '1-0', 'R1']])
    expect(rows[0].cells.fg3).toBe('5/25')
    expect(roundText('regular_season', null)).toBe('')
  })
  it('averages a split', () => {
    expect(splitCells(GAMES)).toMatchObject({ games: '3', record: '2-1', points: '81.7', allowed: '76.0', margin: '+5.7', fg3_pct: '33.3' })
  })
  it('groups the season', () => {
    const groups = splits(GAMES)
    expect(groups.map((g) => g.title)).toEqual(['Overall', 'Location', 'Result', 'Margin', 'Phase', 'Month'])
    expect(groups[1].rows.map((r) => [r.label, r.cells.record])).toEqual([['Home', '2-0'], ['Away', '0-1']])
    expect(groups[3].rows.map((r) => r.label)).toEqual(['Within 5 points', 'By 6 or more'])
    expect(groups[5].rows.map((r) => r.label)).toEqual(['November 2026', 'October 2026'])
  })
})

describe('roster and history', () => {
  it('shows the bio next to the averages', () => {
    const [row] = rosterRows([{
      player: { id: 7, name: 'Ace', image: null },
      bio: { jersey: '25', position: 'Guard', height_cm: 190, age: 31, country: 'United States' },
      averages: { games: 9, per_game: { points: 18.9, minutes: 25.5 }, shooting: { fg3_pct: { pct: 40 } } },
    }])
    expect(row).toMatchObject({ jersey: '#25', position: 'Guard', height: '190 cm', age: 31 })
    expect(row.cells).toMatchObject({ games: '9', points: '18.9', fg3_pct: '40.0', fg_pct: '–', assists: '–' })
  })
  it('writes each season', () => {
    const [row] = historyRows([{ season: '2024-25', wins: 25, losses: 16, regular_wins: 23, regular_losses: 11, rank: 3,
      group: null, teams_in_table: 18, furthest: 'final_four', points_per_game: 87.2, allowed_per_game: 83.4,
      margin_per_game: 3.8 }])
    expect(row).toMatchObject({ record: '25-16', regular: '23-11', place: '3rd of 18', furthest: 'Final Four', finalFour: true, margin: '+3.8' })
  })
})
