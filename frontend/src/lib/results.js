// Turn API answers into what the results page shows: a headline sentence and tables.
// Everything here is plain functions (no Vue), so it is easy to test.
import { BOX_COLUMNS, minutesText, shooting } from './boxscore.js'
import { venueWord } from './matchup.js'
import { LEAGUES, formatAverage, formatNumber, leagueColumns, leagueName, longLabel, shortLabel, summaryAverage, summaryTotal } from './stats.js'

const leagueShort = (id) => LEAGUES.find((l) => l.id === id)?.short ?? id ?? ''

const DATE = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

export const formatDate = (iso) => (iso ? DATE.format(new Date(iso)) : '–')

/** Both teams' games behind a "last N games" matchup, one list each: [{ type: 'games', title, result }].
 * The title names the league: a matchup covers one league only, even for "in all leagues". */
export const matchupGames = (matchup) => [matchup?.team_a_games, matchup?.team_b_games]
  .filter((r) => r?.games.length).map((result) => ({ type: 'games', title: [result.subject, leagueName(result.games[0].competition)].filter(Boolean).join(' · '), result }))

// "His stats", "full stats": the whole box score line, shown as a game's box score is (FG 5/11, MIN 22:47).
const LINE = ['points', 'fg2_made', 'fg2_attempted', 'fg3_made', 'fg3_attempted', 'ft_made', 'ft_attempted',
  'total_rebounds', 'assists', 'steals', 'turnovers', 'blocks']
export const isBoxLine = (stats) => LINE.every((s) => stats.includes(s))

const plusMinus = (n, text) => (n > 0 ? `+${text}` : text)

/** A box score cell from a line's numbers; show: how a plain number is written. */
function boxCell(column, line, show, competition) {
  if (column.needs) {
    if (line[column.needs] == null) return '–'
    if (show === formatNumber) return shooting(line, column.key)
    const add = (end) => (column.key === 'fg' ? line[`fg2_${end}`] + line[`fg3_${end}`] : line[`${column.key}_${end}`])
    return `${show(add('made'))}/${show(add('attempted'))}`
  }
  const n = line[column.key]
  if (n == null) return '–'
  if (column.key === 'minutes') return minutesText(n, competition)
  return column.key === 'plus_minus' ? plusMinus(n, show(n)) : show(n)
}

/** The columns of a list of stats: a box score's when the whole line is there (then any others), else one per stat.
 * Each has game(values), average(summary) and total(summary). */
function statColumns(summary, competition) {
  const stats = Object.keys(summary)
  const plain = (stat) => ({ key: stat, label: shortLabel(stat), title: longLabel(stat),
    game: (values) => formatNumber(values[stat]), average: (sum) => summaryAverage(sum[stat]), total: (sum) => summaryTotal(sum[stat]) })
  if (!isBoxLine(stats)) return stats.map(plain)
  const box = leagueColumns(BOX_COLUMNS, stats.includes('efficiency') ? 'nba' : competition)
  const lineOf = (sum, pick) => Object.fromEntries(Object.entries(sum).map(([k, s]) => [k, s?.games && s.total != null ? pick(s) : null]))
  const used = new Set(box.flatMap((c) => (c.key === 'fg' ? [] : c.needs ? [`${c.key}_made`, `${c.key}_attempted`] : [c.key])))
  return [
    ...box.filter((c) => summary[c.needs ?? c.key]?.games).map( // no column for what none of these games recorded
      ({ key, label, title, needs, wide }) => ({ key, label, title, needs, wide,
      game: (values) => boxCell({ key, needs }, values, formatNumber, competition),
      average: (sum) => boxCell({ key, needs }, lineOf(sum, (s) => s.total / s.games), formatAverage, competition),
      total: (sum) => boxCell({ key, needs }, lineOf(sum, (s) => s.total), formatNumber, competition),
      pct: (sum) => {
        const made = key === 'fg' ? sum.fg2_made?.total + sum.fg3_made?.total : sum[`${key}_made`]?.total
        const tried = key === 'fg' ? sum.fg2_attempted?.total + sum.fg3_attempted?.total : sum[`${key}_attempted`]?.total
        return needs && tried ? `${formatAverage((100 * made) / tried)}%` : ''
      } })),
    ...stats.filter((s) => !used.has(s) && !s.startsWith('fg2_')).map(plain),
  ]
}

const cells = (columns, how, from) => Object.fromEntries(columns.map((c) => [c.key, c[how](from)]))
const GP = { key: 'games', label: 'GP' }

/** The games table of a QueryResponse: one row per game, then Average and Total rows (and the shooting
 * percentages under a whole box score line). */
export function gamesTable(result) {
  const stats = Object.keys(result.summary)
  const columns = statColumns(result.summary, result.games[0]?.competition)
  const rows = result.games.map((game) => {
    const scored = game.team_score !== null && game.opponent_score !== null
    const won = scored && game.team_score > game.opponent_score
    return {
      id: game.game_id,
      date: formatDate(game.start_time),
      at: venueWord(game.venue, game.competition),
      opponent: game.opponent,
      result: scored ? `${won ? 'W' : 'L'} ${game.team_score}-${game.opponent_score}` : '–',
      won,
      league: leagueShort(game.competition),
      leagueName: leagueName(game.competition),
      values: cells(columns, 'game', game.values),
    }
  })
  const footer = [
    { label: 'Average', values: cells(columns, 'average', result.summary) },
    { label: 'Total', values: cells(columns, 'total', result.summary) },
  ]
  const box = isBoxLine(stats)
  if (box) footer.push({ label: 'Shooting', values: cells(columns.filter((c) => c.pct), 'pct', result.summary) })
  // Games from more than one league (a question that named none): tag each game with its league.
  const showLeague = new Set(result.games.map((g) => g.competition)).size > 1
  return { columns, rows, footer, showLeague, box }
}

/** An answer over several leagues: one row per league, its games and averages. Null for one league. */
export function leagueTable(result) {
  if (!result?.by_league || result.by_league.length < 2) return null
  const columns = statColumns(result.summary, result.by_league[0].competition)
  return {
    columns: [GP, ...columns],
    rows: result.by_league.map((split) => ({
      rank: null, name: leagueName(split.competition),
      values: { games: split.games, ...cells(columns, 'average',
        Object.fromEntries(Object.entries(split.summary).map(([k, s]) => [k, s?.games ? s : null]))) },
    })),
  }
}

/** A comparison ("with X vs without X", "home vs away"): one row per side, its averages. */
export function comparisonTable(result) {
  const columns = statColumns(result.summary, result.comparison.find((s) => s.result.games?.length)?.result.games[0].competition)
  return {
    columns: [GP, ...columns],
    rows: result.comparison.map((side) => ({
      rank: null, name: side.label,
      values: { games: side.result.games.length, ...cells(columns, 'average', side.result.summary) },
    })),
  }
}

/** One phrase per stat: "17.2 points per game", "35.3% three-point percentage (6/17)", "a 2-1 record". */
export function statPhrase(stat, s) {
  if (!s) return null
  if (s.wins !== null && s.wins !== undefined) return `a ${s.wins}-${s.losses} record`
  if (s.pct !== null && s.pct !== undefined) {
    const shots = s.made !== null && s.made !== undefined ? ` (${formatNumber(s.made)}/${formatNumber(s.attempted)})` : ''
    return `${formatAverage(s.pct)}% ${longLabel(stat)}${shots}`
  }
  if (s.per_game !== null && s.per_game !== undefined) return `${formatAverage(s.per_game)} ${longLabel(stat)} per game`
  if (s.value !== null && s.value !== undefined) return `${formatAverage(s.value)} ${longLabel(stat)}`
  return null
}

/** "a, b and c" */
export function joinAnd(parts) {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`
}

/** The span of games in words, from the spec: "over the last 5 games against Real Madrid at home".
 * leagues: the leagues of an all-leagues answer, e.g. ['euroleague', 'greek_league']. */
const OP_WORDS = { '<': 'under', '<=': 'at most', '>': 'over', '>=': 'at least' }

/** "teams with pace under 74", "teams that allow over 85 points". */
export function opponentWords(conditions) {
  return `teams ${joinAnd(conditions.map(({ stat, side, op, value }) => (side === 'opponent'
    ? `that allow ${OP_WORDS[op]} ${value} ${longLabel(stat)}` : `with ${longLabel(stat)} ${OP_WORDS[op]} ${value}`)))}`
}

export function spanWords(spec, games, leagues = [], names = null) {
  const parts = []
  parts.push(spec?.last_n ? `over the last ${spec.last_n} games` : `over ${games} game${games === 1 ? '' : 's'}`)
  if (spec?.opponent) parts.push(`against ${spec.opponent}`)
  if (spec?.opponent_is?.length) parts.push(`against ${opponentWords(spec.opponent_is)}`)
  if (spec?.without_player) parts.push(`without ${names?.without_player ?? spec.without_player}`)
  if (spec?.with_player) parts.push(`with ${names?.with_player ?? spec.with_player}`)
  if (spec?.venue === 'home') parts.push('at home')
  if (spec?.venue === 'away') parts.push('on the road')
  if (spec?.season) parts.push(`in ${spec.season}`)
  if (spec?.competition === 'all') {
    if (leagues.length > 1) parts.push(`in ${joinAnd(leagues.map((l) => `the ${leagueName(l)}`))}`)
  } else if (spec?.competition && spec.competition !== 'euroleague') parts.push(`in the ${leagueName(spec.competition)}`)
  return parts.join(' ')
}

/** A note from the API with the stats' names as people write them: "total_rebounds" -> "rebounds". */
export const plainNote = (note) => note.replace(/\b[a-z0-9]+(?:_[a-z0-9]+)+\b/g, (name) => longLabel(name))

const ASKS_AVERAGE = /\b(average[sd]?|averaging|avg|mean|per[ -]game|ppg|rpg|apg)\b/i

/** The sentence in the answer box for a single-subject answer, e.g.
 * "Carlik Jones had 17.2 points per game and a 2-1 record over the last 5 games."
 * question: a "last N games" question that doesn't ask for an average gets the totals: "had 86 points". */
export function headline(result, spec, question = null) {
  const totals = Boolean(spec?.last_n) && question !== null && !ASKS_AVERAGE.test(question)
  // A player's minutes always come with the answer (they lead the table); the sentence has them only when asked for.
  // A whole box score line is in the table: the sentence has its three main numbers.
  const box = isBoxLine(Object.keys(result.summary))
  const asked = Object.entries(result.summary).filter(([stat]) => (box ? ['points', 'total_rebounds', 'assists'].includes(stat)
    : stat !== 'minutes' || (spec?.stats ?? ['minutes']).includes('minutes')))
  const phrases = asked.map(([stat, s]) => (
    totals && s?.per_game != null && s.total != null ? `${formatNumber(s.total)} ${longLabel(stat)}` : statPhrase(stat, s))).filter(Boolean)
  if (!phrases.length) return `${result.subject}: no matching games.`
  const leagues = (result.by_league ?? []).map((split) => split.competition)
  // NBA averages are the regular season's unless the question names a phase: say so.
  const phase = spec?.competition === 'nba' && result.filters?.phase === 'regular_season' ? ' (regular season)' : ''
  return `${result.subject} had ${joinAnd(phrases)} ${spanWords(spec, result.games.length, leagues, result.filters)}${phase}.`
}

/** The first line of the API's own text answer (the rest is the table). */
export const firstLine = (text) => (text || '').split('\n')[0].replace(/:$/, '')

/** A ranking answer as a table. Returns null for kinds shown as text only. */
export function rankingTable(kind, result) {
  if (!result) return null
  if (kind === 'player_rankings') {
    return {
      columns: [{ key: 'team', label: 'TEAM', text: true }, { key: 'games', label: 'GP' },
        { key: 'mpg', label: 'MIN', title: 'Minutes per game' }, // always next to the games
        ...result.stats.filter((s) => s !== 'minutes').map((s) => ({ key: s, label: shortLabel(s), title: longLabel(s) }))],
      rows: result.players.map((p, i) => ({
        rank: p.ranks[result.stats[0]] ?? i + 1, name: p.player,
        values: { team: p.team, games: p.games, mpg: formatAverage(p.minutes_per_game), ...fmt(result.stats, p.values) },
      })),
    }
  }
  if (kind === 'team_rankings') {
    return {
      columns: [{ key: 'games', label: 'GP' }, ...result.stats.map((s) => ({ key: s, label: shortLabel(s), title: longLabel(s) }))],
      rows: result.teams.map((t, i) => ({
        rank: t.ranks[result.stats[0]] ?? i + 1, name: t.team, values: { games: t.games, ...fmt(result.stats, t.values) },
      })),
    }
  }
  if (kind === 'matchup') {
    return {
      columns: [{ key: 'games', label: 'GP' }, ...result.stats.map((s) => ({ key: s, label: shortLabel(s), title: longLabel(s) }))],
      // With venue_b each team has its own venue: "Kolossos (home)", "Aris (away)".
      rows: [[result.team_a, result.filters?.venue ?? 'all games'], [result.team_b, result.filters?.venue_b]].map(([t, where]) => ({
        rank: null, name: result.filters?.venue_b ? `${t.team} (${where})` : t.team,
        values: { games: t.games, ...Object.fromEntries(result.stats.map((s) =>
          [s, `${formatNumber(t.values[s])}${t.ranks[s] ? ` (${t.ranks[s]})` : ''}`])) },
      })),
    }
  }
  if (kind === 'player_profile') {
    const p = result.player
    return {
      columns: [{ key: 'value', label: 'VALUE' }, { key: 'rank', label: `RANK / ${result.ranked_count}` }],
      rows: [ // the games and the minutes first, always
        { rank: null, name: 'games', values: { value: formatNumber(p.games), rank: '–' } },
        { rank: null, name: 'minutes per game', values: { value: formatAverage(p.minutes_per_game), rank: p.ranks.minutes ?? '–' } },
        ...result.stats.filter((s) => s !== 'minutes').map((s) => ({
          rank: null, name: longLabel(s), values: { value: formatNumber(p.values[s]), rank: p.ranks[s] ?? '–' },
        })),
      ],
    }
  }
  if (kind === 'lineups') {
    return {
      columns: [{ key: 'games', label: 'GP' }, { key: 'minutes', label: 'MIN', title: 'Minutes together' },
        { key: 'plus_minus', label: '+/-' }, { key: 'net_per_40', label: '+/- /40', title: 'Plus-minus per 40 minutes' },
        { key: 'net_rating', label: 'NRTG', title: 'Net rating per 100 possessions' }],
      rows: result.lineups.map((l, i) => ({
        rank: i + 1, name: l.players.join(' · '),
        flag: l.small_sample ? 'Small sample' : null,
        values: { games: l.games, minutes: formatAverage(l.minutes), plus_minus: signed(l.plus_minus),
          net_per_40: signed(l.net_per_40), net_rating: signed(l.net_rating) },
      })),
    }
  }
  return null
}

/** "+3", "-4.5", "0" for plus-minus style numbers. */
export function signed(value) {
  if (value === null || value === undefined) return '–'
  const text = formatNumber(value)
  return value > 0 ? `+${text}` : text
}

/** The answer box sentence for a lineups answer, with the small-sample warning. */
export function lineupsHeadline(result) {
  const shown = result.lineups.length
  const small = result.lineups.filter((l) => l.small_sample).length
  const by = { net_rating: 'net rating', net_per_40: 'plus-minus per 40 minutes', plus_minus: 'plus-minus',
    minutes: 'minutes together', off_rating: 'offensive rating', def_rating: 'defensive rating' }[result.sort] ?? result.sort
  const first = result.order === 'lowest' ? 'lowest' : 'highest'
  let text = `${result.team} ${result.size}-man lineups by ${by}, ${first} first, over ${result.games} games ` +
    `(${result.lineup_count} different lineups played together).`
  if (small === shown && shown) text += ` All ${shown} shown played under 40 minutes together, so these are small samples.`
  else if (small) text += ` ${small} of the ${shown} shown played under 40 minutes together (small samples).`
  return text
}

function fmt(stats, values) {
  return Object.fromEntries(stats.map((s) => [s, formatNumber(values[s])]))
}

/** The answer box sentence for a ranking answer. */
export function rankingHeadline(kind, result, message) {
  if (kind === 'player_rankings' && result?.players?.length) {
    const top = result.players[0]
    const stat = result.stats[0]
    const per = result.per === 'game' ? ' per game' : ''
    return `${top.player} (${top.team}) leads in ${longLabel(stat)} with ${formatNumber(top.values[stat])}${per}.`
  }
  if (kind === 'team_rankings' && result?.teams?.length) {
    const top = result.teams[0]
    const stat = result.stats[0]
    const per = result.per === 'game' ? ' per game' : ''
    return `${top.team} leads in ${longLabel(stat)} with ${formatNumber(top.values[stat])}${per}.`
  }
  if (kind === 'lineups' && result?.lineups) return lineupsHeadline(result)
  return firstLine(message)
}
