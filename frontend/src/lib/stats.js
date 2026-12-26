// Stat names from the API -> a short column label and a longer phrase for sentences.
// A stat missing here still shows: its name with underscores turned into spaces.

const LABELS = {
  points: ['PTS', 'points'],
  minutes: ['MIN', 'minutes'],
  fg2_made: ['2PM', 'two-pointers made'],
  fg2_attempted: ['2PA', 'two-point attempts'],
  fg3_made: ['3PM', 'three-pointers made'],
  fg3_attempted: ['3PA', 'three-point attempts'],
  ft_made: ['FTM', 'free throws made'],
  ft_attempted: ['FTA', 'free throw attempts'],
  offensive_rebounds: ['OREB', 'offensive rebounds'],
  defensive_rebounds: ['DREB', 'defensive rebounds'],
  total_rebounds: ['REB', 'rebounds'],
  assists: ['AST', 'assists'],
  steals: ['STL', 'steals'],
  turnovers: ['TOV', 'turnovers'],
  blocks: ['BLK', 'blocks'],
  blocks_against: ['BLKA', 'shots blocked'],
  fouls_committed: ['PF', 'fouls'],
  fouls_received: ['FD', 'fouls drawn'],
  pir: ['PIR', 'PIR'],
  efficiency: ['EFF', 'efficiency'],
  plus_minus: ['+/-', 'plus-minus'],
  paint_points: ['PITP', 'points in the paint'],
  paint_fg_made: ['PFGM', 'paint field goals made'],
  paint_fg_attempted: ['PFGA', 'paint field goal attempts'],
  fastbreak_points: ['FBP', 'fast-break points'],
  second_chance_points: ['2CP', 'second-chance points'],
  points_off_turnovers: ['PTO', 'points off turnovers'],
  points_q1: ['Q1', '1st-quarter points'],
  points_q2: ['Q2', '2nd-quarter points'],
  points_q3: ['Q3', '3rd-quarter points'],
  points_q4: ['Q4', '4th-quarter points'],
  points_first_half: ['1H', 'first-half points'],
  points_second_half: ['2H', 'second-half points'],
  fg2_pct: ['2P%', 'two-point percentage'],
  fg3_pct: ['3P%', 'three-point percentage'],
  ft_pct: ['FT%', 'free throw percentage'],
  fg_pct: ['FG%', 'field goal percentage'],
  paint_fg_pct: ['PFG%', 'paint field goal percentage'],
  win_pct: ['W/L', 'record'],
  points_for: ['PF', 'points scored'],
  points_against: ['PA', 'points allowed'],
  possessions: ['POSS', 'possessions'],
  off_rating: ['ORTG', 'offensive rating'],
  def_rating: ['DRTG', 'defensive rating'],
  net_rating: ['NRTG', 'net rating'],
  pace: ['PACE', 'pace'],
  efg_pct: ['eFG%', 'effective field goal percentage'],
  ts_pct: ['TS%', 'true shooting percentage'],
  tov_pct: ['TOV%', 'turnover percentage'],
  oreb_pct: ['OREB%', 'offensive rebound percentage'],
  dreb_pct: ['DREB%', 'defensive rebound percentage'],
  reb_pct: ['REB%', 'rebound percentage'],
  usage_pct: ['USG%', 'usage rate'],
  ft_rate: ['FTr', 'free throw rate'],
  fg3a_rate: ['3PAr', 'three-point attempt rate'],
  ast_pct: ['AST%', 'assist percentage'],
  ast_to: ['AST/TO', 'assist-to-turnover ratio'],
  stl_pct: ['STL%', 'steal percentage'],
  blk_pct: ['BLK%', 'block percentage'],
  forced_turnovers: ['FTOV', 'forced turnovers'],
  forced_tov_pct: ['FTOV%', 'forced turnover percentage'],
  pts_from_paint_pct: ['%PITP', 'share of points in the paint'],
  pts_from_2pt_pct: ['%2PT', 'share of points from twos'],
  pts_from_3pt_pct: ['%3PT', 'share of points from threes'],
  pts_from_ft_pct: ['%FT', 'share of points from free throws'],
  points_per_fga: ['PTS/FGA', 'points per shot'],
  team_pts_share: ['%TM', 'share of team points'],
  double_doubles: ['DD', 'double-doubles'],
  triple_doubles: ['TD', 'triple-doubles'],
  starts: ['GS', 'starts'],
  games_20_points: ['20+', '20-point games'],
}

const plain = (stat) => stat.replace(/_/g, ' ')

// "opp_fg3_made": what a team's opponents did in the same games (the agent's opponent_stats).
const OPPONENT = 'opp_'
export const isOpponentStat = (stat) => stat.startsWith(OPPONENT)
export const ownStat = (stat) => (isOpponentStat(stat) ? stat.slice(OPPONENT.length) : stat)

export const shortLabel = (stat) => (isOpponentStat(stat) ? `OPP ${shortLabel(ownStat(stat))}`
  : LABELS[stat]?.[0] ?? plain(stat).toUpperCase())
export const longLabel = (stat) => (isOpponentStat(stat) ? `opponents' ${longLabel(ownStat(stat))}`
  : LABELS[stat]?.[1] ?? plain(stat))

/**
 * value.toFixed(decimals), except that an exact half rounds to even, as the backend's Python does
 * (80.25 -> "80.2", not "80.3"), so the numbers on the page match the agent's and /ask's text.
 * Only values exactly halfway (in binary) are ties: 1.05 is a hair above, so it stays "1.1".
 */
export function toFixed(value, decimals = 1) {
  const scaled = value * 10 ** decimals
  if (Number.isInteger(value * 2 ** (decimals + 1)) && Math.abs(scaled % 1) === 0.5) {
    const down = Math.floor(scaled)
    return ((down % 2 === 0 ? down : down + 1) / 10 ** decimals).toFixed(decimals)
  }
  return value.toFixed(decimals)
}

/** "21", "1.3", "-4" (whole numbers without a decimal), strings unchanged, null as an en dash. */
export function formatNumber(value, decimals = 1) {
  if (value === null || value === undefined) return '–'
  if (typeof value === 'string') return value
  return Number.isInteger(value) ? String(value) : toFixed(value, decimals)
}

/** Averages always keep one decimal: "14.0", "35.3". */
export function formatAverage(value) {
  if (value === null || value === undefined) return '–'
  return typeof value === 'number' ? toFixed(value, 1) : value
}

/** A stat's average line: per game, a percentage, a record or a rating. */
export function summaryAverage(s) {
  if (!s) return '–'
  if (s.wins !== null && s.wins !== undefined) return `${s.wins}-${s.losses}`
  if (s.pct !== null && s.pct !== undefined) return `${formatAverage(s.pct)}%`
  if (s.per_game !== null && s.per_game !== undefined) return formatAverage(s.per_game)
  if (s.value !== null && s.value !== undefined) return formatAverage(s.value)
  return '–'
}

/** A stat's total line: the sum, makes/attempts, or the record again. */
export function summaryTotal(s) {
  if (!s) return '–'
  if (s.wins !== null && s.wins !== undefined) return `${s.wins}-${s.losses}`
  if (s.made !== null && s.made !== undefined) return `${formatNumber(s.made)}/${formatNumber(s.attempted)}`
  if (s.total !== null && s.total !== undefined) return formatNumber(s.total)
  if (s.value !== null && s.value !== undefined) return formatNumber(s.value)
  return '–'
}

export const LEAGUES = [
  { id: 'euroleague', name: 'Euroleague', short: 'EL' },
  { id: 'eurocup', name: 'EuroCup', short: 'EC' },
  { id: 'greek_league', name: 'Greek League', short: 'GBL' },
  { id: 'nba', name: 'NBA', short: 'NBA' }, // only where it is loaded: use shownLeagues (lib/session.js) for menus
]

/** False while a league's coming games have no preview yet: they are then plain text. */
export const hasPreviews = (competition) => competition !== 'nba'

/** Columns for a league: the NBA has its own efficiency where Europe has PIR. */
export const leagueColumns = (columns, competition) => (competition !== 'nba' ? columns : columns.map((c) => (
  c.key === 'pir' ? { ...c, key: 'efficiency', label: 'EFF', title: c.title.replace('Performance index rating', 'Efficiency') } : c)))

/** The first season loaded for a league's players and teams. */
export const firstSeason = (competition) => (competition === 'nba' ? '2024-25' : '2007-08')

export const leagueName = (id) => LEAGUES.find((l) => l.id === id)?.name ?? id
