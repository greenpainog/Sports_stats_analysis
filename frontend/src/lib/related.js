// "Related searches" under an answer: follow-up questions built from the answer itself
// (its subject, stats and filters). No extra LLM call, so they cost nothing.
import { isBoxLine, joinAnd } from './results.js'
import { longLabel } from './stats.js'

const MAX = 4

/** Follow-up questions for an /ask response (single subject or ranking). */
export function relatedSearches(ask) {
  if (!ask || ask.status !== 'answered') return []
  const out = ask.result ? forSpec(ask.spec, ask.result) : forRanking(ask.ranking_kind, ask.ranking_result)
  const asked = ask.question.trim().toLowerCase()
  return [...new Set(out)].filter((q) => q.toLowerCase() !== asked).slice(0, MAX)
}

function forSpec(spec, result) {
  const who = result.subject
  const what = isBoxLine(Object.keys(result.summary)) ? 'full stats' : joinAnd(Object.keys(result.summary)
    .filter((stat) => stat !== 'minutes' || !spec.stats || spec.stats.includes('minutes')).map(longLabel))
  const out = []
  if (spec.last_n !== 5) out.push(`${who} ${what} last 5 games`)
  if (spec.last_n || spec.opponent || spec.venue) out.push(`${who} ${what} this season`)
  if (!spec.season) out.push(`${who} ${what} last season`)
  const latest = result.games.at(-1)?.opponent
  if (!spec.opponent && latest) out.push(`${who} ${what} against ${latest}`)
  if (!spec.venue) out.push(`${who} ${what} at home vs away`)
  return out
}

function forRanking(kind, result) {
  if (!result) return []
  const stat = result.stats?.[0]
  if (kind === 'player_rankings' && result.players?.length && stat) {
    const [top, second] = result.players
    return [
      `${top.player} ${longLabel(stat)} last 5 games`,
      second && `${top.player} vs ${second.player} ${longLabel(stat)} this season`,
      `${top.team} ${longLabel(stat)} per game this season`,
      `who leads in ${longLabel(stat)} last season`,
    ].filter(Boolean)
  }
  if (kind === 'team_rankings' && result.teams?.length && stat) {
    const [top] = result.teams
    return [
      `${top.team} ${longLabel(stat)} last 5 games`,
      `${top.team} record this season`,
      `which team allows the most ${longLabel(stat)}`,
    ]
  }
  return []
}
