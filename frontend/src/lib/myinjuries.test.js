import { beforeEach, describe, expect, it } from 'vitest'
import { KEEP_DAYS, candidates, change, changeParams, changesOf, changesText, readChanges, undo, withChanges } from './myinjuries.js'
import { injuryByPlayer, injuryRows } from './preview.js'

const person = (id, name) => ({ id, name, image: null })
const player = (id, name, minutes) => ({ player: person(id, name), averages: { games: 10, per_game: { minutes, points: 10 }, shooting: {} } })
const reported = (id, name, status) => ({ player: person(id, name), team_id: 2, status, note: '', source: 'Basketnews',
  source_url: 'https://basketnews.com/x', reported_at: '2026-12-27T14:00:00Z' })
const PAO = {
  team: person(2, 'Panathinaikos'),
  players: [player(44, 'Sylvain Francisco', 23.5), player(7, 'Kendrick Nunn', 24.3), player(20, 'Konstantinos Mitoglou', 15),
    player(9, 'Vassílis Toliópoulos', 5), player(11, 'Out Already', 30)],
  injuries: [reported(20, 'Konstantinos Mitoglou', 'questionable'), reported(11, 'Out Already', 'out')],
}

describe('my changes to the injury report', () => {
  beforeEach(() => {
    for (const [league, id] of [['euroleague', 2], ['nba', 2]]) for (const c of [...changesOf(league, id)]) undo(league, id, c.id)
  })

  it('are per team in every European league, and apart from the NBA', () => {
    change('euroleague', 2, person(44, 'Sylvain Francisco'), true)
    expect(changesOf('greek_league', 2).map((c) => c.id)).toEqual([44])
    expect(changesOf('nba', 2)).toEqual([]) // team 2 is another club there
    change('greek_league', 2, person(44, 'Sylvain Francisco'), false)
    expect(changesOf('euroleague', 2)).toMatchObject([{ id: 44, out: false }]) // the last word counts, once
    undo('euroleague', 2, 44)
    expect(changesOf('euroleague', 2)).toEqual([])
  })

  it('add a player as out and take one off, leaving the report as it was', () => {
    const at = '2026-12-27T15:00:00Z'
    const team = withChanges(PAO, [{ id: 44, name: 'Sylvain Francisco', out: true, at }, { id: 11, name: 'Out Already', out: false, at }])
    expect(injuryRows(team).map((r) => [r.player.name, r.label, r.mine ?? false]))
      .toEqual([['Sylvain Francisco', 'Out', true], ['Konstantinos Mitoglou', 'Questionable', false]])
    expect(team.taken_off.map((p) => p.name)).toEqual(['Out Already'])
    expect(injuryByPlayer(team).get(44).status).toBe('out')
    expect(PAO.injuries).toHaveLength(2)
    expect(withChanges(PAO, [])).toBe(PAO)
  })

  it('turn a questionable player into an out one', () => {
    const team = withChanges(PAO, [{ id: 20, name: 'Konstantinos Mitoglou', out: true, at: '2026-12-27T15:00:00Z' }])
    expect(team.injuries.map((i) => [i.player.id, i.status])).toEqual([[20, 'out'], [11, 'out']])
  })

  it('go to the API as ids, and into words', () => {
    const params = changeParams([{ id: 44, out: true }, { id: 7, out: true }, { id: 11, out: false }])
    expect(params).toEqual({ add: '7,44', remove: '11' })
    expect(changesText(params)).toBe(', with your changes: 2 added, 1 taken off')
    expect(changesText(changeParams([]))).toBe('')
  })

  it('are dropped when old or broken', () => {
    const now = Date.parse('2026-12-27T12:00:00Z')
    const saved = (days) => ({ id: 1, name: 'A', out: true, at: new Date(now - days * 86400000).toISOString() })
    expect(readChanges(JSON.stringify({ 'europe/2': [saved(KEEP_DAYS + 1), saved(1), { id: 'x' }, null], 'europe/3': 'no' }), now))
      .toEqual({ 'europe/2': [saved(1)] })
    for (const text of [null, 'not json', '[]', '5']) expect(readChanges(text, now)).toEqual({})
  })
})

describe('the list behind the +', () => {
  const names = (text) => candidates(PAO, text).map((r) => r.player.name)
  it('has the roster by minutes, without who is already out', () => {
    expect(names('')).toEqual(['Kendrick Nunn', 'Sylvain Francisco', 'Konstantinos Mitoglou', 'Vassílis Toliópoulos'])
    expect(candidates(PAO, 'mito')[0].status).toBe('questionable')
  })
  it('finds names by any part, without accents', () => {
    expect(names('franc')).toEqual(['Sylvain Francisco'])
    expect(names('toliop vas')).toEqual(['Vassílis Toliópoulos'])
    expect(names('zzz')).toEqual([])
  })
})
