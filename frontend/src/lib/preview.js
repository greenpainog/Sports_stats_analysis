// The game preview: turning a GET /previews/{league}/{id} answer into what the page shows.
// Plain functions (no Vue), so they are easy to test. The page shows the home team first, as
// on the game cards (European style, lib/matchup.js); the functions here key by 'home'/'away'.
import { NEUTRAL_STATS, ordinal, rankTone, rosterRows, roundText, statValue } from './team.js'
import { formatDate } from './results.js'
import { scoreText, venueWord } from './matchup.js'
import { leagueShort } from './player.js'
import { formatAverage, leagueName } from './stats.js'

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
  { stat: 'assists', label: 'APG' }, { stat: 'pir', label: 'PIR' },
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
  ['fouls_committed', 'Fouls'], ['pir', 'PIR'],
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

/** One team's last games (newest first) as small rows. */
export function lastGameRows(team) {
  return team.last_games.map((g) => {
    const won = g.team_score > g.opponent_score
    return {
      id: g.game_id, date: formatDate(g.start_time), won, at: venueWord(g.venue, g.competition), opponent: g.opponent,
      result: `${won ? 'W' : 'L'} ${g.team_score}-${g.opponent_score}`,
    }
  })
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
  let summary = 'No meetings in the loaded seasons (2024-25 on).'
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
