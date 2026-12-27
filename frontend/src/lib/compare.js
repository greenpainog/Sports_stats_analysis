// The preview's Compare tab: every team stat for both teams side by side, in groups.
// Plain functions (no Vue), so they are easy to test. Like the rest of lib/preview.js, rows are
// keyed by 'home'/'away'; the page puts the home team first.
import { NEUTRAL_STATS, betterSide, ordinal, rankTone, statValue } from './team.js'

/** The Compare tab's groups (box-score stats) and their rows, in this order: [stat, label]. */
export const COMPARE_GROUPS = [
  { title: 'Scoring and shooting', rows: [
    ['points', 'Points'], ['fastbreak_points', 'Fast-break points'], ['paint_points', 'Points in the paint'],
    ['second_chance_points', 'Second-chance points'], ['points_off_turnovers', 'Points off turnovers'],
    ['fg2_made', '2P made'], ['fg2_attempted', '2P attempts'], ['fg2_pct', '2P%'],
    ['fg3_made', '3P made'], ['fg3_attempted', '3P attempts'], ['fg3_pct', '3P%'],
    ['ft_made', 'FT made'], ['ft_attempted', 'FT attempts'], ['ft_pct', 'FT%'], ['fg_pct', 'FG%'],
  ] },
  { title: 'Rebounding', rows: [
    ['total_rebounds', 'Rebounds'], ['offensive_rebounds', 'Offensive rebounds'], ['defensive_rebounds', 'Defensive rebounds'],
  ] },
  { title: 'Ball control', rows: [['assists', 'Assists'], ['turnovers', 'Turnovers']] },
  { title: 'Defense and fouls', rows: [
    ['steals', 'Steals'], ['blocks', 'Blocks'], ['blocks_against', 'Shots blocked'],
    ['fouls_committed', 'Fouls'], ['fouls_received', 'Fouls drawn'],
  ] },
  { title: 'Overall', rows: [['pir', 'PIR'], ['efficiency', 'Efficiency']] },
]

/**
 * The Advanced tab's groups: every advanced stat (analysis/advanced.py). A third item
 * 'opponent' takes what the team's opponents did (its defence's number).
 */
export const ADVANCED_GROUPS = [
  { title: 'Ratings and pace', rows: [
    ['off_rating', 'Offensive rating'], ['def_rating', 'Defensive rating'], ['net_rating', 'Net rating'],
    ['pace', 'Pace (per 40 min)'], ['possessions', 'Possessions per game'],
  ] },
  { title: 'Four factors: offense', rows: [
    ['efg_pct', 'eFG%'], ['tov_pct', 'Turnover %'], ['oreb_pct', 'Offensive rebound %'], ['ft_rate', 'FT rate'],
  ] },
  { title: 'Four factors: defense', rows: [
    ['efg_pct', 'Opponents\' eFG%', 'opponent'], ['forced_tov_pct', 'Forced turnover %'],
    ['dreb_pct', 'Defensive rebound %'], ['ft_rate', 'Opponents\' FT rate', 'opponent'],
  ] },
  { title: 'Shooting and style', rows: [
    ['ts_pct', 'True shooting %'], ['fg3a_rate', '3-point attempt rate'], ['pts_from_paint_pct', 'Share of points in the paint'],
    ['ast_pct', 'Assisted field goals %'], ['ast_to', 'Assists per turnover'],
  ] },
  { title: 'Defense', rows: [
    ['ts_pct', 'Opponents\' true shooting %', 'opponent'], ['fg3a_rate', 'Opponents\' 3-point attempt rate', 'opponent'],
    ['ast_pct', 'Opponents\' assisted %', 'opponent'], ['stl_pct', 'Steal %'], ['blk_pct', 'Block %'],
    ['forced_turnovers', 'Turnovers forced per game'],
  ] },
]

// In the Allowed view the row is the opponents' number, so say whose it is where it could confuse.
const ALLOWED_LABELS = {
  turnovers: 'Turnovers forced', steals: 'Steals by opponents', blocks: 'Blocks by opponents',
  blocks_against: 'Opponent shots blocked', fouls_committed: 'Fouls by opponents',
  fouls_received: 'Fouls drawn by opponents',
}

/** The venue switch's choices for each team: its games everywhere, at home only, away only. */
export const VENUES = [['all', 'All'], ['home', 'Home'], ['away', 'Away']]

/** A team's stat lines over its games at `venue` ('all', 'home' or 'away'). */
export function venueStats(team, venue = 'all') {
  if (venue === 'all') return team.stats
  return team.venue_stats?.[venue]?.stats ?? []
}

/** The switch's caption for a team: 'All 9 games', 'Home · 2 games', 'Away · 7 games'. */
export function venueCaption(team, venue = 'all') {
  const count = venue === 'all'
    ? (team.record ? team.record.wins + team.record.losses : null)
    : team.venue_stats?.[venue]?.games ?? 0
  const games = count == null ? '' : `${count} game${count === 1 ? '' : 's'}`
  if (venue === 'all') return games ? `All ${games}` : 'All games'
  return `${venue === 'home' ? 'Home' : 'Away'} · ${games}`
}

const RANKED = { all: 'overall', home: 'at home', away: 'away' }

/** Whether the two teams' ranks come from different lists (one's home games, the other's away games). */
export const ranksApart = (venues = {}) => (venues.home ?? 'all') !== (venues.away ?? 'all')

function betterOf(stat, home, away, opponent) {
  if (!home || !away || statValue(stat, home.value) === statValue(stat, away.value)) return null
  return { a: 'home', b: 'away' }[betterSide(stat, home.value, away.value, opponent)] ?? null
}

/**
 * The groups with their rows for one view: 'own' (what each team does) or 'allowed' (what its
 * opponents do against it; box-score stats only). Each row is { stat, label, home, away, better },
 * home/away = { value, rank, tone }. A stat neither team has is left out, and so is an empty group.
 * venues: { home, away }, which of each team's games count ('all', 'home' or 'away'); a home or
 * away number is ranked among every team's games at that venue. When the two sides' ranks come from
 * different lists, each cell says which (`where`): 86.8 can be 2nd away while 88.8 is 3rd at home.
 * better: the side with the better number as shown, whatever the ranks.
 */
export function compareGroups(preview, view = 'own', venues = {}, groups = COMPARE_GROUPS) {
  const allowed = view === 'allowed'
  const apart = ranksApart(venues)
  const pick = (side, stat, opponent) => {
    const s = venueStats(preview[side], venues[side]).find((x) => x.stat === stat)
    if (!s) return null
    const value = opponent ? s.opponent : s.value
    if (value === null || value === undefined) return null
    return { value, rank: opponent ? s.opponent_rank : s.rank }
  }
  const cell = (s, stat, opponent, side) => (s
    ? { value: statValue(stat, s.value), rank: ordinal(s.rank), ...(apart && { where: RANKED[venues[side] ?? 'all'] }),
        tone: opponent ? rankTone(s.rank, preview.team_count, NEUTRAL_STATS.has(stat) ? stat : null)
          : rankTone(s.rank, preview.team_count, stat) }
    : { value: '–', rank: '', tone: '' })
  return groups.map((g) => ({
    title: g.title,
    rows: g.rows.flatMap(([stat, label, side]) => {
      const opponent = allowed || side === 'opponent'
      const home = pick('home', stat, opponent)
      const away = pick('away', stat, opponent)
      if (!home && !away) return []
      return [{
        stat: side === 'opponent' ? `${stat}:opponent` : stat, label: (allowed && ALLOWED_LABELS[stat]) || label,
        home: cell(home, stat, opponent, 'home'), away: cell(away, stat, opponent, 'away'),
        better: betterOf(stat, home, away, opponent),
      }]
    }),
  })).filter((g) => g.rows.length)
}

/** The Advanced tab's groups and rows, as compareGroups gives them. */
export const advancedGroups = (preview, venues = {}) => compareGroups(preview, 'own', venues, ADVANCED_GROUPS)
