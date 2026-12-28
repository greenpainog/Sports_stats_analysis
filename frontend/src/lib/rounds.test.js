import { describe, expect, it } from 'vitest'
import { gameLink, neighbours, outcome, pickDetail, playerOutcome, playerRecordText, recordText, statRows, tally } from './rounds.js'

describe('round projections', () => {
  it('steps between rounds', () => {
    const rounds = [{ key: 'a' }, { key: 'b' }, { key: 'c' }]
    expect(neighbours(rounds, 'a')).toEqual({ before: null, after: 'b' })
    expect(neighbours(rounds, 'c')).toEqual({ before: 'b', after: null })
  })
  it('says what is behind a pick and how it ended', () => {
    expect(pickDetail({ kind: 'under', mean: 46.9, usual: 55 })).toBe('Projection 46.9 · league average 55')
    expect(pickDetail({ kind: 'most', mean: 7.6, usual: null })).toBe('by 7.6, projected')
    expect(outcome({ kind: 'most', result: null }, 'euroleague')).toBeNull()
    expect(outcome({ kind: 'most', result: true, actual: '38-31' }, 'euroleague')).toEqual({ won: true, text: 'Final 38-31' })
    expect(outcome({ kind: 'win', result: false, actual: '101-99' }, 'nba').text).toBe('Final 99-101')
    expect(outcome({ kind: 'over', result: true, actual: '21' }, 'nba').text).toBe('Final 21')
  })
  it('counts what came in', () => {
    expect(tally([{ result: true }, { result: false }, { result: null }])).toBe('1 of 2 came in')
    expect(tally([{ result: null }])).toBe('')
    expect(recordText({ picks: 285, won: 199, expected: 0.71 })).toBe('Season so far: 199 of 285 came in (70%); the model said 71%')
    expect(recordText({ picks: 0 })).toBe('')
  })
  it('scores player picks, leaving out who did not play', () => {
    expect(playerOutcome({ result: 'void' })).toEqual({ won: null, text: "Didn't play" })
    expect(playerOutcome({ result: 'lost', actual: 4 })).toEqual({ won: false, text: 'Got 4' })
    expect(playerRecordText({ picks: 0 })).toContain('No results yet')
    expect(playerRecordText({ picks: 10, won: 6, expected: 0.65, book_expected: 0.59, returned: 9.5 })).toContain('−5.0% per pick')
  })
  it('shows the sides in the league\'s order', () => {
    const entry = { game: { competition: 'nba' }, stats: { rebounds: [44, 41.5] } }
    expect(statRows(entry, [{ key: 'rebounds', name: 'rebounds' }, { key: 'steals', name: 'steals' }]))
      .toEqual([{ key: 'rebounds', name: 'rebounds', values: ['41.5', '44.0'] }])
    expect(gameLink({ competition: 'nba', source_game_id: '4', game_id: null }).name).toBe('preview')
  })
})
