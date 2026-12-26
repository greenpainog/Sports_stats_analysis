// League pages: the games strip, the season's games by round, its top performances and the standings.
import { dayKey, shortDayLabel } from './dates.js'
import { venueWord } from './matchup.js'
import { formatNumber, shortLabel } from './stats.js'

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

/** The teams of some games, by name: [{ id, name }]. */
export function gameTeams(games) {
  const teams = new Map(games.flatMap((g) => [g.home, g.away]).map((t) => [t.id, { id: t.id, name: t.name }]))
  return [...teams.values()].sort((a, b) => a.name.localeCompare(b.name))
}

const PHASES = { second_round: 'Second round', play_in: 'Play-in', playoffs: 'Playoffs', final_four: 'Final Four',
  cup_final: 'NBA Cup final' }
const DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' })
const PHASE_ORDER = ['regular_season', 'second_round', 'play_in', 'playoffs', 'final_four']

/** 'Dec 5'. */
export const gameDay = (game) => DAY.format(new Date(game.start_time))

/** 'Dec 5', 'Dec 3 – Dec 5': the days some games (oldest first) were played on. */
function days(games) {
  const [first, last] = [games[0], games[games.length - 1]].map(gameDay)
  return first === last ? first : `${first} – ${last}`
}

/**
 * Games by round, for the Match history (latest: true, the last round first) and Schedule tabs:
 * [{ key, title: 'Round 19', days: 'Dec 22 – Dec 23', games }]. Greek playoff games without a round
 * number make one group. Inside a round, games follow the same direction. The NBA plays nearly every day and
 * has no rounds, so its games go by day: [{ key, title: 'Playoffs · Sat, Apr 18', days: '', games }].
 */
export function gameRounds(games, { latest = false } = {}) {
  if (byDay(games)) return gameDays(games, latest)
  const groups = new Map()
  for (const game of [...games].sort((a, b) => a.start_time.localeCompare(b.start_time))) {
    const key = `${game.phase}-${game.round_number ?? ''}`
    if (!groups.has(key)) groups.set(key, { key, phase: game.phase, round: game.round_number, games: [] })
    groups.get(key).games.push(game)
  }
  const rounds = [...groups.values()]
    .sort((a, b) => PHASE_ORDER.indexOf(a.phase) - PHASE_ORDER.indexOf(b.phase) || (a.round ?? 0) - (b.round ?? 0))
    .map(({ key, phase, round, games: list }) => ({
      key,
      title: [PHASES[phase], round ? `Round ${round}` : null].filter(Boolean).join(' · ') || 'Games',
      days: days(list),
      games: latest ? [...list].reverse() : list,
    }))
  return latest ? rounds.reverse() : rounds
}

/** True for games listed by day instead of by round. */
export const byDay = (games) => games[0]?.competition === 'nba'

function gameDays(games, latest) {
  const days = new Map()
  for (const game of [...games].sort((a, b) => a.start_time.localeCompare(b.start_time))) {
    const key = `${dayKey(new Date(game.start_time))}-${game.phase}`
    if (!days.has(key)) days.set(key, { key, title: [PHASES[game.phase], stripDay(game)].filter(Boolean).join(' · '), days: '', games: [] })
    days.get(key).games.push(game)
  }
  const list = [...days.values()]
  if (!latest) return list
  list.forEach((day) => day.games.reverse())
  return list.reverse()
}

/** 'Sat, Dec 5' for a strip card. */
export const stripDay = (game) => shortDayLabel(dayKey(new Date(game.start_time)))

export const PERFORMANCE_STATS = [
  { key: 'points', title: 'Points' },
  { key: 'pir', title: 'PIR' },
  { key: 'total_rebounds', title: 'Rebounds' },
  { key: 'assists', title: 'Assists' },
]
/** The best-games cards of a league: the NBA has its own efficiency instead of PIR. */
export const performanceStats = (competition) => (competition !== 'nba' ? PERFORMANCE_STATS
  : PERFORMANCE_STATS.map((s) => (s.key === 'pir' ? { key: 'efficiency', title: 'Efficiency' } : s)))

/**
 * What a performance line says under the player's name:
 * { result: 'W 95-85', matchup: 'vs Crvena Zvezda', also: '31 PIR · 8 REB · 4 AST' }.
 * The result comes first so a long club name can't push it out of view. `also` lists
 * the game's other stats (not the one the card ranks by).
 */
export function performanceLine(line, stat, competition) {
  const won = line.team_score != null && line.opponent_score != null ? line.team_score > line.opponent_score : null
  const others = ['points', 'pir', 'efficiency', 'total_rebounds', 'assists'].filter((s) => s !== stat && line.stats[s] != null)
  return {
    matchup: `${venueWord(line.home ? 'home' : 'away', competition)} ${line.opponent.name}`,
    result: won == null ? '' : `${won ? 'W' : 'L'} ${line.team_score}-${line.opponent_score}`,
    also: others.map((s) => `${formatNumber(line.stats[s])} ${shortLabel(s)}`).join(' · '),
  }
}

// Where the table's lines fall. Only formats we are sure of: the Euroleague's (1-6 to the
// playoffs, 7-10 to the play-in since 2023-24; before that 1-8 to the playoffs, from the first
// single table in 2016-17), the Greek league's (1-8 to the playoffs) and the NBA's (in each
// conference, 1-6 to the playoffs and 7-10 to the play-in since 2020-21). The EuroCup's and the
// older Euroleague's group formats change between seasons, so they get no lines.
const TOP_8 = [{ upTo: 8, zone: 'playoffs' }]
const PLAY_IN = [{ upTo: 6, zone: 'playoffs' }, { upTo: 10, zone: 'play-in' }]
// Seasons whose playoff teams weren't simply the top places: stopped by the pandemic (2019-20), or
// teams left out or moved, checked against the playoff games played.
const NO_ZONES = {
  euroleague: ['2019-20', '2021-22'],
  greek_league: ['2018-19', '2019-20', '2023-24', '2024-25'],
}

function zones(competition, season) {
  if (season && NO_ZONES[competition]?.includes(season)) return []
  if (competition === 'greek_league') return TOP_8
  if (competition === 'nba') return season && season < '2020-21' ? TOP_8 : PLAY_IN
  if (competition !== 'euroleague' || (season && season < '2016-17')) return []
  return season && season < '2023-24' ? TOP_8 : PLAY_IN
}
export const ZONE_LABELS = { playoffs: 'Playoffs', 'play-in': 'Play-in' }

/** 'playoffs', 'play-in' or null for a rank in a league's table (this season's format without a season). */
export function zone(competition, rank, season = null) {
  return zones(competition, season).find((z) => rank <= z.upTo)?.zone ?? null
}

/** The zones a league's table shows, for its legend: ['playoffs', 'play-in']. */
export const zonesOf = (competition, season = null) => zones(competition, season).map((z) => z.zone)

/** A group's title: 'Group A' (EuroCup), 'Eastern Conference' (NBA), '' for a single table. */
export function groupTitle(competition, name) {
  if (!name) return ''
  return competition === 'nba' ? `${name}ern Conference` : `Group ${name}`
}

export const record = (wins, losses) => `${wins}-${losses}`

/** '+128', '-8', '0'. */
export const signed = (n) => (n > 0 ? `+${n}` : String(n))
