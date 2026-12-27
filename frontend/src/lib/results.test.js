import { describe, expect, it } from 'vitest'
import { relatedSearches } from './related.js'
import { comparisonTable, gamesTable, headline, joinAnd, leagueTable, rankingHeadline, plainNote, rankingTable, spanWords } from './results.js'
import { formatNumber, shortLabel, longLabel, summaryAverage, summaryTotal } from './stats.js'
import { agentHtml } from './text.js'

// A trimmed copy of a real /query answer (3 games of Carlik Jones).
const summary = {
  points: { stat: 'points', games: 3, total: 63, per_game: 21, made: null, attempted: null, pct: null, wins: null, losses: null, value: null },
  fg3_pct: { stat: 'fg3_pct', games: 3, total: null, per_game: null, made: 4, attempted: 10, pct: 40, wins: null, losses: null, value: null },
  win_pct: { stat: 'win_pct', games: 3, total: null, per_game: null, made: null, attempted: null, pct: 66.7, wins: 2, losses: 1, value: null },
}
const game = (id, opponent, venue, team, opp, values) => ({
  game_id: id, start_time: '2026-11-17T19:45:00Z', opponent, venue, team_score: team, opponent_score: opp,
  rest_hours: null, opponent_rest_hours: null, values,
})
const result = {
  subject: 'Carlik Jones', subject_type: 'player', filters: { last_n: 3 }, notes: [], answer: '', comparison: null,
  games: [
    game(1, 'Valencia Basket', 'home', 64, 76, { points: 21, fg3_pct: '0/2', win_pct: 'L' }),
    game(2, 'Besiktas', 'home', 91, 87, { points: 21, fg3_pct: '1/3', win_pct: 'W' }),
    game(3, 'Dubai Basketball', 'away', 84, 71, { points: 21, fg3_pct: '3/5', win_pct: 'W' }),
  ],
  summary,
}
const spec = { player: 'Carlik Jones', last_n: 3, competition: 'euroleague', stats: ['points', 'fg3_pct', 'win_pct'] }

describe('stat formatting', () => {
  it('labels known and unknown stats', () => {
    expect(shortLabel('fg3_pct')).toBe('3P%')
    expect(longLabel('total_rebounds')).toBe('rebounds')
    expect(shortLabel('some_new_stat')).toBe('SOME NEW STAT')
  })
  it('formats numbers, strings and missing values', () => {
    expect(formatNumber(21)).toBe('21')
    expect(formatNumber(1.333)).toBe('1.3')
    expect(formatNumber('1/3')).toBe('1/3')
    expect(formatNumber(null)).toBe('–')
  })
  it('gives averages with one decimal and totals as sums, makes/attempts or records', () => {
    expect(summaryAverage(summary.points)).toBe('21.0')
    expect(summaryAverage(summary.fg3_pct)).toBe('40.0%')
    expect(summaryAverage(summary.win_pct)).toBe('2-1')
    expect(summaryTotal(summary.points)).toBe('63')
    expect(summaryTotal(summary.fg3_pct)).toBe('4/10')
    expect(summaryTotal(summary.win_pct)).toBe('2-1')
  })
})

describe('games table', () => {
  const table = gamesTable(result)
  it('has a column per stat and a row per game', () => {
    expect(table.columns.map((c) => c.label)).toEqual(['PTS', '3P%', 'W/L'])
    expect(table.rows).toHaveLength(3)
  })
  it('marks away games and results', () => {
    expect(table.rows[0]).toMatchObject({ at: 'vs', result: 'L 64-76', won: false, date: '17 Nov 2026' })
    expect(table.rows[2]).toMatchObject({ at: 'at', result: 'W 84-71', won: true })
  })
  it('ends with Average and Total rows', () => {
    expect(table.footer.map((f) => f.label)).toEqual(['Average', 'Total'])
    expect(table.footer[0].values).toEqual({ points: '21.0', fg3_pct: '40.0%', win_pct: '2-1' })
    expect(table.footer[1].values.fg3_pct).toBe('4/10')
  })
})

describe('headline', () => {
  it('reads as one sentence', () => {
    expect(headline(result, spec)).toBe(
      'Carlik Jones had 21.0 points per game, 40.0% three-point percentage (4/10) and a 2-1 record over the last 3 games.')
  })
  it('gives the total for the last N games, and the average only when asked', () => {
    const nunn = { subject: 'Kendrick Nunn', games: Array(10).fill({}), summary: {
      minutes: { per_game: 22.3, total: 223 }, points: { per_game: 13.6, total: 136 } } }
    const last = { player: 'Nunn', stats: ['points'], last_n: 10 }
    expect(headline(nunn, last, 'Nunn points last 10 games')).toBe('Kendrick Nunn had 136 points over the last 10 games.')
    expect(headline(nunn, last, 'Nunn average points last 10 games')).toBe('Kendrick Nunn had 13.6 points per game over the last 10 games.')
    expect(headline(nunn, { stats: ['points'], season: '2026-27' }, 'Nunn points')).toBe('Kendrick Nunn had 13.6 points per game over 10 games in 2026-27.')
  })
  it('names the filters', () => {
    expect(spanWords({ opponent: 'Real Madrid', venue: 'away', season: '2025-26' }, 4))
      .toBe('over 4 games against Real Madrid on the road in 2025-26')
    expect(spanWords({ competition: 'greek_league' }, 1)).toBe('over 1 game in the Greek League')
  })
  it('joins lists', () => {
    expect(joinAnd(['a'])).toBe('a')
    expect(joinAnd(['a', 'b', 'c'])).toBe('a, b and c')
  })
})

describe('answers over several leagues', () => {
  const both = {
    ...result,
    games: [{ ...result.games[0], competition: 'euroleague' }, { ...result.games[1], competition: 'greek_league' }],
    by_league: [
      { competition: 'euroleague', games: 1, summary: { ...summary, points: { ...summary.points, games: 1, per_game: 25 } } },
      { competition: 'greek_league', games: 1, summary: { ...summary, points: { ...summary.points, games: 0 } } },
    ],
  }
  it('tags each game with its league', () => {
    const table = gamesTable(both)
    expect(table.showLeague).toBe(true)
    expect(table.rows.map((r) => r.league)).toEqual(['EL', 'GBL'])
    expect(gamesTable(result).showLeague).toBe(false)
  })
  it('has one row per league, with a dash for a stat a league does not record', () => {
    const table = leagueTable(both)
    expect(table.rows.map((r) => [r.name, r.values.games, r.values.points])).toEqual(
      [['Euroleague', 1, '25.0'], ['Greek League', 1, '–']])
    expect(leagueTable(result)).toBe(null)
  })
  it('names both leagues in the headline', () => {
    expect(spanWords({ competition: 'all' }, 2, ['euroleague', 'greek_league']))
      .toBe('over 2 games in the Euroleague and the Greek League')
    expect(spanWords({ competition: 'all' }, 2, [])).toBe('over 2 games')
  })
})

describe('comparison and ranking tables', () => {
  it('shows one row per side', () => {
    const sides = [{ label: 'home', result: { ...result, games: result.games.slice(0, 2) } },
      { label: 'away', result: { ...result, games: result.games.slice(2) } }]
    const table = comparisonTable({ ...result, comparison: sides })
    expect(table.rows.map((r) => [r.name, r.values.games])).toEqual([['home', 2], ['away', 1]])
  })
  const players = {
    stats: ['assists'], per: 'game', filters: {}, min_games: 7, ranked_count: 242, unranked: 0,
    players: [
      { player: 'Tj Shorts', team: 'Valencia Basket', games: 14, minutes_per_game: 23.4, qualified: true,
        values: { assists: 5.93 }, ranks: { assists: 1 }, summary: {} },
      { player: 'Carlik Jones', team: 'Partizan', games: 14, minutes_per_game: 30, qualified: true,
        values: { assists: 5.8 }, ranks: { assists: 2 }, summary: {} },
    ],
  }
  it('ranks players', () => {
    const table = rankingTable('player_rankings', players)
    expect(table.columns.map((c) => c.label)).toEqual(['TEAM', 'GP', 'MIN', 'AST']) // minutes always next to the games
    expect(table.rows[0]).toMatchObject({ rank: 1, name: 'Tj Shorts', values: { team: 'Valencia Basket', mpg: '23.4', assists: '5.9' } })
    expect(rankingHeadline('player_rankings', players, '')).toBe('Tj Shorts (Valencia Basket) leads in assists with 5.9 per game.')
  })
  it('flags small-sample lineups and says so in the headline', () => {
    const lineups = {
      team: 'Real Madrid', size: 5, sort: 'net_rating', order: 'highest', filters: {}, games: 14, lineup_count: 217,
      notes: [], answer: '',
      lineups: [
        { players: ['A', 'B'], games: 1, minutes: 0.8, points_for: 5, points_against: 2, plus_minus: 3,
          net_per_40: 144, possessions: 0.5, off_rating: 1000, def_rating: 400, net_rating: 600, small_sample: true },
        { players: ['C', 'D'], games: 9, minutes: 52.5, points_for: 110, points_against: 112, plus_minus: -2,
          net_per_40: -1.52, possessions: 100, off_rating: 110, def_rating: 112, net_rating: -2, small_sample: false },
      ],
    }
    const table = rankingTable('lineups', lineups)
    expect(table.rows[0]).toMatchObject({ name: 'A · B', flag: 'Small sample', values: { minutes: '0.8', plus_minus: '+3' } })
    expect(table.rows[1]).toMatchObject({ flag: null, values: { net_per_40: '-1.5', net_rating: '-2' } })
    expect(rankingHeadline('lineups', lineups, '')).toBe('Real Madrid 5-man lineups by net rating, highest first, '
      + 'over 14 games (217 different lineups played together). 1 of the 2 shown played under 40 minutes together '
      + '(small samples).')
  })
  it("names each team's own venue in a matchup", () => {
    const row = (team, points) => ({ team, games: 5, values: { points }, ranks: { points: 2 }, summary: {} })
    const result = { stats: ['points'], filters: { venue: 'home', venue_b: 'away' }, per: 'game', side: 'team',
      team_count: 14, team_b_count: 14, team_a: row('Kolossos', 87.2), team_b: row('Aris', 80.2) }
    expect(rankingTable('matchup', result).rows.map((r) => r.name)).toEqual(['Kolossos (home)', 'Aris (away)'])
    const shared = { ...result, filters: { venue: 'home' } }
    expect(rankingTable('matchup', shared).rows.map((r) => r.name)).toEqual(['Kolossos', 'Aris'])
  })
  it('falls back to the first line of the text answer', () => {
    expect(rankingHeadline('lineups', null, 'Real Madrid lineups:\n1. ...')).toBe('Real Madrid lineups')
  })
})

describe('related searches', () => {
  const ask = { status: 'answered', question: 'Carlik Jones points last 3 games', spec, result }
  it('suggests other spans and splits', () => {
    expect(relatedSearches(ask)).toEqual([
      'Carlik Jones points, three-point percentage and record last 5 games',
      'Carlik Jones points, three-point percentage and record this season',
      'Carlik Jones points, three-point percentage and record last season',
      'Carlik Jones points, three-point percentage and record against Dubai Basketball',
    ])
  })
  it('suggests nothing for unanswered questions', () => {
    expect(relatedSearches({ ...ask, status: 'needs_clarification' })).toEqual([])
    expect(relatedSearches(null)).toEqual([])
  })
})

describe('agent text', () => {
  it('escapes HTML and keeps only bold', () => {
    expect(agentHtml('**2.3** per game <script>x</script>')).toBe('<b>2.3</b> per game &lt;script&gt;x&lt;/script&gt;')
  })
})

describe('opponents picked by their numbers', () => {
  it('are named in the sentence', () => {
    const picked = { ...spec, last_n: null, opponent_is: [{ stat: 'pace', side: 'team', op: '<', value: 74 }] }
    expect(spanWords(picked, 4)).toBe('over 4 games against teams with pace under 74')
    picked.opponent_is = [{ stat: 'points', side: 'opponent', op: '>', value: 85 }]
    expect(spanWords(picked, 1)).toBe('over 1 game against teams that allow over 85 points')
  })
})

describe('a whole box score line', () => {
  const one = { minutes: 19.8166, points: 12, fg2_made: 2, fg2_attempted: 4, fg3_made: 1, fg3_attempted: 5, ft_made: 5, ft_attempted: 6,
    offensive_rebounds: 0, defensive_rebounds: 1, total_rebounds: 1, assists: 3, steals: 0, turnovers: 2, blocks: 0,
    fouls_committed: 1, plus_minus: 8, pir: 11 }
  const two = { ...one, minutes: 16.7667, points: 5, fg2_made: 1, fg3_made: 1, ft_made: 0, ft_attempted: 0, plus_minus: -3 }
  const box = (lines, competition = 'euroleague') => ({
    subject: 'Kendrick Nunn', filters: { without_player: 'Sylvain Francisco' }, comparison: null,
    summary: Object.fromEntries(Object.keys(one).map((stat) => [stat, { stat, games: lines[0][stat] == null ? 0 : lines.length,
      total: lines.reduce((n, l) => n + (l[stat] ?? 0), 0), per_game: lines.reduce((n, l) => n + (l[stat] ?? 0), 0) / lines.length }])),
    games: lines.map((l, i) => ({ ...game(i + 1, 'Karditsa', 'home', 78, 64, l), competition })),
  })

  it('looks like a box score: a clock, made/attempted, and the percentages at the bottom', () => {
    const table = gamesTable(box([one, two]))
    expect(table.columns.map((c) => c.label)).toEqual(['MIN', 'PTS', 'FG', '3P', 'FT', 'OREB', 'DREB', 'REB', 'AST', 'STL', 'TOV',
      'BLK', 'PF', '+/-', 'PIR'])
    expect(table.rows[0].values).toMatchObject({ minutes: '19:49', points: '12', fg: '3/9', fg3: '1/5', ft: '5/6', plus_minus: '+8' })
    expect(table.footer.map((f) => f.label)).toEqual(['Average', 'Total', 'Shooting'])
    expect(table.footer[0].values).toMatchObject({ minutes: '18:17', points: '8.5', fg: '2.5/9.0', plus_minus: '+2.5' })
    expect(table.footer[1].values).toMatchObject({ minutes: '36:35', points: '17', fg: '5/18', ft: '5/6' })
    expect(table.footer[2].values).toMatchObject({ points: '', fg: '27.8%', fg3: '20.0%', ft: '83.3%' })
  })

  it('writes stat names in notes in words', () => {
    expect(plainNote('total_rebounds: 2.8 per game; assists: 3.0 per game')).toBe('rebounds: 2.8 per game; assists: 3.0 per game')
  })

  it('leaves out what none of the games recorded', () => {
    const greek = { ...one, plus_minus: null }
    expect(gamesTable(box([greek], 'greek_league')).columns.map((c) => c.label)).not.toContain('+/-')
  })

  it('has a short sentence that names who was missing', () => {
    const asked = { stats: Object.keys(one), season: '2026-27', without_player: 'francisco' }
    expect(headline(box([one, two]), asked)).toBe('Kendrick Nunn had 8.5 points per game, 1.0 rebounds per game and '
      + '3.0 assists per game over 2 games without Sylvain Francisco in 2026-27.')
  })
})
