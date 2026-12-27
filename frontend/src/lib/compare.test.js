import { describe, expect, it } from 'vitest'
import {
  ADVANCED_GROUPS, COMPARE_GROUPS, advancedGroups, compareGroups, venueCaption, venueStats,
} from './compare.js'

const line = (stat, value, rank, opponent = null, opponentRank = null) =>
  ({ stat, value, rank, opponent, opponent_rank: opponentRank })

const preview = {
  team_count: 20,
  home: { stats: [
    line('points', 88.4, 2, 80.1, 5), line('paint_points', 36.9, 9, 34.2, 6), line('fg3_pct', 38.21, 3, 34.0, 4),
    line('blocks_against', 2.3, 6, 2.4, 13), line('pace', 72.1, 4), line('ast_to', 1.456, 1),
  ] },
  away: { stats: [
    line('points', 84.0, 10, 78.2, 1), line('fg3_pct', 35.0, 12, 36.1, 15),
    line('blocks_against', 3.1, 18, 3.0, 2), line('pace', 70.5, 15), line('ast_to', 1.2, 9),
  ] },
}

describe('the Compare tab', () => {
  it("lists each team's own numbers by group, marking the better one", () => {
    const groups = compareGroups(preview)
    expect(groups.map((g) => g.title)).toEqual(['Scoring and shooting', 'Defense and fouls'])
    const [points, paint] = groups[0].rows
    expect(points).toEqual({
      stat: 'points', label: 'Points', better: 'home',
      home: { value: '88.4', rank: '2nd', tone: 'top' }, away: { value: '84.0', rank: '10th', tone: '' },
    })
    expect(paint.away).toEqual({ value: '–', rank: '', tone: '' }) // the away team has no such stat
    expect(paint.better).toBeNull()
    const rows = Object.fromEntries(groups.flatMap((g) => g.rows).map((r) => [r.stat, r]))
    expect(rows.fg3_pct.home.value).toBe('38.2%')
    expect(rows.blocks_against.better).toBe('home') // fewer shots blocked is better
    expect(rows.pace).toBeUndefined() // advanced stats have their own tab
  })

  it("lists the advanced stats on their own tab, with the defence's numbers", () => {
    const groups = advancedGroups({ ...preview, home: { stats: [...preview.home.stats, line('efg_pct', 54.2, 2, 49.9, 3)] } })
    const rows = Object.fromEntries(groups.flatMap((g) => g.rows).map((r) => [r.stat, r]))
    expect(rows.ast_to.home.value).toBe('1.46')
    expect(rows.pace.better).toBeNull() // neither good nor bad
    expect(rows.efg_pct.home).toEqual({ value: '54.2%', rank: '2nd', tone: 'top' })
    expect(rows['efg_pct:opponent']).toMatchObject({ label: "Opponents' eFG%", home: { value: '49.9%', rank: '3rd' } })
    expect(rows['efg_pct:opponent'].away).toEqual({ value: '–', rank: '', tone: '' })
  })

  it('shows what opponents did in the Allowed view, box-score stats only', () => {
    const groups = compareGroups(preview, 'allowed')
    const rows = Object.fromEntries(groups.flatMap((g) => g.rows).map((r) => [r.stat, r]))
    expect(rows.points.home.value).toBe('80.1')
    expect(rows.points.better).toBe('away') // allowed fewer: ranked 1st
    expect(rows.blocks_against.label).toBe('Opponent shots blocked') // ones the team blocked
    expect(rows.blocks_against.better).toBe('away')
    expect(rows.pace).toBeUndefined()
    expect(rows.ast_to).toBeUndefined()
  })

  it('covers every stat the team page sends', () => {
    const stats = COMPARE_GROUPS.flatMap((g) => g.rows.map(([stat]) => stat))
    expect(new Set(stats).size).toBe(stats.length)
    expect(stats).toHaveLength(27) // PIR and efficiency: a league has one of them
    const advanced = ADVANCED_GROUPS.flatMap((g) => g.rows.map(([stat, , side]) => `${stat}:${side ?? 'own'}`))
    expect(new Set(advanced).size).toBe(advanced.length)
    expect(advanced.filter((r) => r.endsWith(':own'))).toHaveLength(19) // every advanced stat
  })
})

describe('home and away numbers', () => {
  const team = {
    record: { wins: 8, losses: 1 },
    stats: [line('points', 84.7, 2)],
    venue_stats: { home: { games: 2, stats: [line('points', 95.0, 1)] }, away: { games: 7, stats: [line('points', 81.7, 3)] } },
  }
  const other = {
    record: { wins: 9, losses: 0 },
    stats: [line('points', 84.1, 4)],
    venue_stats: { home: { games: 1, stats: [line('points', 88.8, 3)] }, away: { games: 0, stats: [] } },
  }
  const both = { team_count: 14, home: team, away: other }

  it('picks each team its own games', () => {
    expect(venueStats(team)).toBe(team.stats)
    expect(venueStats(team, 'away')[0].value).toBe(81.7)
    expect(venueStats({ stats: [] }, 'home')).toEqual([]) // an older answer without venue_stats
    const [points] = compareGroups(both, 'own', { home: 'home', away: 'all' })[0].rows
    expect([points.home.value, points.home.rank, points.away.value, points.better]).toEqual(['95.0', '1st', '84.1', 'home'])
  })

  it('shows a dash for a team with no games there', () => {
    const [points] = compareGroups(both, 'own', { home: 'all', away: 'away' })[0].rows
    expect(points.away).toEqual({ value: '–', rank: '', tone: '' })
  })

  it('says how many games count', () => {
    expect(venueCaption(team)).toBe('All 9 games')
    expect(venueCaption(team, 'home')).toBe('Home · 2 games')
    expect(venueCaption(other, 'home')).toBe('Home · 1 game')
    expect(venueCaption(other, 'away')).toBe('Away · 0 games')
  })
})
