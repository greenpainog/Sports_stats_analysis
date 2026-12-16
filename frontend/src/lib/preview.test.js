import { describe, expect, it } from 'vitest'
import {
  better, gameInfo, headerSide, headToHead, injuryByPlayer, injuryRows, lastGameRows, seasonHistory, leaderRows,
  previewRoster, reportOnlyRows, reportSource, teamStatRows, titleCase,
} from './preview.js'

const named = (id, name) => ({ id, name, image: null })
const averages = (games, points) => ({
  games, wins: games, losses: 0, per_game: { points, minutes: 20, total_rebounds: 4, assists: 2 }, shooting: {},
})
const player = (id, name, season, versus) => ({
  player: named(id, name), bio: { jersey: null, position: null, height_cm: null, age: null },
  averages: season, versus,
})
const team = (id, name, extra) => ({
  team: named(id, name),
  record: { wins: 11, losses: 4, home_wins: 6, home_losses: 2, away_wins: 5, away_losses: 2 },
  last_10_wins: 6, last_10_losses: 4, streak: 'W3', standing: null, last_games: [], stats: [], leaders: [],
  players: [], ...extra,
})
const PREVIEW = {
  competition: 'euroleague', season: '2026-27', status: 'scheduled', start_time: '2026-12-11T19:15:00Z',
  time_confirmed: true, round_number: 16, phase: 'regular_season', arena: 'TELEKOM CENTER ATHENS',
  home_score: null, away_score: null, team_count: 20,
  home: team(2, 'Panathinaikos', {
    stats: [{ stat: 'points', value: 86.4, rank: 4, opponent: 80.1, opponent_rank: 6 },
      { stat: 'turnovers', value: 12, rank: 3, opponent: 13, opponent_rank: 10 },
      { stat: 'pace', value: 72, rank: 2, opponent: null, opponent_rank: null }],
    leaders: [{ stat: 'points', player: named(16, 'Nunn'), value: 18.89, games: 9 },
      { stat: 'assists', player: named(17, 'Francisco'), value: 4.47, games: 15 }],
  }),
  away: team(14, 'Olympiacos', {
    stats: [{ stat: 'points', value: 90.2, rank: 1, opponent: 78, opponent_rank: 2 },
      { stat: 'turnovers', value: 13.5, rank: 9, opponent: 12, opponent_rank: 15 },
      { stat: 'pace', value: 70, rank: 8, opponent: null, opponent_rank: null }],
    leaders: [{ stat: 'points', player: named(30, 'Vezenkov'), value: 19.8, games: 15 },
      { stat: 'assists', player: named(31, 'Miller-McIntyre'), value: 5.21, games: 14 }],
  }),
  head_to_head: [],
}

describe('header and game info', () => {
  it('writes each side', () => {
    expect(headerSide(PREVIEW.home)).toEqual({
      team: PREVIEW.home.team, record: '11-4', lastTen: '6-4 in last 10', streak: 'W3' })
  })
  it('lists the game facts', () => {
    const rows = gameInfo(PREVIEW)
    expect(rows.map((r) => r.label)).toEqual(['Tip-off', 'League', 'Round', 'Arena'])
    expect(rows[1].value).toBe('Euroleague 2026-27')
    expect(rows[2].value).toBe('Round 16')
    expect(rows[3].value).toBe('Telekom Center Athens')
    expect(gameInfo({ ...PREVIEW, time_confirmed: false })[0].value).toMatch(/time to be confirmed$/)
    const final = gameInfo({ ...PREVIEW, status: 'final', home_score: 80, away_score: 75, phase: 'playoffs' })
    expect(final.find((r) => r.label === 'Round').value).toBe('Playoffs')
    expect(final.at(-1)).toEqual({ label: 'Final', value: 'Panathinaikos 80-75 Olympiacos' })
  })
  it('title-cases capitals only', () => {
    expect(titleCase('PAOK SPORTS ARENA')).toBe('Paok Sports Arena')
    expect(titleCase('Palau Blaugrana')).toBe('Palau Blaugrana')
  })
})

describe('side-by-side cards', () => {
  it('picks the better rank, never for pace', () => {
    expect(better('points', 1, 4)).toBe('away')
    expect(better('turnovers', 9, 3)).toBe('home')
    expect(better('pace', 8, 2)).toBeNull()
    expect(better('points', 3, 3)).toBeNull()
    expect(better('points', null, 3)).toBeNull()
  })
  it('lines up the leaders', () => {
    const rows = leaderRows(PREVIEW)
    expect(rows.map((r) => r.label)).toEqual(['PPG', 'APG'])  // nobody has rebounds or PIR here
    expect(rows[0]).toMatchObject({ better: 'away', away: { value: '19.8' }, home: { value: '18.9', games: 9 } })
  })
  it('lines up the team stats with points allowed', () => {
    const rows = teamStatRows(PREVIEW)
    expect(rows.map((r) => r.stat)).toEqual(['points', 'points_allowed', 'pace', 'turnovers'])
    expect(rows[0]).toMatchObject({ away: { value: '90.2', rank: '1st', tone: 'top' }, home: { value: '86.4', rank: '4th' }, better: 'away' })
    expect(rows[1]).toMatchObject({ away: { value: '78.0', rank: '2nd' }, home: { value: '80.1' }, better: 'away' })
    expect(rows[2]).toMatchObject({ better: null, away: { tone: '' } })
    expect(rows[3].better).toBe('home')
  })
})

describe('games', () => {
  const game = (id, competition, venue, mine, theirs, opponent = named(22, 'Besiktas')) => ({
    game_id: id, start_time: '2026-12-04T19:00:00Z', competition, phase: 'regular_season', round_number: id,
    venue, opponent, team_score: mine, opponent_score: theirs })
  const season = { season_games: [
    game(7, 'euroleague', 'away', 84, 72), game(6, 'greek_league', 'home', 90, 70), game(5, 'euroleague', 'home', 70, 75),
    game(4, 'greek_league', 'away', 80, 60), game(3, 'greek_league', 'home', 99, 59), game(2, 'greek_league', 'home', 88, 77),
  ] }

  it('writes the last games, every league', () => {
    const rows = lastGameRows(season)
    expect(rows.map((r) => r.id)).toEqual([7, 6, 5, 4, 3])
    expect(rows[0]).toMatchObject({ id: 7, won: true, at: 'at', result: 'W 84-72', league: 'EL' })
    expect(rows[1]).toMatchObject({ at: 'vs', competition: 'greek_league' })
    expect(lastGameRows({})).toEqual([]) // an older answer without season_games
  })

  it("lists a team's season with a record per league", () => {
    const all = seasonHistory(season)
    expect(all.rows).toHaveLength(6)
    expect(all.records.map((r) => [r.competition, r.wins, r.losses])).toEqual([['greek_league', 4, 0], ['euroleague', 1, 1]])
    expect(all.records[1].label).toBe('Euroleague')
    const euro = seasonHistory(season, 'euroleague')
    expect(euro.rows.map((r) => r.id)).toEqual([7, 5])
    expect(euro.records).toHaveLength(2) // the records stay for every league
  })
  it('sums up the head-to-head', () => {
    const meet = (id, home, away, hs, as) => ({ game_id: id, start_time: '2026-01-01T19:00:00Z', competition: 'greek_league',
      season: '2025-26', home, away, home_score: hs, away_score: as })
    const pao = named(2, 'Panathinaikos')
    const oly = named(14, 'Olympiacos')
    expect(headToHead(PREVIEW).summary).toMatch(/^No meetings/)
    const h2h = headToHead({ ...PREVIEW, head_to_head: [meet(1, pao, oly, 80, 70), meet(2, oly, pao, 90, 85), meet(3, oly, pao, 88, 80)] })
    expect(h2h.summary).toBe('Olympiacos lead 2-1 in 3 meetings.')
    expect(h2h.rows[0]).toMatchObject({ league: 'GBL', text: 'Panathinaikos 80-70 Olympiacos', winner: 2 })
    expect(headToHead({ ...PREVIEW, head_to_head: [meet(1, pao, oly, 80, 70), meet(2, oly, pao, 90, 85)] }).summary)
      .toBe('2 meetings, 1-1.')
  })
})

describe('roster toggle', () => {
  const side = { players: [player(1, 'Ace', averages(15, 18), averages(4, 22)), player(2, 'Bo', averages(10, 9), null),
    player(3, 'Cy', averages(12, 12), averages(8, 10))] }
  it('shows this season by default', () => {
    expect(previewRoster(side, 'season').map((r) => [r.player.name, r.cells.games, r.cells.points]))
      .toEqual([['Ace', '15', '18.0'], ['Bo', '10', '9.0'], ['Cy', '12', '12.0']])
  })
  it('shows games against the opponent, players who never met them last', () => {
    const rows = previewRoster(side, 'versus')
    expect(rows.map((r) => [r.player.name, r.cells.games, r.cells.points, Boolean(r.never)]))
      .toEqual([['Ace', '4', '22.0', false], ['Cy', '8', '10.0', false], ['Bo', '0', '–', true]])
  })
})

describe('injury report', () => {
  const injured = team(14, 'Olympiacos', {
    players: [player(30, 'Sasha Vezenkov', averages(15, 19.8), null)],
    injuries: [
      { player: named(30, 'Sasha Vezenkov'), team_id: 14, status: 'out', note: 'Calf strain',
        reported_at: '2026-12-12T08:00:00Z', source: 'Basketnews', source_url: 'https://basketnews.com/news-1.html',
        position: 'PF', status_text: 'Out', round: 'Round 18', comment: 'Calf strain', new: true },
      { player: named(33, 'New Signing'), team_id: 14, status: 'listed', note: 'New Signing (knee)',
        reported_at: '2026-12-12T09:30:00Z', source: 'Basketnews', source_url: 'https://basketnews.com/news-212393-euroleague-injury-report-updated.html' },
    ],
    report_only: [{ name: 'Georgios Bourneles', position: 'SF', status: 'questionable', status_text: 'Game-time',
                    round: 'Round 18', comment: null, new: false }],
  })

  it('shows each status with how much the team leans on him, and the report\'s details', () => {
    expect(injuryRows(injured)).toEqual([
      { player: named(30, 'Sasha Vezenkov'), status: 'out', label: 'Out', note: 'Calf strain', position: 'PF',
        round: 'Round 18', isNew: true, usage: '20.0 min · 19.8 pts · 15 games' },
      { player: named(33, 'New Signing'), status: 'listed', label: 'On report', note: 'New Signing (knee)',
        position: null, round: null, isNew: false, usage: 'No games for them this season' },
    ])
    expect(injuryRows(team(2, 'Panathinaikos'))).toEqual([])  // no injuries field at all
  })

  it('lists the report\'s players who have no game here yet, in its own words', () => {
    expect(reportOnlyRows(injured)).toEqual([
      { name: 'Georgios Bourneles', status: 'questionable', label: 'Game-time', note: '', position: 'SF',
        round: 'Round 18', isNew: false },
    ])
    expect(reportOnlyRows(team(2, 'Panathinaikos'))).toEqual([])
  })

  it('names the source and time of the newest report', () => {
    const source = reportSource(injured)
    expect(source.text).toMatch(/^per Basketnews · 12 Dec, \d\d:\d\d$/)
    expect(source.url).toBe('https://basketnews.com/news-212393-euroleague-injury-report-updated.html')
    expect(reportSource(team(2, 'Panathinaikos', { injuries: [] }))).toBeNull()
  })

  it('marks roster players by id', () => {
    expect(injuryByPlayer(injured).get(30)).toEqual({ status: 'out', label: 'Out' })
    expect(injuryByPlayer(injured).has(31)).toBe(false)
  })
})
