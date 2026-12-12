import { describe, expect, it } from 'vitest'
import { AWAY_FIRST, matchupText, scoreText, sideOrder, venueWord } from './matchup.js'

describe('European leagues: home team first, no @', () => {
  it('orders and writes a game home first', () => {
    expect(sideOrder('euroleague')).toEqual(['home', 'away'])
    expect(sideOrder(undefined)).toEqual(['home', 'away'])
    expect(matchupText('euroleague', 'Maccabi', 'Zalgiris')).toBe('Maccabi – Zalgiris')
    expect(scoreText('greek_league', 'Panathinaikos', 80, 'Olympiacos', 70)).toBe('Panathinaikos 80-70 Olympiacos')
  })

  it("writes a team's own game as vs (home or neutral) or at (away)", () => {
    expect(venueWord('home', 'euroleague')).toBe('vs')
    expect(venueWord('neutral', 'euroleague')).toBe('vs')
    expect(venueWord('away', 'eurocup')).toBe('at')
  })
})

describe('a US league, once added: away first with @', () => {
  it('flips everything', () => {
    AWAY_FIRST.add('nba')
    try {
      expect(sideOrder('nba')).toEqual(['away', 'home'])
      expect(matchupText('nba', 'Knicks', 'Celtics')).toBe('Celtics @ Knicks')
      expect(scoreText('nba', 'Knicks', 110, 'Celtics', 104)).toBe('Celtics 104 @ Knicks 110')
      expect(venueWord('away', 'nba')).toBe('@')
    } finally {
      AWAY_FIRST.delete('nba')
    }
  })
})
