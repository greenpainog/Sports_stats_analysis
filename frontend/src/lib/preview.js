// The game preview: turning a GET /previews/{league}/{id} answer into what the page shows.
// Plain functions (no Vue), so they are easy to test. The page shows the home team first, as
// on the game cards (European style, lib/matchup.js); the functions here key by 'home'/'away'.
import { NEUTRAL_STATS, ordinal, rankTone, rosterRows, roundText, statValue } from './team.js'
import { formatDate } from './results.js'
import { scoreText, venueWord } from './matchup.js'
import { leagueShort } from './player.js'
import { firstSeason, formatAverage, leagueName } from './stats.js'

const WHEN = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })
const DAY = new Intl.DateTimeFormat('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })

/** The header's half for one team: record, last 10 and streak. */
export function headerSide(team) {
  return {
    team: team.team,
    record: `${team.record.wins}-${team.record.losses}`,
    lastTen: `${team.last_10_wins}-${team.last_10_losses} in last ${team.last_10_wins + team.last_10_losses}`,
    streak: team.streak,
  }
}

/** The game info card: when, where, which league and round, and its state. */
export function gameInfo(preview) {
  const start = new Date(preview.start_time)
  const rows = [
    { label: 'Tip-off', value: preview.time_confirmed ? WHEN.format(start) : `${DAY.format(start)}, time to be confirmed` },
    { label: 'League', value: `${leagueName(preview.competition)} ${preview.season}` },
  ]
  const round = roundText(preview.phase, preview.round_number)
  if (round) rows.push({ label: 'Round', value: round.startsWith('R') ? `Round ${preview.round_number}` : round })
  if (preview.arena) rows.push({ label: 'Arena', value: titleCase(preview.arena) })
  if (preview.status === 'final') rows.push({ label: 'Final', value: scoreText(preview.competition, preview.home.team.name, preview.home_score, preview.away.team.name, preview.away_score) })
  return rows
}

/** 'TELEKOM CENTER ATHENS' -> 'Telekom Center Athens' (arenas come in capitals); mixed case stays. */
export function titleCase(text) {
  if (text !== text.toUpperCase()) return text
  return text.toLowerCase().replace(/(^|[\s\-/(])(\p{L})/gu, (_, before, letter) => before + letter.toUpperCase())
}

/** Which side's number is better, from the league ranks (1 = best); null for a tie or a neutral stat. */
export function better(stat, awayRank, homeRank) {
  if (NEUTRAL_STATS.has(stat) || awayRank == null || homeRank == null || awayRank === homeRank) return null
  return awayRank < homeRank ? 'away' : 'home'
}

const LEADERS = [
  { stat: 'points', label: 'PPG' }, { stat: 'total_rebounds', label: 'RPG' },
  { stat: 'assists', label: 'APG' }, { stat: 'pir', label: 'PIR' }, { stat: 'efficiency', label: 'EFF' },
]

/** The season leaders card: per stat, each team's leader. A side without one is null. */
export function leaderRows(preview) {
  return LEADERS.map(({ stat, label }) => {
    const pick = (side) => {
      const l = preview[side].leaders.find((x) => x.stat === stat)
      return l ? { player: l.player, value: formatAverage(l.value), raw: l.value, games: l.games } : null
    }
    const away = pick('away')
    const home = pick('home')
    let best = null
    if (away && home && away.raw !== home.raw) best = away.raw > home.raw ? 'away' : 'home'
    return { stat, label, away, home, better: best }
  }).filter((r) => r.away || r.home)
}

/** The team stats card, in this order; points allowed is the opponents' points. */
export const TEAM_STATS = [
  ['points', 'Points'], ['points_allowed', 'Points allowed'], ['off_rating', 'Offensive rating'],
  ['def_rating', 'Defensive rating'], ['net_rating', 'Net rating'], ['pace', 'Pace'],
  ['total_rebounds', 'Rebounds'], ['offensive_rebounds', 'Offensive rebounds'], ['assists', 'Assists'],
  ['turnovers', 'Turnovers'], ['steals', 'Steals'], ['blocks', 'Blocks'], ['fg2_pct', '2P%'], ['fg3_pct', '3P%'],
  ['fg3_attempted', '3P attempts'], ['ft_pct', 'FT%'], ['ft_attempted', 'Free throw attempts'],
  ['fouls_committed', 'Fouls'], ['pir', 'PIR'], ['efficiency', 'Efficiency'],
]

function statOf(team, stat) {
  if (stat === 'points_allowed') {
    const s = team.stats.find((x) => x.stat === 'points')
    return s && s.opponent != null ? { value: s.opponent, rank: s.opponent_rank, as: 'points' } : null
  }
  const s = team.stats.find((x) => x.stat === stat)
  return s ? { value: s.value, rank: s.rank, as: stat } : null
}

/** Rows of { stat, label, away: { value, rank, tone }, home: {...}, better }; a stat neither team has is left out. */
export function teamStatRows(preview) {
  const rows = []
  for (const [stat, label] of TEAM_STATS) {
    const away = statOf(preview.away, stat)
    const home = statOf(preview.home, stat)
    if (!away && !home) continue
    const cell = (s) => (s ? { value: statValue(s.as, s.value), rank: ordinal(s.rank), tone: rankTone(s.rank, preview.team_count, stat) } : { value: '–', rank: '', tone: '' })
    rows.push({ stat, label, away: cell(away), home: cell(home), better: better(stat, away?.rank, home?.rank) })
  }
  return rows
}

/** One played game of a team's season (any league) as a small row. */
function seasonGameRow(g) {
  const won = g.team_score > g.opponent_score
  return {
    id: g.game_id, date: formatDate(g.start_time), won, at: venueWord(g.venue, g.competition), opponent: g.opponent,
    result: `${won ? 'W' : 'L'} ${g.team_score}-${g.opponent_score}`,
    competition: g.competition, league: leagueShort(g.competition), venue: g.venue,
    round: roundText(g.phase, g.round_number),
  }
}

/** One team's last games this season, in every league it plays in, newest first. */
export function lastGameRows(team, count = 5) {
  return (team.season_games ?? []).slice(0, count).map(seasonGameRow)
}

/**
 * The History tab for one team: every game it played this season in any league, newest first,
 * and its record per league ({ competition, label, wins, losses, games }, most games first).
 * league: a competition id to keep only its games, or 'all'.
 */
export function seasonHistory(team, league = 'all') {
  const games = team.season_games ?? []
  const byLeague = new Map()
  for (const g of games) {
    const r = byLeague.get(g.competition) ?? { competition: g.competition, label: leagueName(g.competition), wins: 0, losses: 0 }
    if (g.team_score > g.opponent_score) r.wins += 1
    else r.losses += 1
    byLeague.set(g.competition, r)
  }
  const records = [...byLeague.values()].map((r) => ({ ...r, games: r.wins + r.losses }))
    .sort((a, b) => b.games - a.games)
  const shown = league === 'all' ? games : games.filter((g) => g.competition === league)
  return { records, rows: shown.map(seasonGameRow) }
}

/** Every loaded meeting, newest first, and who leads the series. */
export function headToHead(preview) {
  const rows = preview.head_to_head.map((m) => {
    const winner = m.home_score > m.away_score ? m.home : m.away
    return {
      id: m.game_id, date: formatDate(m.start_time), league: leagueShort(m.competition), season: m.season,
      text: scoreText(m.competition, m.home.name, m.home_score, m.away.name, m.away_score), winner: winner.id,
    }
  })
  const wins = (side) => rows.filter((r) => r.winner === preview[side].team.id).length
  const away = wins('away')
  const home = wins('home')
  let summary = `No meetings in the loaded seasons (${firstSeason(preview.competition)} on).`
  if (rows.length) {
    const count = `${rows.length} meeting${rows.length === 1 ? '' : 's'}`
    if (away === home) summary = `${count}, ${away}-${home}.`
    else {
      const [leader, lead, trail] = away > home ? ['away', away, home] : ['home', home, away]
      summary = `${preview[leader].team.name} lead ${lead}-${trail} in ${count}.`
    }
  }
  return { rows, summary }
}

/**
 * One team's roster for the team tab. mode 'season': averages for this team this season;
 * 'versus': his loaded games against the opponent (any club, every league); a player who
 * never played them gets an empty row and goes to the bottom.
 */
export function previewRoster(team, mode) {
  if (mode !== 'versus') return rosterRows(team.players)
  const played = team.players.filter((p) => p.versus)
  const never = team.players.filter((p) => !p.versus)
  const rows = rosterRows(played.map((p) => ({ ...p, averages: p.versus })))
  for (const row of rosterRows(never.map((p) => ({ ...p, averages: { games: 0, per_game: {}, shooting: {} } })))) {
    rows.push({ ...row, never: true })
  }
  return rows
}

/** Injury statuses (the API's), worst first, as the page names them when the report gives no word of its own. */
export const INJURY_STATUS = {
  out: 'Out', doubtful: 'Doubtful', questionable: 'Questionable', probable: 'Probable', available: 'Available',
  listed: 'On report',
}
const SENT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

/** What the report says about one line: its status word, position, round, comment and whether it's new. */
function reportDetails(i) {
  return {
    status: i.status, label: i.status_text || INJURY_STATUS[i.status] || i.status,
    position: i.position ?? null, round: i.round ?? null, note: i.comment || i.note || '', isNew: Boolean(i.new),
  }
}

/**
 * One team's injuries from the Basketnews report: the status (the report's own word), how much the
 * team leans on him (his minutes and points this season), the position, round and the report's comment.
 */
export function injuryRows(team) {
  const byId = new Map(team.players.map((p) => [p.player.id, p.averages]))
  return (team.injuries ?? []).map((i) => {
    const a = byId.get(i.player.id)
    const usage = a?.games
      ? `${formatAverage(a.per_game.minutes)} min · ${formatAverage(a.per_game.points)} pts · ${a.games} games`
      : 'No games for them this season'
    return { player: i.player, ...reportDetails(i), usage, ...(i.mine ? { mine: true } : {}) }
  })
}

/** The report's players with no game here yet: their name only (no player page), and the same details. */
export function reportOnlyRows(team) {
  return (team.report_only ?? []).map((i) => ({ name: i.name, ...reportDetails(i) }))
}

/**
 * Where a team's list comes from and when: { text: 'per Basketnews · 12 Dec, 10:00', url } from its
 * newest line (local time); null with no injuries.
 */
export function reportSource(team) {
  const newest = [...(team.injuries ?? [])].sort((a, b) => a.reported_at.localeCompare(b.reported_at)).at(-1)
  if (!newest) return null
  return { text: `per ${newest.source} · ${SENT.format(new Date(newest.reported_at))}`, url: newest.source_url }
}

/** A player's injury status on a team, by player id (for the roster's marks). */
export function injuryByPlayer(team) {
  return new Map((team.injuries ?? []).map((i) => [i.player.id, { status: i.status, label: INJURY_STATUS[i.status] }]))
}

