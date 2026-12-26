// The playoff bracket of a finished season, worked out from its games (GET /games?season=): which
// teams met in each series, who won it, and which series fed the next one. Formats change between
// seasons and leagues, so nothing here assumes one: the bracket is built backwards from the final.

const KNOCKOUT = ['play_in', 'playoffs', 'final_four']
const WAIT_DAYS = 7 // the newest season's bracket waits this long after its last game (more may follow)

const NAMES = ['Final', 'Semifinals', 'Quarterfinals']
const NBA_NAMES = ['NBA Finals', 'Conference finals', 'Conference semifinals', 'First round']

/** The knockout games as series between two teams, in the order they started. */
function seriesOf(games) {
  const found = new Map()
  for (const g of games) {
    const key = `${g.phase === 'play_in' ? 'play-in' : 'series'}-${[g.home.id, g.away.id].sort((a, b) => a - b).join('-')}`
    if (!found.has(key)) {
      found.set(key, { key, playIn: g.phase === 'play_in', start: g.start_time, competition: g.competition, teams: [g.home, g.away], games: [] })
    }
    found.get(key).games.push(g)
  }
  return [...found.values()]
}

/** Adds each side's wins and points, and the winner's side (0 or 1; null when it can't be told). */
function settle(series) {
  const wins = [0, 0]
  const points = [0, 0]
  const scores = series.games.map((g) => {
    const flipped = g.home.id !== series.teams[0].id
    const score = flipped ? [g.away_score, g.home_score] : [g.home_score, g.away_score]
    score.forEach((p, side) => { points[side] += p })
    if (score[0] !== score[1]) wins[score[0] > score[1] ? 0 : 1] += 1 // a home-and-away game may end level
    return { id: g.game_id, start_time: g.start_time, score }
  })
  // A gap in the round numbers (3, 5, 6): a game the league's site has no result for.
  const rounds = series.games.map((g) => g.round_number).filter((r) => r != null)
  const missing = rounds.length ? Math.max(...rounds) - Math.min(...rounds) + 1 - new Set(rounds).size : 0
  const lead = wins[0] - wins[1] || points[0] - points[1]
  return { ...series, games: scores, missing, wins, points, winner: lead === 0 ? null : lead > 0 ? 0 : 1 }
}

/**
 * The bracket: { champion, rounds: ['Quarterfinals', 'Semifinals', 'Final'], final, thirdPlace, playIn }.
 * Every series is { key, teams, games: [{ id, start_time, score }], missing, wins, points, winner, aggregate, from }.
 * `from` has one entry per team: the series that team came from, or null when it came straight into
 * this round (null for both in the first round). `aggregate`: two games decided on total points.
 * `missing`: games of the series the league's site has no result for.
 * Returns null when there are no playoffs, they aren't over, or the games don't add up to one bracket.
 */
export function bracket(games, now = new Date()) {
  const knockout = games.filter((g) => KNOCKOUT.includes(g.phase))
    .sort((a, b) => a.start_time.localeCompare(b.start_time))
  if (!knockout.length || knockout.some((g) => g.status !== 'final')) return null
  if (now - new Date(knockout[knockout.length - 1].start_time) < WAIT_DAYS * 864e5) return null

  const all = seriesOf(knockout).map(settle)
  const twoLegs = all.some((s) => s.games.length === 2 && Math.max(...s.wins) < 2)
  const last = new Map() // team id -> its latest series so far
  let thirdPlace = null
  let final = null
  for (const s of all) {
    if (s.winner === null) return null
    s.aggregate = twoLegs && s.games.length === 2
    if (s.playIn) continue
    s.from = s.teams.map((t) => last.get(t.id) ?? null)
    const won = s.from.map((f, side) => !f || f.teams[f.winner].id === s.teams[side].id)
    if (s.from.every(Boolean) && !won[0] && !won[1]) {
      thirdPlace = s
      continue
    }
    if (!won[0] || !won[1]) return null // a team that was out plays on: some games are missing
    s.teams.forEach((t) => last.set(t.id, s))
    final = s
  }
  if (!final) return null

  // Every series but the one for third place must lead to the final.
  const depth = (s) => (s ? 1 + Math.max(...s.from.map(depth)) : 0)
  const count = (s, at) => (!s ? 0 : at === 0 ? 1 : count(s.from[0], at - 1) + count(s.from[1], at - 1))
  const size = (s) => (s ? 1 + size(s.from[0]) + size(s.from[1]) : 0)
  const main = all.filter((s) => !s.playIn && s !== thirdPlace)
  if (size(final) !== main.length || main.length < 3) return null
  const rounds = Array.from({ length: depth(final) }, (_, at) => (
    (knockout[0].competition === 'nba' ? NBA_NAMES : NAMES)[at] ?? (count(final, at) === 2 ** at ? `Round of ${2 ** (at + 1)}` : 'First round'))).reverse()
  return { champion: final.teams[final.winner], rounds, final, thirdPlace, playIn: all.filter((s) => s.playIn) }
}

/** What a series card shows for each team: points for one game or two legs, else games won. */
export const seriesResult = (s) => (s.games.length === 1 || s.aggregate ? s.points : s.wins)
