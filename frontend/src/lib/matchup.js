// How a game's two teams are written. European leagues (all of ours for now) put the home
// team first: "Maccabi – Zalgiris", "Maccabi 85-80 Zalgiris", and a team's own game is
// "vs X" at home, "at X" away. US leagues write the away team first with "@"
// ("Celtics @ Knicks"); add them to AWAY_FIRST when the NBA or NFL comes in.
export const AWAY_FIRST = new Set([])

/** The two sides in the order they are shown: ['home', 'away'] in Europe. */
export function sideOrder(competition) {
  return AWAY_FIRST.has(competition) ? ['away', 'home'] : ['home', 'away']
}

/** "Maccabi – Zalgiris" (or "Zalgiris @ Maccabi" in a US league). */
export function matchupText(competition, home, away) {
  return AWAY_FIRST.has(competition) ? `${away} @ ${home}` : `${home} – ${away}`
}

/** "Maccabi 85-80 Zalgiris" (or "Zalgiris 80 @ Maccabi 85" in a US league). */
export function scoreText(competition, home, homeScore, away, awayScore) {
  return AWAY_FIRST.has(competition)
    ? `${away} ${awayScore} @ ${home} ${homeScore}`
    : `${home} ${homeScore}-${awayScore} ${away}`
}

/** Before the opponent in a team's own game: 'vs' at home (or neutral), 'at' away ('@' in a US league). */
export function venueWord(venue, competition) {
  if (venue !== 'away') return 'vs'
  return AWAY_FIRST.has(competition) ? '@' : 'at'
}
