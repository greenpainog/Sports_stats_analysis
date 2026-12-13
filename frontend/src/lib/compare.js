// The preview's Compare tab: every team stat for both teams side by side, in groups.
// Plain functions (no Vue), so they are easy to test. Like the rest of lib/preview.js, rows are
// keyed by 'home'/'away'; the page puts the home team first.
import { better } from './preview.js'
import { ordinal, rankTone, statValue } from './team.js'

/** The groups and their rows, in this order: [stat, label]. */
export const COMPARE_GROUPS = [
  { title: 'Scoring', rows: [
    ['points', 'Points'], ['fastbreak_points', 'Fast-break points'], ['paint_points', 'Points in the paint'],
    ['second_chance_points', 'Second-chance points'], ['points_off_turnovers', 'Points off turnovers'],
  ] },
  { title: 'Shooting', rows: [
    ['fg2_made', '2P made'], ['fg2_attempted', '2P attempts'], ['fg2_pct', '2P%'],
    ['fg3_made', '3P made'], ['fg3_attempted', '3P attempts'], ['fg3_pct', '3P%'],
    ['ft_made', 'FT made'], ['ft_attempted', 'FT attempts'], ['ft_pct', 'FT%'],
    ['fg_pct', 'FG%'], ['efg_pct', 'eFG%'], ['ts_pct', 'TS%'], ['ft_rate', 'FT rate'],
  ] },
  { title: 'Rebounding', rows: [
    ['total_rebounds', 'Rebounds'], ['offensive_rebounds', 'Offensive rebounds'],
    ['defensive_rebounds', 'Defensive rebounds'], ['oreb_pct', 'Offensive rebound %'], ['dreb_pct', 'Defensive rebound %'],
  ] },
  { title: 'Ball control', rows: [
    ['assists', 'Assists'], ['turnovers', 'Turnovers'], ['ast_to', 'Assists per turnover'], ['tov_pct', 'Turnover %'],
  ] },
  { title: 'Defense', rows: [
    ['steals', 'Steals'], ['blocks', 'Blocks'], ['blocks_against', 'Shots blocked'],
  ] },
  { title: 'Fouls', rows: [
    ['fouls_committed', 'Fouls'], ['fouls_received', 'Fouls drawn'],
  ] },
  { title: 'Overall', rows: [
    ['pace', 'Pace'], ['off_rating', 'Offensive rating'], ['def_rating', 'Defensive rating'],
    ['net_rating', 'Net rating'], ['pir', 'PIR'],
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

/**
 * The groups with their rows for one view: 'own' (what each team does) or 'allowed' (what its
 * opponents do against it; box-score stats only). Each row is { stat, label, home, away, better },
 * home/away = { value, rank, tone }. A stat neither team has is left out, and so is an empty group.
 * venues: { home, away }, which of each team's games count ('all', 'home' or 'away'); a home or
 * away number is ranked among every team's games at that venue.
 */
export function compareGroups(preview, view = 'own', venues = {}) {
  const allowed = view === 'allowed'
  const pick = (side, stat) => {
    const s = venueStats(preview[side], venues[side]).find((x) => x.stat === stat)
    if (!s) return null
    const value = allowed ? s.opponent : s.value
    if (value === null || value === undefined) return null
    return { value, rank: allowed ? s.opponent_rank : s.rank }
  }
  const cell = (s, stat) => (s
    ? { value: statValue(stat, s.value), rank: ordinal(s.rank),
        tone: allowed ? rankTone(s.rank, preview.team_count) : rankTone(s.rank, preview.team_count, stat) }
    : { value: '–', rank: '', tone: '' })
  return COMPARE_GROUPS.map((g) => ({
    title: g.title,
    rows: g.rows.flatMap(([stat, label]) => {
      const home = pick('home', stat)
      const away = pick('away', stat)
      if (!home && !away) return []
      return [{
        stat, label: (allowed && ALLOWED_LABELS[stat]) || label,
        home: cell(home, stat), away: cell(away, stat),
        better: allowed && stat === 'pace' ? null : better(stat, away?.rank, home?.rank),
      }]
    }),
  })).filter((g) => g.rows.length)
}
