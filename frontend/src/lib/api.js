// Calls to the stats API. In development Vite forwards /api/... to it (see vite.config.js).

async function post(path, body, signal) {
  const response = await fetch(`/api${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  let data = null
  try {
    data = await response.json()
  } catch {
    // not JSON: the API is down or the proxy could not reach it
  }
  return { status: response.status, data }
}

function failure(status, data) {
  if (status === 401) return 'The API rejected the key. Check API_KEY (or SPORTS_API_KEY in .env).'
  if (status >= 500 && !data) return 'The stats API is not reachable. Is it running (uvicorn api.main:app)?'
  return data?.message || data?.detail || `The API answered with status ${status}.`
}

/**
 * Played and scheduled games starting in [start, end) (ISO date-times), all leagues.
 * Returns { games } or { error }.
 */
export async function getGames(start, end, signal) {
  const response = await fetch(`/api/games?${new URLSearchParams({ start, end })}`, { signal })
  let data = null
  try {
    data = await response.json()
  } catch {
    // not JSON: the API is down or the proxy could not reach it
  }
  if (response.status !== 200 || !Array.isArray(data?.games)) return { error: failure(response.status, data) }
  return { games: data.games }
}

/**
 * Answer a question: /ask first (it gives tables), then /agent when /ask can't
 * turn the question into one query.
 *
 * Returns { source: 'ask', ask } or { source: 'agent', agent, askMessage } or { error }.
 */
export async function search(question, signal) {
  const ask = await post('/ask', { question }, signal)
  if (ask.status !== 200 && !ask.data?.status) return { error: failure(ask.status, ask.data) }
  if (ask.data.status === 'error') return { error: ask.data.message }
  if (ask.data.status === 'answered' || ask.data.status === 'needs_clarification') {
    return { source: 'ask', ask: ask.data }
  }
  // unanswerable or invalid for /ask: the agent can make several lookups
  const agent = await post('/agent', { question }, signal)
  if (agent.status !== 200) return { error: failure(agent.status, agent.data) }
  return { source: 'agent', agent: agent.data, askMessage: ask.data.message }
}
