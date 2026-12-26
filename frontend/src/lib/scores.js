// Game cards on the Scores page: what each card says, from a GET /games game.
import { timeLabel } from './dates.js'
import { LEAGUES } from './stats.js'

/** The card's top-left label: the result state or the local start time. */
export function statusLabel(game) {
  if (game.status === 'final') return 'Final'
  if (game.status === 'in_progress') return 'In progress'
  if (game.status === 'awaiting_result') return 'Result pending'
  return game.time_confirmed ? timeLabel(game.start_time) : 'Time TBA'
}

/** 'home', 'away' or null: who won a final game. */
export function winner(game) {
  if (game.status !== 'final' || game.home_score == null || game.away_score == null) return null
  if (game.home_score === game.away_score) return null
  return game.home_score > game.away_score ? 'home' : 'away'
}

/** Short badge text until real logos arrive: 'Real Madrid' -> 'RM', 'Olympiacos' -> 'OLY', 'PAOK' -> 'PAOK'. */
export function initials(name) {
  const words = name.replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter((w) => w && /\p{Lu}|\d/u.test(w[0]))
  if (words.length === 0) return name.slice(0, 3).toUpperCase()
  if (words.length === 1) return words[0].slice(0, words[0].length <= 4 ? 4 : 3).toUpperCase()
  return words.slice(0, 3).map((w) => w[0]).join('').toUpperCase()
}

/** A steady hue per team name, so a team's badge always has the same color. */
export function teamHue(name) {
  let hash = 0
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) % 360
  return hash
}

/** 'Round 9 · PAOK SPORTS ARENA', 'Playoffs · Round 2', ... (empty parts left out). */
export function cardFooter(game) {
  const phase = { regular_season: null, second_round: 'Second round', play_in: 'Play-in', playoffs: 'Playoffs', final_four: 'Final Four', cup_final: 'NBA Cup final' }[game.phase]
  return [phase, game.round_number ? `Round ${game.round_number}` : null, game.venue].filter(Boolean).join(' · ')
}

/** Games split by league, in LEAGUES order: [{ league, games }], leagues with no games left out. */
export function byLeague(games) {
  return LEAGUES.map((league) => ({ league, games: games.filter((g) => g.competition === league.id) }))
    .filter((group) => group.games.length > 0)
}
