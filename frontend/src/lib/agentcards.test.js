import { describe, expect, it } from 'vitest'
import { MAX_CARDS, agentCards, filterWords, valueText } from './agentcards.js'
import { betterSide } from './team.js'

const teams = {
  94: { id: 94, name: 'Kolossos Rhodes', image: 'k.png' },
  42: { id: 42, name: 'Aris Thessaloniki', image: 'a.png' },
}
const per = (perGame, games = 5) => ({ stat: 'x', games, per_game: perGame, pct: null, wins: null, losses: null, value: null, total: null })
const pct = (value, games = 5) => ({ stat: 'x', games, pct: value, made: 1, attempted: 2, per_game: null, wins: null, losses: null, value: null })
const record = (wins, losses) => ({ stat: 'win_pct', games: wins + losses, pct: (100 * wins) / (wins + losses), wins, losses })
const games = (n) => Array.from({ length: n }, (_, i) => ({ game_id: i }))

const teamQuery = (id, name, venue, summary, n) => ({
  tool: 'query_stats', args: {}, result: 'text',
  data: { kind: 'query', teams: { [id]: teams[id] }, season_fallback: null, fallback_season: null, previous_result: null,
    result: { subject: name, subject_type: 'team', subject_id: id, comparison: null, games: games(n),
      filters: { competition: 'greek_league', season: '2026-27', venue }, summary } },
})

describe('cards under the agent answer', () => {
  it('pairs two team lookups into one side-by-side card', () => {
    const steps = [
      teamQuery(94, 'Kolossos Rhodes', 'home', { points: per(75.2, 4), turnovers: per(11.5, 4), fg3_pct: pct(36.9, 4), win_pct: record(1, 3) }, 4),
      teamQuery(42, 'Aris Thessaloniki', 'away', { points: per(80.2, 4), turnovers: per(14.0, 4), fg3_pct: pct(35.7, 4), win_pct: record(2, 2) }, 4),
    ]
    const [card, ...rest] = agentCards(steps)
    expect(rest).toEqual([])
    expect(card.type).toBe('versus')
    expect(card.title).toBe('2026-27 · per game')
    expect(card.teams.map((t) => t.image)).toEqual(['k.png', 'a.png'])
    expect(card.captions).toEqual(['Home · 4 games', 'Away · 4 games'])
    expect(card.groups.map((g) => g.title)).toEqual(['Scoring and shooting', 'Ball control', 'Overall'])
    const rows = Object.fromEntries(card.groups.flatMap((g) => g.rows).map((r) => [r.stat, r]))
    expect(rows.points).toMatchObject({ label: 'Points', a: { value: '75.2' }, b: { value: '80.2' }, better: 'b' })
    expect(rows.turnovers.better).toBe('a') // fewer is better
    expect(rows.fg3_pct).toMatchObject({ a: { value: '36.9%' }, better: 'a' })
    expect(rows.win_pct).toMatchObject({ label: 'Win %', a: { value: '1-3' }, b: { value: '2-2' }, better: 'b' })
  })

  it('shows a matchup with ranks where 1st is the best', () => {
    const row = (id, name, values, best) => ({ team: name, team_id: id, games: 16, values, ranks: {}, best_ranks: best, summary: {} })
    const steps = [{ tool: 'matchup', data: { kind: 'matchup', teams, result: {
      stats: ['points', 'turnovers', 'pace'], filters: { season: '2026-27', venue: 'home' }, per: 'game', side: 'team', team_count: 14,
      team_a: row(94, 'Kolossos Rhodes', { points: 81.9, turnovers: 10.2, pace: 71.0 }, { points: 6, turnovers: 1 }),
      team_b: row(42, 'Aris Thessaloniki', { points: 85.8, turnovers: 13.3, pace: 73.5 }, { points: 2, turnovers: 9 }),
    } } }]
    const [card] = agentCards(steps)
    expect(card.title).toBe('2026-27 · Home · per game')
    expect(card.captions).toEqual(['16 games', '16 games'])
    expect(card.note).toBe('Rank among 14 teams, 1st = best.')
    const rows = Object.fromEntries(card.groups.flatMap((g) => g.rows).map((r) => [r.stat, r]))
    expect(rows.turnovers).toMatchObject({ a: { value: '10.2', rank: '1st', tone: 'top' }, better: 'a' })
    expect(rows.points.b).toEqual({ value: '85.8', rank: '2nd', tone: 'top' })
    expect(rows.pace).toMatchObject({ a: { rank: '' }, better: null })
  })

  it("lists both teams' games under a matchup over the last N games", () => {
    const row = (id, name) => ({ team: name, team_id: id, games: 2, values: { points: 80 }, ranks: {}, best_ranks: { points: 1 }, summary: {} })
    const list = (subject) => ({ subject, summary: { points: per(80, 2) }, games: games(2).map((g) => ({ ...g, competition: 'eurocup' })) })
    const result = { stats: ['points'], filters: { last_n: 2 }, per: 'game', side: 'team', team_count: 14,
      team_a: row(94, 'Kolossos Rhodes'), team_b: row(42, 'Aris Thessaloniki') }
    const cards = (more) => agentCards([{ data: { kind: 'matchup', teams, result: { ...result, ...more } } }]).map((c) => c.title)
    expect(cards({ team_a_games: null, team_b_games: null })).toHaveLength(1)
    expect(cards({ team_a_games: list('Kolossos Rhodes'), team_b_games: list('Aris Thessaloniki') }).slice(1)).toEqual(['Kolossos Rhodes · EuroCup', 'Aris Thessaloniki · EuroCup'])
  })

  it("puts each team's own venue under its name", () => {
    const row = (id, name, games, values, best) => ({ team: name, team_id: id, games, values, ranks: {}, best_ranks: best, summary: {} })
    const steps = [{ tool: 'matchup', data: { kind: 'matchup', teams, result: {
      stats: ['points'], filters: { season: '2026-27', venue: 'home', venue_b: 'away', last_n: 5 }, per: 'game', side: 'team',
      team_count: 14, team_b_count: 13,
      team_a: row(94, 'Kolossos Rhodes', 5, { points: 87.2 }, { points: 3 }),
      team_b: row(42, 'Aris Thessaloniki', 4, { points: 80.2 }, { points: 4 }),
    } } }]
    const [card] = agentCards(steps)
    expect(card.title).toBe('2026-27 · Last 5 · per game')
    expect(card.captions).toEqual(['Home · 5 games', 'Away · 4 games'])
    expect(card.note).toBe('Rank among 14 teams (Kolossos Rhodes) and 13 (Aris Thessaloniki), each at its own venue, 1st = best.')
    expect(card.groups[0].rows[0]).toMatchObject({ a: { rank: '3rd' }, b: { rank: '4th' }, better: 'a' })
  })

  it('uses a table for rankings, the games for one team alone, and skips errors', () => {
    const ranking = { tool: 'team_rankings', data: { kind: 'team_rankings', teams: {}, result: {
      stats: ['points'], teams: [{ team: 'Aris Thessaloniki', games: 16, values: { points: 85.8 }, ranks: { points: 1 } }] } } }
    const error = { tool: 'query_stats', result: 'Error: ...', data: null }
    const alone = teamQuery(94, 'Kolossos Rhodes', 'home', { points: per(75.2, 4) }, 4)
    const cards = agentCards([error, ranking, alone])
    expect(cards.map((c) => c.type)).toEqual(['table', 'games'])
    expect(cards[0]).toMatchObject({ nameLabel: 'TEAM', showRank: true })
    expect(cards[1]).toMatchObject({ title: '2026-27 · Home', result: { subject: 'Kolossos Rhodes' } })
    expect(cards[1].result.games).toHaveLength(4)
    const none = teamQuery(94, 'Kolossos Rhodes', 'home', { points: per(75.2, 0) }, 0) // no list: its one row
    expect(agentCards([none])[0]).toMatchObject({ type: 'table', nameLabel: 'TEAM' })
  })

  it('turns a two-sided comparison of one team into a card with the side labels', () => {
    const step = teamQuery(94, 'Kolossos Rhodes', null, { points: per(80) }, 9)
    const side = (venue, p, n) => ({ subject: 'Kolossos Rhodes', subject_type: 'team', subject_id: 94, games: games(n),
      filters: { season: '2026-27', venue }, summary: { points: per(p, n) } })
    step.data.result.comparison = [{ label: 'home', result: side('home', 87.2, 5) }, { label: 'away', result: side('away', 75.3, 4) }]
    const [card] = agentCards([step])
    expect(card.captions).toEqual(['home · 5 games', 'away · 4 games'])
    expect(card.teams[0]).toEqual(teams[94])
  })

  it(`shows at most ${MAX_CARDS} cards, and the games on top`, () => {
    const alone = teamQuery(94, 'Kolossos Rhodes', 'home', { points: per(75.2) }, 5)
    const ranking = { data: { kind: 'team_rankings', result: { stats: ['points'], teams: [] } } }
    expect(agentCards([alone, ranking, ranking, ranking, ranking, ranking])).toHaveLength(MAX_CARDS + 1)
  })

  it('formats and compares values', () => {
    expect(valueText('ft_rate', 0.3333)).toBe('0.33')
    expect(valueText('fg3a_rate', 50.8)).toBe('50.8%')
    expect(valueText('net_rating', -2.4)).toBe('-2.4')
    expect(betterSide('turnovers', 15, 12, true)).toBe('a') // forced more
    expect(betterSide('pace', 70, 75)).toBeNull()
    expect(filterWords({ venue: 'away', last_n: 5, opponent: 'Aris' })).toBe('Away, Last 5, vs Aris')
  })
})

describe('rounding like the backend', () => {
  it('rounds an exact half to even, and everything else as usual', async () => {
    const { toFixed } = await import('./stats.js')
    expect(toFixed(80.25)).toBe('80.2') // Python: f"{80.25:.1f}" == '80.2'
    expect(toFixed(80.75)).toBe('80.8')
    expect(toFixed(-80.25)).toBe('-80.2')
    expect(toFixed(1.05)).toBe('1.1') // 1.05 is a hair above the half in binary
    expect(toFixed(75.26)).toBe('75.3')
    expect(toFixed(0.125, 2)).toBe('0.12')
    expect(toFixed(0.375, 2)).toBe('0.38')
  })
})

describe('games one by one', () => {
  const zvezda = (summary, extra = {}) => {
    const step = teamQuery(94, 'Kolossos Rhodes', 'home', summary, 2)
    return { ...step, data: { ...step.data, ...extra } }
  }

  it('always shows every game of one team or player, asked for or not', () => {
    const cards = agentCards([zvezda({ fg3_made: per(11.6), opp_fg3_made: per(10.8) })])
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({ type: 'games', title: '2026-27 · Home' })
    expect(cards[0].result.games).toHaveLength(2)
  })

  it('never puts a team side by side with itself over the same games', () => {
    const lookup = (stat, value) => {
      const step = zvezda({ [stat]: per(value) })
      return { data: { ...step.data, result: { ...step.data.result, games: [{ game_id: 1, values: { [stat]: value } }] } } }
    }
    const cards = agentCards([lookup('fg3_made', 11), lookup('points', 80)]) // its games once, with both stats
    expect(cards.map((c) => c.type)).toEqual(['games'])
    expect(cards[0].result.games).toEqual([{ game_id: 1, values: { fg3_made: 11, points: 80 } }])
    expect(Object.keys(cards[0].result.summary)).toEqual(['fg3_made', 'points'])
  })

  it("lists each side's games in a comparison over the last N games", () => {
    const lastN = (step, n) => ({ data: { ...step.data, result: { ...step.data.result, filters: { ...step.data.result.filters, last_n: n } } } })
    const a = teamQuery(94, 'Kolossos Rhodes', null, { points: per(75) }, 5)
    const b = teamQuery(42, 'Aris Thessaloniki', null, { points: per(80) }, 5)
    expect(agentCards([a, b]).map((c) => c.type)).toEqual(['versus'])
    const cards = agentCards([lastN(a, 5), lastN(b, 5)])
    expect(cards.map((c) => [c.type, c.title])).toEqual([['versus', '2026-27 · per game'], ['games', 'Kolossos Rhodes'], ['games', 'Aris Thessaloniki']])
    const slow = (step) => ({ data: { ...step.data, result: { ...step.data.result, notes: ['Opponents with pace under 74, season to date: AEK 73.4.', 'For comparison, ...'],
      filters: { ...step.data.result.filters, opponent_is: 'pace under 74' } } } })
    const picked = agentCards([slow(a), slow(b)]) // against a few chosen opponents: listed too, and named
    expect(picked.map((c) => c.type)).toEqual(['versus', 'games', 'games'])
    expect(picked[0].captions[0]).toBe('vs teams with pace under 74 · 5 games')
    expect(picked[1].note).toBe('Opponents with pace under 74, season to date: AEK 73.4.')
    const sides = [5, 6, 7, 8].map((n) => ({ label: `Last ${n}`, result: lastN(teamQuery(94, 'Kolossos Rhodes', null, { points: per(75) }, n), n).data.result }))
    const split = { data: { ...a.data, result: { ...a.data.result, comparison: sides } } }
    expect(agentCards([split]).map((c) => c.type)).toEqual(['table', 'games', 'games', 'games', 'games']) // none is cut
  })

  it("names and judges the opponents' stats", async () => {
    const { longLabel, shortLabel } = await import('./stats.js')
    expect(shortLabel('opp_fg3_made')).toBe('OPP 3PM')
    expect(longLabel('opp_fg3_made')).toBe("opponents' three-pointers made")
    expect(betterSide('opp_fg3_made', 8, 12)).toBe('a') // allowed fewer
  })
})
