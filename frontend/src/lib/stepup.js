// "Who steps up" without a player (GET /teams/{id}/without/{player_id}): the tables' rows and the
// sentences around them. Two views: the games he missed (per game, box scores, every league) and the
// minutes he sat in the games he played (per 40 minutes on the floor, play-by-play: Euroleague and
// EuroCup, and the NBA). Each cell is the teammate's number without him, with the change from his number
// with him. A missed game says nothing about why he missed it.
import { LEAGUES, formatAverage } from './stats.js'

export const STEP_UP_COLUMNS = [
  { key: 'minutes', label: 'MIN', title: 'Minutes' },
  { key: 'points', label: 'PTS', title: 'Points' },
  { key: 'fg_attempted', label: 'FGA', title: 'Field-goal attempts (2PA + 3PA)', strong: true },
  { key: 'shot_share', label: 'SHOT %', title: "His share of the team's field-goal attempts in that time", strong: true },
  { key: 'fg2_made', label: '2PM', title: '2-pointers made' },
  { key: 'fg2_attempted', label: '2PA', title: '2-point attempts' },
  { key: 'fg3_made', label: '3PM', title: '3-pointers made' },
  { key: 'fg3_attempted', label: '3PA', title: '3-point attempts' },
  { key: 'ft_made', label: 'FTM', title: 'Free throws made' },
  { key: 'ft_attempted', label: 'FTA', title: 'Free-throw attempts' },
  { key: 'total_rebounds', label: 'REB', title: 'Rebounds' },
  { key: 'assists', label: 'AST', title: 'Assists' },
  { key: 'steals', label: 'STL', title: 'Steals' },
  { key: 'blocks', label: 'BLK', title: 'Blocks' },
  { key: 'turnovers', label: 'TOV', title: 'Turnovers' },
]

// Statuses that make a player the card's first choice (worst first, as the report lists them).
const MISSING = ['out', 'doubtful', 'questionable', 'listed']

const sign = (n) => (n > 0 ? `+${formatAverage(n)}` : n < 0 ? `−${formatAverage(-n)}` : '0.0')

function pick(line, key) {
  if (!line) return null
  if (key === 'minutes') return line.minutes
  if (key === 'shot_share') return line.shot_share
  return line.values[key] ?? null
}

function show(key, value) {
  if (value === null || value === undefined) return '–'
  return key === 'shot_share' ? `${formatAverage(value)}%` : formatAverage(value)
}

/**
 * One table's rows: { player, position, games, small, cells: { key: { text, change, up, title } } }.
 * kind 'missed': per game, games = games without him (with him in the title).
 * kind 'on_floor': per 40 minutes; MIN is his total minutes on the floor with the player on the bench,
 * which has no change (the two times differ in length).
 */
export function stepUpRows(view, kind) {
  const unit = kind === 'missed' ? 'per game' : 'per 40 minutes'
  return (view?.teammates ?? []).map((t) => {
    const cells = {}
    for (const { key, title } of STEP_UP_COLUMNS) {
      const without = pick(t.without_him, key)
      const before = pick(t.with_him, key)
      const totalMinutes = kind === 'on_floor' && key === 'minutes'
      const change = totalMinutes || before === null || without === null ? null : Math.round((without - before) * 10) / 10
      const withText = t.with_him ? show(key, before) : 'never with him'
      cells[key] = {
        text: show(key, without),
        change: change === null ? null : `${sign(change)}${key === 'shot_share' ? '%' : ''}`,
        up: change > 0,
        down: change < 0,
        title: totalMinutes
          ? `${show(key, without)} minutes on the floor with him on the bench, ${show(key, before)} with him on the floor`
          : `${title} ${unit}: ${show(key, without)} without him, ${withText} with him`,
      }
    }
    return { player: t.player, position: t.position, games: t.without_him.games, small: t.small_sample, cells,
      gamesTitle: kind === 'missed'
        ? `${t.without_him.games} game(s) without him, ${t.with_him?.games ?? 0} with him`
        : `${t.without_him.games} game(s) with time on the floor while he sat` }
  })
}

/** "Sasha Vezenkov, 2026-27: 24 games, 27.4 min, 18.9 pts, 12.0 FGA (18.7% of the team's shots), 4.0 FTA per game." */
export function absentSummary(data) {
  const a = data.absent
  if (!a) return `${data.player.name} played no ${data.season} games for them in these leagues.`
  const share = a.shot_share === null ? '' : ` (${formatAverage(a.shot_share)}% of the team's shots)`
  return `${data.player.name}, ${data.season}: ${a.games} game${a.games === 1 ? '' : 's'}, ${formatAverage(a.minutes)} min, `
    + `${formatAverage(a.values.points)} pts, ${formatAverage(a.values.fg_attempted)} FGA${share}, `
    + `${formatAverage(a.values.ft_attempted)} FTA, ${formatAverage(a.values.total_rebounds)} reb, `
    + `${formatAverage(a.values.assists)} ast per game.`
}

const signed = (n) => (n > 0 ? `+${formatAverage(n)}` : formatAverage(n))

/** The team with and without him, one sentence per view (null when there is nothing to say). */
export function teamSummary(view, kind, teamName) {
  const without = view?.team_without
  const withHim = view?.team_with
  if (!without) return null
  if (kind === 'missed') {
    const per = (t) => `${t.wins}-${t.losses}, ${formatAverage(t.points_for)} scored and ${formatAverage(t.points_against)} allowed per game`
    return `${teamName} in the games he missed: ${per(without)}.` + (withHim ? ` With him: ${per(withHim)}.` : '')
  }
  if (without.net_rating === null) return null
  const rated = (t) => `net ${signed(t.net_rating)} (${formatAverage(t.off_rating)} scored, ${formatAverage(t.def_rating)} allowed per 100 possessions)`
  return `${teamName} with him on the bench: ${formatAverage(without.minutes)} minutes, ${rated(without)}.`
    + (withHim && withHim.net_rating !== null ? ` With him on the floor: ${formatAverage(withHim.minutes)} minutes, ${rated(withHim)}.` : '')
}

/**
 * The players the card offers, as { id, name, status, label }: the injury report's players first (worst
 * first), then the roster by minutes per game. statusLabels: the page's names of the statuses.
 */
export function absentChoices(team, statusLabels = {}) {
  const choices = []
  const seen = new Set()
  for (const i of team.injuries ?? []) {
    if (seen.has(i.player.id)) continue
    seen.add(i.player.id)
    choices.push({ id: i.player.id, name: i.player.name, status: i.status, label: statusLabels[i.status] ?? i.status })
  }
  const roster = [...(team.players ?? [])].sort((a, b) => (b.averages?.per_game?.minutes ?? 0) - (a.averages?.per_game?.minutes ?? 0))
  for (const p of roster) {
    if (seen.has(p.player.id)) continue
    seen.add(p.player.id)
    choices.push({ id: p.player.id, name: p.player.name, status: null, label: null })
  }
  return choices
}

/** The card's first choice: the worst-listed player on the injury report who may miss the game, else none. */
export function defaultAbsent(team) {
  return (team.injuries ?? []).find((i) => MISSING.includes(i.status))?.player.id ?? null
}

/** The league filter's choices: All, then each league he played in for them this season. */
export function leagueChoices(data) {
  return [{ id: 'all', label: 'All leagues' },
    ...(data?.leagues ?? []).map((id) => ({ id, label: LEAGUES.find((l) => l.id === id)?.short ?? id }))]
}
