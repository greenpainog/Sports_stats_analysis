// The player page: turning a GET /players/{id} answer into what the page shows.
// Plain functions (no Vue), so they are easy to test.
import { minutesText, shooting } from './boxscore.js'
import { venueWord } from './matchup.js'
import { formatDate } from './results.js'
import { PHASE_NAMES } from './team.js'
import { LEAGUES, formatAverage, formatNumber, leagueName } from './stats.js'

const BORN = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
const MONTH = new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const WHEN = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const DAY = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })

export const leagueShort = (id) => LEAGUES.find((l) => l.id === id)?.short ?? id ?? ''

/** "+5", "-3", "0"; blank-safe. */
export function signed(value) {
  if (value === null || value === undefined) return '–'
  const text = formatAverage(value)
  return value > 0 ? `+${text}` : text
}

/** The bio as label/value pairs; facts the source doesn't have are left out. */
export function bioFacts(bio) {
  if (!bio) return []
  const facts = []
  if (bio.position) facts.push({ label: 'Position', value: bio.position })
  if (bio.jersey) facts.push({ label: 'Number', value: `#${bio.jersey}` })
  if (bio.height_cm) facts.push({ label: 'Height', value: `${bio.height_cm} cm` })
  if (bio.weight_kg) facts.push({ label: 'Weight', value: `${bio.weight_kg} kg` })
  if (bio.birth_date) {
    const born = BORN.format(new Date(`${bio.birth_date}T00:00:00Z`))
    facts.push({ label: 'Age', value: bio.age != null ? `${bio.age} (born ${born})` : `born ${born}` })
  }
  if (bio.country) facts.push({ label: 'Nationality', value: bio.country })
  if (bio.birth_country && bio.birth_country !== bio.country) facts.push({ label: 'Born in', value: bio.birth_country })
  return facts
}

const pct = (shot) => (shot?.pct == null ? '–' : formatAverage(shot.pct))

/** Columns of an averages table (seasons, career, splits). */
export const AVERAGE_COLUMNS = [
  { key: 'games', label: 'GP', title: 'Games played' },
  { key: 'record', label: 'W-L', title: "His team's record in those games" },
  { key: 'minutes', label: 'MIN', title: 'Minutes per game' },
  { key: 'points', label: 'PTS', title: 'Points per game', strong: true },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds per game' },
  { key: 'assists', label: 'AST', title: 'Assists per game' },
  { key: 'steals', label: 'STL', title: 'Steals per game', wide: true },
  { key: 'blocks', label: 'BLK', title: 'Blocks per game', wide: true },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers per game', wide: true },
  { key: 'fg_pct', label: 'FG%', title: 'Field goal percentage' },
  { key: 'fg3_pct', label: '3P%', title: 'Three-point percentage' },
  { key: 'ft_pct', label: 'FT%', title: 'Free throw percentage', wide: true },
  { key: 'plus_minus', label: '+/-', title: 'Plus-minus per game (not recorded in the Greek league)', wide: true },
  { key: 'pir', label: 'PIR', title: 'Performance index rating per game' },
]

/** One averages row's cells, keyed like AVERAGE_COLUMNS. */
export function averageCells(avg) {
  const per = avg.per_game ?? {}
  return {
    games: String(avg.games),
    record: `${avg.wins}-${avg.losses}`,
    minutes: formatAverage(per.minutes),
    points: formatAverage(per.points),
    total_rebounds: formatAverage(per.total_rebounds),
    assists: formatAverage(per.assists),
    steals: formatAverage(per.steals),
    blocks: formatAverage(per.blocks),
    turnovers: formatAverage(per.turnovers),
    fg_pct: pct(avg.shooting?.fg_pct),
    fg3_pct: pct(avg.shooting?.fg3_pct),
    ft_pct: pct(avg.shooting?.ft_pct),
    plus_minus: signed(per.plus_minus),
    pir: formatAverage(per.pir),
    efficiency: formatAverage(per.efficiency),
  }
}

/** The seasons table: one row per league and season, then a Career row per league. The NBA has a row of its own for
 *  the playoffs. */
export function seasonRows(page) {
  const row = (s, label) => ({
    key: `${s.competition}-${s.season}-${s.phase ?? ''}`, label: s.phase === 'playoffs' ? `${label} playoffs` : label, league: leagueShort(s.competition), leagueName: leagueName(s.competition),
    teams: s.teams.map((t) => t.name).join(', '), career: s.season === 'career', cells: averageCells(s.averages),
  })
  return [...page.seasons.map((s) => row(s, s.season)), ...page.career.map((s) => row(s, 'Career'))]
}

/** Columns of the game log. */
export const GAME_COLUMNS = [
  { key: 'minutes', label: 'MIN', title: 'Minutes' },
  { key: 'points', label: 'PTS', title: 'Points', strong: true },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds' },
  { key: 'assists', label: 'AST', title: 'Assists' },
  { key: 'steals', label: 'STL', title: 'Steals', wide: true },
  { key: 'blocks', label: 'BLK', title: 'Blocks', wide: true },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers', wide: true },
  { key: 'fg', label: 'FG', title: 'Field goals made/attempted' },
  { key: 'fg3', label: '3P', title: 'Three-pointers made/attempted' },
  { key: 'ft', label: 'FT', title: 'Free throws made/attempted', wide: true },
  { key: 'plus_minus', label: '+/-', title: 'Plus-minus', wide: true },
  { key: 'pir', label: 'PIR', title: 'Performance index rating' },
]

const count = (value) => (value === null || value === undefined ? '–' : formatNumber(value))

/** The game log's rows, newest first as given. */
export function gameRows(games) {
  return games.map((g) => {
    const scored = g.team_score != null && g.opponent_score != null
    const won = scored && g.team_score > g.opponent_score
    const s = g.stats
    return {
      id: g.game_id,
      date: formatDate(g.start_time),
      league: leagueShort(g.competition),
      leagueName: leagueName(g.competition),
      at: venueWord(g.venue, g.competition),
      opponent: g.opponent, // { id, name, image }
      result: scored ? `${won ? 'W' : 'L'} ${g.team_score}-${g.opponent_score}` : '–',
      won,
      started: g.started,
      cells: {
        minutes: s.minutes || (s.minutes === 0 && g.competition === 'nba') ? minutesText(s.minutes, g.competition) : '–',
        points: count(s.points),
        total_rebounds: count(s.total_rebounds),
        assists: count(s.assists),
        steals: count(s.steals),
        blocks: count(s.blocks),
        turnovers: count(s.turnovers),
        fg: shooting(s, 'fg') || '–',
        fg3: shooting(s, 'fg3') || '–',
        ft: shooting(s, 'ft') || '–',
        plus_minus: s.plus_minus == null ? '–' : `${s.plus_minus > 0 ? '+' : ''}${formatNumber(s.plus_minus)}`,
        pir: count(s.pir),
        efficiency: count(s.efficiency),
      },
    }
  })
}

const PER_GAME = ['minutes', 'points', 'total_rebounds', 'assists', 'steals', 'blocks', 'turnovers', 'pir', 'efficiency', 'plus_minus']
const SHOTS = { fg_pct: [['fg2_made', 'fg3_made'], ['fg2_attempted', 'fg3_attempted']],
  fg3_pct: [['fg3_made'], ['fg3_attempted']], ft_pct: [['ft_made'], ['ft_attempted']] }

/** Averages over game log rows, like the API's (a stat counts only the games that recorded it). */
export function averagesOf(games) {
  const played = games.filter((g) => g.team_score != null && g.opponent_score != null)
  const wins = played.filter((g) => g.team_score > g.opponent_score).length
  const per_game = {}
  for (const stat of PER_GAME) {
    const values = games.map((g) => g.stats[stat]).filter((v) => v !== null && v !== undefined)
    per_game[stat] = values.length ? values.reduce((a, b) => a + b, 0) / values.length : null
  }
  const shootingOut = {}
  for (const [stat, [madeCols, triedCols]] of Object.entries(SHOTS)) {
    const add = (cols) => games.reduce((total, g) => total + cols.reduce((t, c) => t + (g.stats[c] ?? 0), 0), 0)
    const made = add(madeCols)
    const attempted = add(triedCols)
    shootingOut[stat] = { made, attempted, pct: attempted ? (100 * made) / attempted : null }
  }
  return { games: games.length, wins, losses: played.length - wins, per_game, shooting: shootingOut }
}

/** The splits of one season's games: groups of rows, each { label, cells }. Empty rows are left out. */
export function splits(games) {
  const group = (title, parts) => ({
    title,
    rows: parts.filter(([, list]) => list.length).map(([label, list]) => ({ label, cells: averageCells(averagesOf(list)) })),
  })
  const by = (pick) => games.reduce((map, g) => map.set(pick(g), [...(map.get(pick(g)) ?? []), g]), new Map())
  const leagues = by((g) => g.competition)
  const months = by((g) => g.start_time.slice(0, 7))
  const groups = [
    group('Overall', [['All games', games]]),
    group('Location', [['Home', games.filter((g) => g.venue === 'home')], ['Away', games.filter((g) => g.venue === 'away')],
      ['Neutral', games.filter((g) => g.venue === 'neutral')]]),
    group('Result', [['Wins', games.filter((g) => g.team_score > g.opponent_score)],
      ['Losses', games.filter((g) => g.team_score < g.opponent_score)]]),
  ]
  if (leagues.size > 1) {
    groups.push(group('League', LEAGUES.filter((l) => leagues.has(l.id)).map((l) => [l.name, leagues.get(l.id)])))
  }
  if (leagues.size === 1 && leagues.has('nba')) { // its averages are the regular season's
    groups.push(group('Phase', Object.entries(PHASE_NAMES).map(([id, name]) => [name, games.filter((g) => g.phase === id)])))
  }
  groups.push(group('Month', [...months.entries()].sort((a, b) => b[0].localeCompare(a[0]))
    .map(([month, list]) => [MONTH.format(new Date(`${month}-01T00:00:00Z`)), list])))
  return groups.filter((g) => g.rows.length)
}

/** The next game in words: "Fri 11 Dec, 20:15 · Euroleague · vs Olympiacos". */
export function nextGameLine(next) {
  if (!next) return null
  const when = next.time_confirmed ? WHEN.format(new Date(next.start_time)) : `${DAY.format(new Date(next.start_time))}, time to be confirmed`
  return `${when} · ${leagueName(next.competition)} · ${venueWord(next.venue, next.competition)} ${next.opponent.name}`
}

/** His record against the next opponent in words, or null if he never played them. */
export function versusLine(next) {
  const v = next?.versus
  if (!v) return null
  const per = v.per_game
  return `In ${v.games} game${v.games === 1 ? '' : 's'} against them: ${formatAverage(per.points)} points, ` +
    `${formatAverage(per.total_rebounds)} rebounds, ${formatAverage(per.assists)} assists per game; ` +
    `his team went ${v.wins}-${v.losses}.`
}

/** The seasons he has a game log for, newest first, each once. */
export const logSeasons = (page) => [...new Set(page.seasons.map((s) => s.season))]
