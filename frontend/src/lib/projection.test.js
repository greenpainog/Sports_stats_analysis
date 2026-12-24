import { describe, expect, it } from 'vitest'
import {
  absenceRows, leans, marketCard, marketRecord, markets, normalCdf, pairKey, percent, range80, signed, trackText, winChance,
} from './projection.js'

const line = (period, kind, side, value, price, probability) => ({
  period, kind, side, line: value, price, probability, text: `${side} ${value ?? ''}`.trim(), implied: 1 / price, likely: false,
})

describe('numbers', () => {
  it('normal distribution and win chance', () => {
    expect(normalCdf(0)).toBeCloseTo(0.5, 6)
    expect(normalCdf(1.2816)).toBeCloseTo(0.9, 3)
    expect(normalCdf(-1.96)).toBeCloseTo(0.025, 3)
    const chance = winChance({ margin: 4.3, margin_sd: 12.3 })
    expect(chance.home).toBeCloseTo(0.637, 3)
    expect(chance.home + chance.away).toBeCloseTo(1, 9)
    expect(winChance({ margin: 4.3, margin_sd: null })).toBeNull()
  })

  it('formats', () => {
    expect(percent(0.537)).toBe('54%')
    expect(percent(null)).toBe('–')
    expect(signed(4.3)).toBe('+4.3')
    expect(signed(-4.3)).toBe('−4.3')
    expect(range80(159.1, 17.3)).toBe('137–181')
    expect(range80(159.1, null)).toBe('')
  })
})

describe('markets', () => {
  const lines = [
    line('game', 'handicap', 'away', 5.5, 1.85, 0.54),
    line('game', 'handicap', 'home', -5.5, 1.95, 0.46),
    line('game', 'handicap', 'home', -9.5, 2.6, 0.3),
    line('game', 'handicap', 'away', 9.5, 1.45, 0.7),
    line('game', 'total', 'under', 162.5, 1.85, 0.578),
    line('game', 'total', 'over', 162.5, 1.9, 0.422),
    line('game', 'winner', 'away', null, 2.85, 0.363),
    line('game', 'winner', 'home', null, 1.42, 0.637),
    line('q1', 'total', 'over', 40.5, 1.87, null),
    line('q1', 'total', 'under', 40.5, 1.87, null),
    line('game', 'team_total', 'away_over', 77.5, 1.85, 0.49),
    line('game', 'team_total', 'away_under', 77.5, 1.85, 0.51),
  ]

  it('pairs both sides of a handicap by the home line', () => {
    expect(pairKey(lines[0])).toBe(pairKey(lines[1]))
    expect(pairKey(lines[0])).not.toBe(pairKey(lines[2]))
  })

  it('groups, orders and marks the favoured side', () => {
    const list = markets(lines, { home: 'Olympiacos', away: 'PAOK' })
    expect(list.map((m) => m.title)).toEqual([
      'Game · Winner', 'Game · Handicap', 'Game · Total points', 'Game · PAOK points', '1st quarter · Total points'])
    const handicap = list[1]
    expect(handicap.rows.map((r) => r.line)).toEqual([-9.5, -5.5])
    expect(handicap.main.line).toBe(-5.5) // the closest prices
    expect(handicap.main.sides.map((s) => s.price)).toEqual([1.95, 1.85]) // home first
    expect(handicap.main.favoured).toBe(1) // the stats favour the away side, the underdog
    const fair = handicap.main.sides.map((s) => s.fair)
    expect(fair[0] + fair[1]).toBeCloseTo(1, 9)
    expect(fair[1]).toBeCloseTo((1 / 1.85) / (1 / 1.85 + 1 / 1.95), 9)
    const total = list[2]
    expect(total.main.sides.map((s) => s.text)).toEqual(['over 162.5', 'under 162.5'])
    expect(list[4].modelled).toBe(false)
    expect(list[4].main.favoured).toBeNull()
  })

  it('leans: one per modelled market, with the edge over the bookmaker', () => {
    const found = leans(markets(lines))
    expect(found.map((l) => l.text)).toEqual(['home', 'away 5.5', 'under 162.5', 'away_under 77.5'])
    const handicap = found[1]
    expect(handicap.edge).toBeCloseTo(0.54 - handicap.fair, 9)
    expect(handicap.underdog).toBe(true) // the away team getting 5.5 points
    expect(found[0].underdog).toBe(false) // the shorter price to win
    expect(found[2].underdog).toBe(false) // totals have no underdog
    expect(leans(markets([line('game', 'winner', 'home', null, 2.1, 0.55), line('game', 'winner', 'away', null, 1.75, 0.45)]))[0].underdog).toBe(true)
  })
})

describe('marketCard', () => {
  it('leans on the market lines with how many bookmakers offer each, and each bookmaker in one line', () => {
    const market = {
      source: 'The Odds API', fetched_at: '2026-12-18T20:44:31Z', updated_at: null, books: 7,
      lines: [
        { ...line('game', 'handicap', 'home', 1.5, 1.89, 0.337), books: 2 },
        { ...line('game', 'handicap', 'away', -1.5, 1.89, 0.663), books: 2 },
        { ...line('game', 'winner', 'home', null, 2.05, 0.291), books: 7 },
        { ...line('game', 'winner', 'away', null, 1.73, 0.709), books: 7 },
      ],
      bookmakers: [{ bookmaker: '1xBet', lines: [
        line('game', 'handicap', 'home', 1.5, 1.87, 0.337), line('game', 'winner', 'away', null, 1.8, 0.709),
      ] }],
    }
    const card = marketCard(market)
    expect(card.books).toBe(7)
    expect(card.leans.map((l) => [l.text, l.books])).toEqual([['away', 7], ['away -1.5', 2]])
    expect(card.leans[0].edge).toBeGreaterThan(0)
    expect(card.bookmakers).toEqual([{ name: '1xBet', text: 'away 1.80 · home 1.5 1.87' }])
    expect(marketCard(null)).toBeNull()
  })
})

describe('marketRecord', () => {
  const tally = (won, lost, returned, pushed = 0) => ({ won, lost, pushed, returned })
  const none = tally(0, 0, 0)

  it('adds the markets up and says when it is a small sample', () => {
    const record = marketRecord({ season: '2026-27', games: 6, replayed: 2, markets: [
      { kind: 'winner', favoured: tally(4, 2, 0.16), green: none },
      { kind: 'total', favoured: tally(2, 3, -1.21, 1), green: tally(2, 3, -1.21, 1) },
    ] })
    expect(record.small).toBe(true)
    expect(record.rows).toEqual([
      { key: 'winner', label: 'Winner', favoured: { text: '4 of 6', returned: '+0.16' }, green: null },
      { key: 'total', label: 'Total points', favoured: { text: '2 of 5, 1 push', returned: '−1.21' }, green: { text: '2 of 5, 1 push', returned: '−1.21' } },
      { key: 'all', label: 'All', favoured: { text: '6 of 11, 1 push', returned: '−1.05' }, green: { text: '2 of 5, 1 push', returned: '−1.21' } },
    ])
  })

  it('is empty without finished games', () => {
    expect(marketRecord(null)).toBeNull()
    expect(marketRecord(undefined)).toBeNull()
  })
})

describe('trackText', () => {
  it('says how the backtest went', () => {
    expect(trackText({ season: '2026-27', games: 42, winner_pct: 81, margin: 10.01, base_margin: 10.28, all_lines: { bets: 346 } }))
      .toBe('Tested on the 2026-27 games so far (42): the team it favoured won 81%; the margin missed by 10.0 points on average (season averages alone: 10.3).')
    expect(trackText(null)).toBe('')
    const out = { games: 17, margin: 9.61, margin_without: 10.46 }
    expect(trackText({ season: '2026-27', games: 130, margin: 9.9, base_margin: 10.28, absence_games: out }))
      .toBe('Tested on the 2026-27 games so far (130): the margin missed by 9.9 points on average (season averages '
        + 'alone: 10.3); in the 17 with a top scorer out, 9.6 (10.5 without counting the absences; a small sample).')
    expect(trackText({ season: '2026-27', games: 5, absence_games: { games: 0 } })).toBe('Tested on the 2026-27 games so far (5).')
  })
})

describe('absenceRows', () => {
  const team = (id, name, missing = [], points = 0) => ({ team: { id, name }, missing, absence_points: points })
  const star = { player: { id: 7, name: 'Star' }, status: 'out', points: 17.2, presence: 0.8, value: 4.2, own: -3.4, opponent: 1.1, note: null }
  const bench = { player: { id: 8, name: 'Bench' }, status: null, points: 6.1, presence: 1, value: 0, own: 0, opponent: 0, note: 'under 12' }
  const game = { period: 'game', home: 80, away: 76, margin: 4, total: 156 }

  it('lists each team\'s missing, what each one moves, and the score without them', () => {
    const p = { home: team(1, 'Home', [star, bench], -3.4), away: team(2, 'Away', [], 1.1), periods: [game] }
    const rows = absenceRows(p, ['away', 'home'])
    expect(rows.teams.map((t) => t.side)).toEqual(['away', 'home'])
    expect(rows.any && rows.counted).toBe(true)
    const [s, b] = rows.teams[1].chips
    expect([s.text, s.counts, b.text, b.counts, b.title]).toEqual(['−3.4', true, 'no change', false, 'under 12'])
    expect(s.title).toBe('17.2 points projected if he played (he played 80% of its recent games): Home −3.4, Away +1.1.')
    expect(rows.without.home).toBeCloseTo(83.4)
    expect(rows.without.away).toBeCloseTo(74.9)
    expect(rows.without.margin).toBeCloseTo(8.5)
    expect(rows.without.total).toBeCloseTo(158.3)
  })

  it('nobody missing, or nobody who counts: no score without them', () => {
    const p = { home: team(1, 'Home', [bench]), away: team(2, 'Away'), periods: [game] }
    expect(absenceRows(p, ['home', 'away'])).toMatchObject({ any: true, counted: false, without: null })
    expect(absenceRows(null, ['home', 'away'])).toEqual({ any: false, counted: false, teams: [], without: null })
  })
})
