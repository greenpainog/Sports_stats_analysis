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
  if (status === 401) return data?.detail || 'The API rejected the key. Check API_KEY (or SPORTS_API_KEY in .env).'
  if (status >= 500 && !data) return 'The stats API is not reachable. Is it running (uvicorn api.main:app)?'
  return data?.message || data?.detail || `The API answered with status ${status}.`
}

async function get(path, params, signal) {
  const response = await fetch(`/api${path}?${new URLSearchParams(params)}`, { signal })
  let data = null
  try {
    data = await response.json()
  } catch {
    // not JSON: the API is down or the proxy could not reach it
  }
  return { status: response.status, data }
}

/**
 * Played and scheduled games starting in [start, end) (ISO date-times); all leagues
 * unless a competition is given. Returns { games } or { error }.
 */
export async function getGames(start, end, signal, competition = null) {
  const { status, data } = await get('/games', { start, end, ...(competition && { competition }) }, signal)
  if (status !== 200 || !Array.isArray(data?.games)) return { error: failure(status, data) }
  return { games: data.games }
}

/**
 * Every game of a league's season, played and scheduled, oldest first; its newest season if none is given.
 * Returns { season: { name, games } } (name null when the league has no games) or { error }.
 */
export async function getSeasonGames(competition, season, signal) {
  const { status, data } = await get('/games', { competition, season: season ?? 'latest' }, signal)
  if (status !== 200 || !Array.isArray(data?.games)) return { error: failure(status, data) }
  return { season: { name: data.season, games: data.games } }
}

/** A league's seasons, newest first (GET /seasons). Returns { seasons: { names, latest } } or { error }. */
export async function getSeasons(competition, signal) {
  const { status, data } = await get('/seasons', { competition }, signal)
  if (status !== 200 || !Array.isArray(data?.seasons)) return { error: failure(status, data) }
  return { seasons: { names: data.seasons, latest: data.latest } }
}

/**
 * The best single games of a league's season, its newest if none is given (GET /performances).
 * Returns { performances }, { performances: null } when the league has no games yet, or { error }.
 */
export async function getPerformances(competition, season, signal) {
  const params = { competition, limit: 5, scope: 'season', ...(season && { season }) }
  const { status, data } = await get('/performances', params, signal)
  if (status === 404) return { performances: null }
  if (status !== 200 || !data?.leaders) return { error: failure(status, data) }
  return { performances: data }
}

/**
 * The regular-season table(s) of a league's season, this one if none is given (GET /standings).
 * Returns { standings }, { standings: null } when there are no results yet, or { error }.
 */
export async function getStandings(competition, season, signal) {
  const { status, data } = await get('/standings', { competition, ...(season && { season }) }, signal)
  if (status === 404) return { standings: null }
  if (status !== 200 || !Array.isArray(data?.groups)) return { error: failure(status, data) }
  return { standings: data }
}

/**
 * One played game's box score (GET /games/{id}/boxscore).
 * Returns { box }, { box: null } when there is no played game with that id, or { error }.
 */
export async function getBoxScore(gameId, signal) {
  const { status, data } = await get(`/games/${encodeURIComponent(gameId)}/boxscore`, {}, signal)
  if (status === 404) return { box: null }
  if (status !== 200 || !data?.home) return { error: failure(status, data) }
  return { box: data }
}

/**
 * One player's game for the box score popup (GET /games/{id}/players/{id}): his line,
 * quarter lines and shots. Returns { game }, { game: null } when he didn't play in it, or { error }.
 */
export async function getPlayerGame(gameId, playerId, signal) {
  const path = `/games/${encodeURIComponent(gameId)}/players/${encodeURIComponent(playerId)}`
  const { status, data } = await get(path, {}, signal)
  if (status === 404) return { game: null }
  if (status !== 200 || !data?.player) return { error: failure(status, data) }
  return { game: data }
}

/**
 * One player's page (GET /players/{id}); season picks the game log's season (his latest if null).
 * Returns { player }, { player: null } when there is no player with that id, or { error }.
 */
export async function getPlayer(playerId, season, signal) {
  const { status, data } = await get(`/players/${encodeURIComponent(playerId)}`, season ? { season } : {}, signal)
  if (status === 404) return { player: null }
  if (status !== 200 || !data?.player) return { error: failure(status, data) }
  return { player: data }
}

/**
 * One team's page (GET /teams/{id}) in one league (its main one if null) and season (its latest if null).
 * Returns { team }, { team: null } when there is no team with that id, or { error }.
 */
export async function getTeam(teamId, competition, season, signal) {
  const params = {}
  if (competition) params.competition = competition
  if (season) params.season = season
  const { status, data } = await get(`/teams/${encodeURIComponent(teamId)}`, params, signal)
  if (status === 404) return { team: null }
  if (status !== 200 || !data?.team) return { error: failure(status, data) }
  return { team: data }
}

/**
 * One game's preview (GET /previews/{competition}/{id}): both teams side by side.
 * Returns { preview }, { preview: null } when the league has no game with that id, or { error }.
 */
export async function getPreview(competition, sourceGameId, signal) {
  const path = `/previews/${encodeURIComponent(competition)}/${encodeURIComponent(sourceGameId)}`
  const { status, data } = await get(path, {}, signal)
  if (status === 404) return { preview: null }
  if (status !== 200 || !data?.home) return { error: failure(status, data) }
  return { preview: data }
}

/**
 * Who steps up when a player is out (GET /teams/{id}/without/{player_id}): each teammate with him and
 * without him, in the games he missed and in the minutes he sat.
 * options: { season, competition } ('all' or one league). Returns { data } or { error }.
 */
export async function getWithoutPlayer(teamId, playerId, { season, competition } = {}, signal) {
  const params = {}
  if (season) params.season = season
  if (competition) params.competition = competition
  const path = `/teams/${encodeURIComponent(teamId)}/without/${encodeURIComponent(playerId)}`
  const { status, data } = await get(path, params, signal)
  if (status !== 200 || !data?.missed) return { error: failure(status, data) }
  return { data }
}

/** The reader's own changes to the injury report (lib/myinjuries.js): { add: '44', remove: '' }. */
function addChanges(params, { add, remove } = {}) {
  if (add) params.add = add
  if (remove) params.remove = remove
}

/**
 * One game's projection (GET /previews/{competition}/{id}/projection), made from the games before tip-off.
 * lines: optional { handicap, total }, a bookmaker's lines to check (handicap for the home team).
 * Returns { projection }, { projection: null } when there is no such game, or { error } (also when there
 * are no earlier games to project from).
 */
export async function getProjection(competition, sourceGameId, lines = {}, signal, out = null, mine = {}) {
  const path = `/previews/${encodeURIComponent(competition)}/${encodeURIComponent(sourceGameId)}/projection`
  const params = Object.fromEntries(Object.entries(lines).filter(([, v]) => v !== null && v !== undefined && v !== ''))
  // out: "what if he's out", the missing players' ids ('' for nobody); null keeps the injury report's.
  if (out != null) params.out = out
  addChanges(params, mine)
  const { status, data } = await get(path, params, signal)
  if (status === 404) return { projection: null }
  if (status !== 200 || !data?.periods) return { error: failure(status, data) }
  return { projection: data }
}

/**
 * One game's player picks (GET /previews/{competition}/{id}/players): both rosters' projected lines, made from
 * the games before tip-off, and where the stats lean against each player's season average.
 * Returns { picks }, { picks: null } when there is no such game, or { error }.
 */
export async function getPlayerPicks(competition, sourceGameId, signal, out = null, mine = {}) {
  const path = `/previews/${encodeURIComponent(competition)}/${encodeURIComponent(sourceGameId)}/players`
  // out: "what if he's out", the missing players' ids ('' for nobody); null keeps the injury report's.
  const params = out == null ? {} : { out }
  addChanges(params, mine)
  const { status, data } = await get(path, params, signal)
  if (status === 404) return { picks: null }
  if (status !== 200 || !data?.home) return { error: failure(status, data) }
  return { picks: data }
}

/**
 * Bookmakers' lines on a game's players (GET /previews/{competition}/{id}/player-odds). The API asks for new ones
 * only when this is called, and at most once in 15 minutes per league. Null when there is nothing to show (the
 * public site, a league nobody prices, or the request failed): the page works without them.
 */
export async function getPlayerOdds(competition, sourceGameId, signal) {
  const path = `/previews/${encodeURIComponent(competition)}/${encodeURIComponent(sourceGameId)}/player-odds`
  const { status, data } = await get(path, {}, signal)
  return status === 200 && data?.available ? data : null
}

/**
 * One round of a league projected, its team picks best first (GET /rounds/{competition}/projections).
 * options: { round, stat }, the current round and every stat by default. Returns { data } or { error }.
 */
export async function getRoundProjections(competition, { round, stat } = {}, mine = {}, signal) {
  const params = { ...(round && { round }), ...(stat && { stat }) }
  addChanges(params, mine)
  const { status, data } = await get(`/rounds/${encodeURIComponent(competition)}/projections`, params, signal)
  return status === 200 && data?.round ? { data } : { error: failure(status, data) }
}

/** The round's player picks at the bookmakers' lines ({ available: false } on the public site). Returns { data } or { error }. */
export async function getRoundPlayerPicks(competition, { round } = {}, mine = {}, signal) {
  const params = round ? { round } : {}
  addChanges(params, mine)
  const { status, data } = await get(`/rounds/${encodeURIComponent(competition)}/player-picks`, params, signal)
  return status === 200 && data ? { data } : { error: failure(status, data) }
}

/**
 * Answer a question: /ask first (it gives tables), then /agent when /ask can't
 * turn the question into one query.
 *
 * Returns { source: 'ask', ask } or { source: 'agent', agent, askMessage } or { error }.
 */
export async function search(question, signal) {
  const ask = await post('/ask', { question }, signal)
  if (ask.status === 401) {
    return { error: 'Search is open to the site owner only for now: every question costs money to answer. '
      + 'The scores, games, players, teams and projections are open to everyone.', signIn: true }
  }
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

/** A bookmaker's page the odds bookmark sent (POST /odds/page). Returns { result } or { error }. */
export async function sendOddsPage(url, text, signal) {
  const { status, data } = await post('/odds/page', { url, text }, signal)
  if (status !== 200 || !data?.status) return { error: failure(status, data) }
  return { result: data }
}


/**
 * What this browser may do (GET /session): { public, signed_in, accounts, account }. On the public site
 * search and imports need the owner's key or the admin account; on a PC without a key everything is
 * allowed. Null when the API can't be reached.
 */
export async function getSession(signal) {
  const { status, data } = await get('/session', {}, signal)
  return status === 200 ? data : null
}

/** The owner signs in with the key; the API answers with a cookie this page's code can't read. */
export async function signIn(key) {
  const { status, data } = await post('/session', { key })
  if (status !== 200) return { error: failure(status, data) }
  return { session: data }
}

/** Sign up or sign in with an email and a password ('sign-up' or 'sign-in'). Returns { session } or { error }. */
export async function accountRequest(action, email, password) {
  const { status, data } = await post(`/account/${action}`, { email, password })
  if (status === 200) return { session: data }
  if (status === 422) return { error: 'Check the email and the password.' }
  return { error: failure(status, data) }
}

/** The admin page: every account (GET /admin/accounts). Returns { accounts } or { error }. */
export async function getAccounts(signal) {
  const { status, data } = await get('/admin/accounts', {}, signal)
  return status === 200 ? { accounts: data } : { error: failure(status, data) }
}

/** An admin change: 'plan', 'password' or 'delete'. Returns { accounts } (the new list) or { error }. */
export async function changeAccount(action, body) {
  const { status, data } = await post(`/admin/accounts/${action}`, body)
  if (status === 200) return { accounts: data }
  if (status === 422) return { error: 'Check the values.' }
  return { error: failure(status, data) }
}

export async function signOut() {
  const response = await fetch('/api/session', { method: 'DELETE' })
  return response.ok ? response.json() : null
}
