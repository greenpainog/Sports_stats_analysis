import { describe, expect, it } from 'vitest'
import {
  allowsChips, averageLine, blowoutText, counts, direction, lineChances, marketRows, oddsByMarket,
  pickOffers, picksTrackText, priceText, tableRows, toggleOut,
} from './playerpicks.js'

describe('lineChances', () => {
  it('matches the count curve worked by hand', () => {
    // Poisson (not wider): mean 2, P(X >= 2) = 1 - 3e^-2.
    const poisson = lineChances({ mean: 2, variance: 2, shrink: 1 }, 1.5)
    expect(poisson.over).toBeCloseTo(1 - 3 * Math.exp(-2), 9)
    expect(poisson.under).toBeCloseTo(3 * Math.exp(-2), 9)
    // Negative binomial, mean 2 and variance 4: P(0) = P(1) = 0.25, so over 1.5 = 0.5.
    expect(lineChances({ mean: 2, variance: 4, shrink: 1 }, 1.5).over).toBeCloseTo(0.5, 9)
    // The same numbers as the Python model (tests/test_player_projections.py): over 0.5 = 0.75.
    expect(lineChances({ mean: 2, variance: 4, shrink: 1 }, 0.5).over).toBeCloseTo(0.75, 9)
  })

  it('pulls toward 50-50 by the shrink and handles a whole-number line', () => {
    const pulled = lineChances({ mean: 2, variance: 4, shrink: 0.8 }, 0.5)
    expect(pulled.over).toBeCloseTo(0.5 + 0.8 * 0.25, 9)
    expect(pulled.over + pulled.under).toBeCloseTo(1, 9)
    const whole = lineChances({ mean: 2, variance: 4, shrink: 1 }, 1)
    expect(whole.push).toBeCloseTo(0.25, 9) // P(X = 1)
    expect(whole.under).toBeCloseTo(0.25, 9) // P(X = 0)
    expect(whole.over).toBeCloseTo(0.5, 9)
  })

  it('gives nothing without a spread or a line', () => {
    expect(lineChances({ mean: 2, variance: null, shrink: 1 }, 1.5)).toBeNull()
    expect(lineChances({ mean: 2, variance: 4, shrink: 1 }, '')).toBeNull()
    expect(lineChances({ mean: 2, variance: 4, shrink: 1 }, 'x')).toBeNull()
  })
})

describe('lines and moves', () => {
  it('puts the line at the half point next to his average', () => {
    expect(averageLine(2.3)).toBe(2.5)
    expect(averageLine(20)).toBe(20.5)
    expect(averageLine(null)).toBeNull()
  })

  it('marks a projection 0.2 spreads or more from his season average', () => {
    expect(direction({ mean: 14.3, season_average: 11.0, variance: 49 })).toBe('up') // +0.47
    expect(direction({ mean: 16.2, season_average: 18.4, variance: 49 })).toBe('down')
    expect(direction({ mean: 19.8, season_average: 20.6, variance: 62.7 })).toBe('') // -0.1
    expect(direction({ mean: 5, season_average: null, variance: 4 })).toBe('')
  })
})

const market = (key, mean, average, variance = 4) => ({
  market: key, label: key, mean, low: 1, high: 9, variance, shrink: 1, season_average: average, last_games: [], versus: [],
})

describe('rows', () => {
  const team = {
    players: [{
      player: { id: 7, name: 'Cory Joseph' }, minutes: 24.3, note: null,
      markets: [market('points', 9.4, 7.4), market('rebounds', 1.7, 1.2), market('assists', 3.2, 2.5),
        market('threes', 0.8, 0.8), market('pra', 14.3, 11.0, 49), market('steals', 0.6, null)],
    }],
  }

  it('builds the team table', () => {
    const [row] = tableRows(team)
    expect(row.minutes).toBe('24.3')
    expect(row.injury).toBeNull()
    expect(row.cells.pra).toMatchObject({ text: '14.3', dir: 'up' })
    expect(row.cells.pra.title).toBe('pra: projection 14.3 (80%: 1–9) · season 11.0')
    expect(row.cells.threes.dir).toBe('')
    expect(row.moved).toBeNull()
  })

  it('shows what a teammate\'s absence moved', () => {
    const moved = {
      players: [{
        ...team.players[0], minutes: 27.4, everyone_minutes: 24.3,
        markets: team.players[0].markets.map((m) => (m.market === 'pra' ? { ...m, everyone_mean: 13.1 } : m)),
      }],
    }
    const [row] = tableRows(moved)
    expect(row.moved).toBe('+3.1')
    expect(row.movedTitle).toBe('24.3 minutes if everyone played')
    expect(row.cells.pra.title).toBe('pra: projection 14.3 (80%: 1–9) · season 11.0 · 13.1 if everyone played')
  })

  it('shows what blowout risk took off', () => {
    expect(tableRows(team)[0].minutesTitle).toBe('24.3 projected minutes')
    const lopsided = { players: [{ ...team.players[0], minutes: 22.1, blowout_minutes: 2.2 }] }
    expect(tableRows(lopsided)[0].minutesTitle).toBe('22.1 projected minutes; 2.2 off for blowout risk')
    expect(blowoutText(null, 'Aris')).toBeNull()
    expect(blowoutText({ margin: -19.46, share: 0.291 }, 'Promitheas')).toBe(
      'The team model has Promitheas losing by 19.5: starters sit the end of lopsided games, so 29% of each '
      + 'player\'s minutes above 18 come off.')
  })

  it('shows what the opponent\'s defence moved', () => {
    const faced = {
      players: [{
        ...team.players[0],
        markets: team.players[0].markets.map((m) => (m.market === 'pra' ? { ...m, without_opponent: 13.6 } : m)),
      }],
    }
    expect(tableRows(faced)[0].cells.pra.title)
      .toBe('pra: projection 14.3 (80%: 1–9) · season 11.0 · 13.6 without the opponent\'s defence')
  })

  it('picks out what an opponent allows', () => {
    const allows = {
      games: 16,
      items: [
        { position: 'Guard', market: 'threes', label: '3-pointers made', change: 17.0 },
        { position: 'Center', market: 'rebounds', label: 'Rebounds', change: -5.6 },
        { position: 'Forward', market: 'threes', label: '3-pointers made', change: 20.5 },
        { position: 'Guard', market: 'points', label: 'Points', change: 2.9 }, // under ALLOWS_FROM
        { position: 'Forward', market: 'assists', label: 'Assists', change: 12.6 },
        { position: 'Guard', market: 'assists', label: 'Assists', change: 12.4 },
      ],
    }
    expect(allowsChips(allows)).toEqual([
      { text: 'forwards +21% 3-pointers made', dir: 'up' },
      { text: 'guards +17% 3-pointers made', dir: 'up' },
      { text: 'forwards +13% assists', dir: 'up' },
      { text: 'guards +12% assists', dir: 'up' },
    ])
    expect(allowsChips({ games: 2, items: [{ position: 'Center', label: 'Rebounds', change: -5.6 }] }))
      .toEqual([{ text: 'centers −6% rebounds', dir: 'down' }])
    expect(allowsChips(null)).toEqual([])
  })

  it('marks a player out or back in', () => {
    expect(toggleOut([82, 7], 15, false)).toBe('7,15,82')
    expect(toggleOut([82, 7], 82, true)).toBe('7')
    expect(toggleOut([82], 82, true)).toBe('')
  })

  it('orders a player\'s markets with the main ones first', () => {
    const rows = marketRows(team.players[0])
    expect(rows.map((r) => r.market)).toEqual(['points', 'rebounds', 'assists', 'pra', 'threes', 'steals'])
    expect(rows[0].averageLine).toBe(7.5)
    expect(rows.at(-1).averageLine).toBeNull()
  })

  it('says how the picks did', () => {
    expect(picksTrackText({ season: '2026-27', player_games: 1979, picks: 2604, hit_pct: 67.6, expected_pct: 65.8 }, 'Euroleague'))
      .toBe('Tested on the 2026-27 Euroleague games so far (1,979 player-games): picks like these came in 67.6% of '
        + 'the time (2,604 picks), where the model said 65.8%.')
    expect(picksTrackText(null, 'Euroleague')).toBe('')
  })
})

describe('counts', () => {
  it('lists his games', () => {
    expect(counts([25, 19, 2.5])).toBe('25, 19, 2.5')
    expect(counts([])).toBe('–')
  })
})

describe("bookmakers' lines", () => {
  const lines = [
    { player_id: 1, market: 'points', bookmaker: 'Stoiximan', line: 20.5, over_price: 1.78, under_price: 1.93 },
    { player_id: 1, market: 'points', bookmaker: 'Superbet', line: 24.5, over_price: null, under_price: 1.7 },
  ]
  it('gives a pick the price of its side and the chance at the bookmaker\'s line', () => {
    const offers = oddsByMarket({ lines }).get('1/points')
    const player = { markets: [{ market: 'points', mean: 24, variance: 36 }] }
    const found = pickOffers({ market: 'points', side: 'over', line: 19.5 }, player, offers)
    expect(found).toHaveLength(1) // Superbet has no over
    expect(found[0]).toMatchObject({ bookmaker: 'Stoiximan', line: 20.5, price: 1.78 })
    expect(found[0].chance).toBeCloseTo(lineChances(player.markets[0], 20.5).over)
    expect(oddsByMarket(null).size).toBe(0)
  })
  it('writes a line with its prices', () => {
    expect(lines.map(priceText)).toEqual(['20.5 · over 1.78, under 1.93', '24.5 · under 1.70'])
  })
})
