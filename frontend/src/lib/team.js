// The team page: turning a GET /teams/{id} answer into what the page shows.
// Plain functions (no Vue), so they are easy to test.
import { venueWord } from './matchup.js'
import { formatDate } from './results.js'
import { formatAverage, formatNumber, isOpponentStat, leagueName, longLabel, ownStat, shortLabel, toFixed } from './stats.js'
import { leagueShort, signed } from './player.js'

const MONTH = new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const WHEN = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const DAY = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })

export const PHASE_NAMES = {
  regular_season: 'Regular season', second_round: 'Second round', play_in: 'Play-in', playoffs: 'Playoffs', final_four: 'Final Four',
  cup_final: 'NBA Cup final',
}
const NBA_ROUNDS = ['', 'First round', 'Conference semifinals', 'Conference finals', 'NBA Finals']
const PERCENT = new Set(['fg_pct', 'fg2_pct', 'fg3_pct', 'ft_pct', 'efg_pct', 'ts_pct', 'tov_pct', 'oreb_pct', 'dreb_pct',
  'fg3a_rate', 'ast_pct', 'stl_pct', 'blk_pct', 'forced_tov_pct', 'pts_from_paint_pct'])
const SIGNED = new Set(['net_rating'])

/** 1 -> "1st", 2 -> "2nd", 13 -> "13th", 22 -> "22nd". */
export function ordinal(n) {
  if (n === null || n === undefined) return '–'
  const teen = n % 100 >= 11 && n % 100 <= 13
  const suffix = teen ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] ?? 'th')
  return `${n}${suffix}`
}

/** A team stat's value as shown: "85.7", "48.3%", "+10.0". */
export function statValue(stat, value) {
  if (value === null || value === undefined) return '–'
  if (PERCENT.has(stat)) return `${formatAverage(value)}%`
  if (SIGNED.has(stat)) return signed(value)
  return stat === 'ast_to' || stat === 'ft_rate' ? toFixed(value, 2) : formatAverage(value)
}

// Neither good nor bad: rank 1 is just the highest (pace: the fastest).
export const NEUTRAL_STATS = new Set(['pace', 'possessions', 'fg3a_rate', 'pts_from_paint_pct', 'minutes', 'games'])

// Less is better for a team's own number (the same rule as analysis/teams.py).
const LOWER_IS_BETTER = new Set(['turnovers', 'fouls_committed', 'blocks_against', 'tov_pct', 'def_rating', 'points_against'])
// What opponents did: less is better, except these (more is better: forced, drawn, blocked).
const ALLOWED_HIGHER_IS_BETTER = new Set(['turnovers', 'fouls_committed', 'blocks_against', 'forced_turnovers', 'forced_tov_pct'])

/**
 * Which side's number is better: 'a', 'b' or null (equal, missing or neither good nor bad). By the numbers, not
 * the ranks: a home and an away rank come from two different lists.
 */
export function betterSide(stat, a, b, allowed = false) {
  if (isOpponentStat(stat)) return betterSide(ownStat(stat), a, b, true)
  if (NEUTRAL_STATS.has(stat) || a === null || a === undefined || b === null || b === undefined || a === b) return null
  const lower = allowed ? !ALLOWED_HIGHER_IS_BETTER.has(stat) : LOWER_IS_BETTER.has(stat)
  return (lower ? a < b : a > b) ? 'a' : 'b'
}

/** "top" for ranks in the best quarter of the league, "bottom" for the worst quarter, else "". */
export function rankTone(rank, teams, stat = null) {
  if (!rank || !teams || NEUTRAL_STATS.has(stat)) return ''
  if (rank <= Math.ceil(teams / 4)) return 'top'
  if (rank > teams - Math.ceil(teams / 4)) return 'bottom'
  return ''
}

/** The stats tab: box-score rows (with what opponents did) and advanced rows. */
export function statTables(page) {
  const row = (s) => ({
    stat: s.stat, label: shortLabel(s.stat), name: longLabel(s.stat),
    value: statValue(s.stat, s.value), rank: ordinal(s.rank), tone: rankTone(s.rank, page.team_count, s.stat),
    note: NEUTRAL_STATS.has(s.stat) ? '1st = fastest' : '',
    opponent: statValue(s.stat, s.opponent), opponentRank: ordinal(s.opponent_rank),
    opponentTone: rankTone(s.opponent_rank, page.team_count),
  })
  const box = page.stats.filter((s) => s.opponent !== null && s.opponent !== undefined).map(row)
  const advanced = page.stats.filter((s) => s.opponent === null || s.opponent === undefined).map(row)
  return { box, advanced }
}

/** The overview's stat cards: a few headline numbers with their league rank. */
export const KEY_STATS = ['points', 'net_rating', 'off_rating', 'def_rating', 'total_rebounds', 'assists', 'fg3_pct', 'turnovers']
export function keyStats(page) {
  const lines = new Map(page.stats.map((s) => [s.stat, s]))
  const cards = []
  for (const stat of KEY_STATS) {
    const s = lines.get(stat)
    if (!s) continue
    cards.push({ stat, label: longLabel(stat), value: statValue(stat, s.value), rank: ordinal(s.rank),
      tone: rankTone(s.rank, page.team_count) })
    if (stat === 'points' && s.opponent != null) {
      cards.push({ stat: 'points_allowed', label: 'points allowed', value: statValue(stat, s.opponent),
        rank: ordinal(s.opponent_rank), tone: rankTone(s.opponent_rank, page.team_count) })
    }
  }
  return cards
}

/** "2nd in the Euroleague" / "1st in group B" / "4th in the East" / null before any regular-season game. */
export function placeLine(page) {
  if (!page.standing) return null
  const where = page.competition === 'nba' ? `the ${page.standings.name}` : page.standings?.name ? `group ${page.standings.name}` : `the ${leagueName(page.competition)}`
  return `${ordinal(page.standing.rank)} in ${where}`
}

const pct = (made, attempted) => (attempted ? formatAverage((100 * made) / attempted) : '–')

/** Columns of the schedule (played games). */
export const GAME_COLUMNS = [
  { key: 'points', label: 'PTS', title: 'Points', strong: true },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds' },
  { key: 'assists', label: 'AST', title: 'Assists' },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers', wide: true },
  { key: 'steals', label: 'STL', title: 'Steals', wide: true },
  { key: 'fg2', label: '2P', title: 'Two-pointers made/attempted', wide: true },
  { key: 'fg3', label: '3P', title: 'Three-pointers made/attempted' },
  { key: 'ft', label: 'FT', title: 'Free throws made/attempted', wide: true },
  { key: 'pir', label: 'PIR', title: 'Performance index rating', wide: true },
]

const made = (s, kind) => (s[`${kind}_attempted`] == null ? '–' : `${formatNumber(s[`${kind}_made`] ?? 0)}/${formatNumber(s[`${kind}_attempted`])}`)

/** The played games, newest first, with what the schedule shows. */
export function gameRows(games, competition) {
  return [...games].reverse().map((g) => {
    const won = g.team_score > g.opponent_score
    const s = g.stats
    return {
      id: g.game_id,
      date: formatDate(g.start_time),
      round: roundText(g.phase, g.round_number),
      at: venueWord(g.venue, competition),
      opponent: g.opponent,
      result: `${won ? 'W' : 'L'} ${g.team_score}-${g.opponent_score}`,
      won,
      margin: g.team_score - g.opponent_score,
      record: `${g.wins}-${g.losses}`,
      cells: {
        points: formatNumber(s.points ?? g.team_score),
        total_rebounds: formatNumber(s.total_rebounds),
        assists: formatNumber(s.assists),
        turnovers: formatNumber(s.turnovers),
        steals: formatNumber(s.steals),
        fg2: made(s, 'fg2'),
        fg3: made(s, 'fg3'),
        ft: made(s, 'ft'),
        pir: formatNumber(s.pir),
        efficiency: formatNumber(s.efficiency),
      },
    }
  })
}

/** "R12" in the regular season, else the phase name ("Playoffs"). */
export function roundText(phase, round) {
  if (phase && phase !== 'regular_season') return PHASE_NAMES[phase] ?? phase
  return round ? `R${round}` : ''
}

/** Upcoming games in words. */
export function upcomingRows(upcoming, competition) {
  return upcoming.map((u) => ({
    key: `${u.start_time}-${u.opponent.id}`,
    sourceId: u.source_game_id,
    when: u.time_confirmed ? WHEN.format(new Date(u.start_time)) : `${DAY.format(new Date(u.start_time))}, time TBC`,
    round: roundText(u.phase, u.round_number),
    at: venueWord(u.venue, competition),
    opponent: u.opponent,
    arena: u.arena,
  }))
}

/** Columns of the splits tables. */
export const SPLIT_COLUMNS = [
  { key: 'games', label: 'GP', title: 'Games played' },
  { key: 'record', label: 'W-L', title: 'Record', strong: true },
  { key: 'points', label: 'PTS', title: 'Points per game' },
  { key: 'allowed', label: 'OPP', title: 'Points allowed per game' },
  { key: 'margin', label: '+/-', title: 'Average margin' },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds per game', wide: true },
  { key: 'assists', label: 'AST', title: 'Assists per game', wide: true },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers per game', wide: true },
  { key: 'fg3_pct', label: '3P%', title: 'Three-point percentage' },
  { key: 'ft_pct', label: 'FT%', title: 'Free throw percentage', wide: true },
]

const mean = (games, pick) => {
  const values = games.map(pick).filter((v) => v !== null && v !== undefined)
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null
}
const sum = (games, stat) => games.reduce((total, g) => total + (g.stats[stat] ?? 0), 0)

/** One splits row's cells over some games. */
export function splitCells(games) {
  const wins = games.filter((g) => g.team_score > g.opponent_score).length
  return {
    games: String(games.length),
    record: `${wins}-${games.length - wins}`,
    points: formatAverage(mean(games, (g) => g.team_score)),
    allowed: formatAverage(mean(games, (g) => g.opponent_score)),
    margin: signed(mean(games, (g) => g.team_score - g.opponent_score)),
    total_rebounds: formatAverage(mean(games, (g) => g.stats.total_rebounds)),
    assists: formatAverage(mean(games, (g) => g.stats.assists)),
    turnovers: formatAverage(mean(games, (g) => g.stats.turnovers)),
    fg3_pct: pct(sum(games, 'fg3_made'), sum(games, 'fg3_attempted')),
    ft_pct: pct(sum(games, 'ft_made'), sum(games, 'ft_attempted')),
  }
}

/** The season's splits: groups of { label, cells } rows; empty rows are left out. */
export function splits(games) {
  const group = (title, parts) => ({
    title, rows: parts.filter(([, list]) => list.length).map(([label, list]) => ({ label, cells: splitCells(list) })),
  })
  const close = (g) => Math.abs(g.team_score - g.opponent_score) <= 5
  const months = new Map()
  for (const g of games) months.set(g.start_time.slice(0, 7), [...(months.get(g.start_time.slice(0, 7)) ?? []), g])
  const phases = Object.keys(PHASE_NAMES).map((p) => [PHASE_NAMES[p], games.filter((g) => g.phase === p)])
  const groups = [
    group('Overall', [['All games', games]]),
    group('Location', [['Home', games.filter((g) => g.venue === 'home')], ['Away', games.filter((g) => g.venue === 'away')],
      ['Neutral', games.filter((g) => g.venue === 'neutral')]]),
    group('Result', [['Wins', games.filter((g) => g.team_score > g.opponent_score)],
      ['Losses', games.filter((g) => g.team_score < g.opponent_score)]]),
    group('Margin', [['Within 5 points', games.filter(close)], ['By 6 or more', games.filter((g) => !close(g))]]),
  ]
  if (phases.filter(([, list]) => list.length).length > 1) groups.push(group('Phase', phases))
  groups.push(group('Month', [...months.entries()].sort((a, b) => b[0].localeCompare(a[0]))
    .map(([month, list]) => [MONTH.format(new Date(`${month}-01T00:00:00Z`)), list])))
  return groups.filter((g) => g.rows.length)
}

/** Columns of the roster. */
export const ROSTER_COLUMNS = [
  { key: 'games', label: 'GP', title: 'Games played for this team' },
  { key: 'minutes', label: 'MIN', title: 'Minutes per game' },
  { key: 'points', label: 'PTS', title: 'Points per game', strong: true },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds per game' },
  { key: 'assists', label: 'AST', title: 'Assists per game' },
  { key: 'steals', label: 'STL', title: 'Steals per game', wide: true },
  { key: 'fg_pct', label: 'FG%', title: 'Field goal percentage', wide: true },
  { key: 'fg3_pct', label: '3P%', title: 'Three-point percentage', wide: true },
  { key: 'pir', label: 'PIR', title: 'Performance index rating per game' },
]

const shot = (s) => (s?.pct == null ? '–' : formatAverage(s.pct))

/** The roster's rows, in the API's order (most points per game first). */
export function rosterRows(players) {
  return players.map((p) => {
    const a = p.averages
    const per = a.per_game ?? {}
    return {
      player: p.player,
      jersey: p.bio.jersey ? `#${p.bio.jersey}` : '',
      position: p.bio.position ?? '',
      height: p.bio.height_cm ? `${p.bio.height_cm} cm` : '',
      age: p.bio.age ?? '',
      country: p.bio.country ?? '',
      cells: {
        games: String(a.games),
        minutes: formatAverage(per.minutes),
        points: formatAverage(per.points),
        total_rebounds: formatAverage(per.total_rebounds),
        assists: formatAverage(per.assists),
        steals: formatAverage(per.steals),
        fg_pct: shot(a.shooting?.fg_pct),
        fg3_pct: shot(a.shooting?.fg3_pct),
        pir: formatAverage(per.pir),
        efficiency: formatAverage(per.efficiency),
      },
    }
  })
}

/** The history tab's rows, newest first. The NBA's record is the regular season's, with play-in and playoffs apart. */
export function historyRows(history, competition) {
  const rows = historyLines(history)
  if (competition !== 'nba') return rows
  return rows.map((row, i) => {
    const h = history[i]
    const after = [h.wins - h.regular_wins, h.losses - h.regular_losses]
    return {
      ...row, record: row.regular, regular: after[0] + after[1] ? after.join('-') : '–',
      place: h.rank ? `${ordinal(h.rank)} in the ${h.group}` : '–',
      furthest: h.champion ? 'Champion' : h.playoff_rounds ? NBA_ROUNDS[h.playoff_rounds] : row.furthest,
      finalFour: h.champion || h.playoff_rounds === 4,
    }
  })
}

function historyLines(history) {
  return history.map((h) => ({
    season: h.season,
    record: `${h.wins}-${h.losses}`,
    regular: `${h.regular_wins}-${h.regular_losses}`,
    place: h.rank ? `${ordinal(h.rank)}${h.teams_in_table ? ` of ${h.teams_in_table}` : ''}${h.group ? ` (group ${h.group})` : ''}` : '–',
    furthest: PHASE_NAMES[h.furthest] ?? h.furthest,
    finalFour: h.furthest === 'final_four',
    points: formatAverage(h.points_per_game),
    allowed: formatAverage(h.allowed_per_game),
    margin: signed(h.margin_per_game),
  }))
}

/** The league switch: the leagues it played in, in the API's order. */
export const leagueTabs = (page) => page.leagues.map((l) => ({
  id: l.competition, short: leagueShort(l.competition), name: leagueName(l.competition), games: l.games,
}))
