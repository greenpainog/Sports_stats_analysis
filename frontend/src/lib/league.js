// League pages: the games strip, the round's top performances and the standings.
import { dayKey, shortDayLabel } from './dates.js'
import { formatNumber, shortLabel } from './stats.js'

export const STRIP_DAYS = 7 // the strip asks for this many days back and ahead
export const STRIP_GAMES = 8 // at most this many results, and this many upcoming games

/**
 * The strip's games, oldest first: the latest STRIP_GAMES results, then the next
 * STRIP_GAMES games not finished yet (in progress, waiting for the result, or scheduled).
 */
export function stripGames(games, limit = STRIP_GAMES) {
  const byStart = [...games].sort((a, b) => a.start_time.localeCompare(b.start_time))
  const played = byStart.filter((g) => g.status === 'final').slice(-limit)
  const coming = byStart.filter((g) => g.status !== 'final').slice(0, limit)
  return { played, coming }
}

/** 'Sat, Dec 5' for a strip card. */
export const stripDay = (game) => shortDayLabel(dayKey(new Date(game.start_time)))

const PHASES = { second_round: 'Second round', play_in: 'Play-in', playoffs: 'Playoffs', final_four: 'Final Four' }

/**
 * The performances heading: 'Round 15 · 7 of 10 games played', 'Round 8 · all 7 games played',
 * or for games without round numbers 'Playoffs · Nov 29 – Dec 5'.
 */
export function roundHeading(p) {
  const round = p.round_number ? `Round ${p.round_number}` : null
  const parts = [PHASES[p.phase], round]
  if (p.games_in_round == null) {
    const first = shortDayLabel(dayKey(new Date(p.first_game))).replace(/^\w+, /, '')
    const last = shortDayLabel(dayKey(new Date(p.last_game))).replace(/^\w+, /, '')
    parts.push(first === last ? first : `${first} – ${last}`)
  } else if (p.games_played >= p.games_in_round) {
    parts.push(`all ${p.games_in_round} games played`)
  } else {
    parts.push(`${p.games_played} of ${p.games_in_round} games played`)
  }
  return parts.filter(Boolean).join(' · ')
}

export const PERFORMANCE_STATS = [
  { key: 'points', title: 'Points' },
  { key: 'pir', title: 'PIR' },
  { key: 'total_rebounds', title: 'Rebounds' },
  { key: 'assists', title: 'Assists' },
]

/**
 * What a performance line says under the player's name:
 * { result: 'W 95-85', matchup: 'vs Crvena Zvezda', also: '31 PIR · 8 REB · 4 AST' }.
 * The result comes first so a long club name can't push it out of view. `also` lists
 * the game's other stats (not the one the card ranks by).
 */
export function performanceLine(line, stat) {
  const won = line.team_score != null && line.opponent_score != null ? line.team_score > line.opponent_score : null
  const others = ['points', 'pir', 'total_rebounds', 'assists'].filter((s) => s !== stat && line.stats[s] != null)
  return {
    matchup: `${line.home ? 'vs' : 'at'} ${line.opponent.name}`,
    result: won == null ? '' : `${won ? 'W' : 'L'} ${line.team_score}-${line.opponent_score}`,
    also: others.map((s) => `${formatNumber(line.stats[s])} ${shortLabel(s)}`).join(' · '),
  }
}

// Where the table's lines fall. Only formats we are sure of: the Euroleague's (1-6 to the
// playoffs, 7-10 to the play-in) and the Greek league's (1-8 to the playoffs). The EuroCup's
// group format changes between seasons, so it gets no lines.
const ZONES = {
  euroleague: [{ upTo: 6, zone: 'playoffs' }, { upTo: 10, zone: 'play-in' }],
  greek_league: [{ upTo: 8, zone: 'playoffs' }],
}
export const ZONE_LABELS = { playoffs: 'Playoffs', 'play-in': 'Play-in' }

/** 'playoffs', 'play-in' or null for a rank in a league's table. */
export function zone(competition, rank) {
  return (ZONES[competition] ?? []).find((z) => rank <= z.upTo)?.zone ?? null
}

/** The zones a league's table shows, for its legend: ['playoffs', 'play-in']. */
export const zonesOf = (competition) => (ZONES[competition] ?? []).map((z) => z.zone)

export const record = (wins, losses) => `${wins}-${losses}`

/** '+128', '-8', '0'. */
export const signed = (n) => (n > 0 ? `+${n}` : String(n))
