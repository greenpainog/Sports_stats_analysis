// The reader's own changes to the injury report: players added as out, and players taken off it.
// Kept in this browser only (localStorage) and sent with each projection request (?add=, ?remove=), so
// nobody changes the report for anyone else and a new report doesn't wipe them. A change lasts KEEP_DAYS,
// as old reports do, so a forgotten one doesn't bend the projections for months.
import { reactive } from 'vue'

export const KEEP_DAYS = 10
const STORE = 'my-injuries'
const DAY = 24 * 60 * 60 * 1000

/** The NBA has its own database, so its team and player ids mean other people there. */
const keyOf = (league, teamId) => `${league === 'nba' ? 'nba' : 'europe'}/${teamId}`

/** What was saved, without what is broken or too old: { 'europe/2': [{ id, name, out, at }] }. */
export function readChanges(text, now = Date.now()) {
  let saved
  try {
    saved = JSON.parse(text)
  } catch {
    saved = null
  }
  const changes = {}
  for (const [key, list] of Object.entries(saved && typeof saved === 'object' ? saved : {})) {
    const kept = (Array.isArray(list) ? list : []).filter((c) => Number.isInteger(c?.id) && typeof c.name === 'string'
      && typeof c.out === 'boolean' && now - Date.parse(c.at) < KEEP_DAYS * DAY)
    if (kept.length) changes[key] = kept
  }
  return changes
}

const store = reactive({ changes: {} })
function load() {
  try {
    store.changes = readChanges(localStorage.getItem(STORE))
  } catch {
    store.changes = {} // storage is blocked: changes last until the page closes
  }
}
if (typeof window !== 'undefined') {
  load()
  window.addEventListener('storage', (event) => { if (event.key === STORE) load() }) // another tab changed them
}
function save() {
  try {
    localStorage.setItem(STORE, JSON.stringify(store.changes))
  } catch {
    // Storage is blocked or full: the change still counts on this page.
  }
}

export const changesOf = (league, teamId) => store.changes[keyOf(league, teamId)] ?? []

/** Every change to a league's teams (the European leagues share their players): a round's projections take them all. */
export const allChanges = (league) => Object.entries(store.changes)
  .filter(([key]) => key.startsWith(league === 'nba' ? 'nba/' : 'europe/')).flatMap(([, list]) => list)

/** Mark a player out (`out` true) or take him off the report (false). */
export function change(league, teamId, player, out, now = new Date()) {
  const others = changesOf(league, teamId).filter((c) => c.id !== player.id)
  store.changes = { ...store.changes,
    [keyOf(league, teamId)]: [...others, { id: player.id, name: player.name, out, at: now.toISOString() }] }
  save()
}
/** Forget one change: the report's word counts again. */
export function undo(league, teamId, playerId) {
  const { [keyOf(league, teamId)]: list = [], ...rest } = store.changes
  const left = list.filter((c) => c.id !== playerId)
  store.changes = left.length ? { ...rest, [keyOf(league, teamId)]: left } : rest
  save()
}

/** A preview's team with the changes in its injuries (added ones first, `mine`), and those taken off in `taken_off`. */
export function withChanges(team, changes) {
  if (!changes.length) return team
  const people = new Map(team.players.map((p) => [p.player.id, p.player]))
  const changed = new Set(changes.map((c) => c.id))
  const reported = team.injuries ?? []
  const added = changes.filter((c) => c.out).map((c) => ({
    player: people.get(c.id) ?? { id: c.id, name: c.name, image: null }, team_id: team.team.id, status: 'out', note: '',
    reported_at: c.at, mine: true,
  }))
  return { ...team, injuries: [...added, ...reported.filter((i) => !changed.has(i.player.id))],
    taken_off: reported.filter((i) => changes.some((c) => !c.out && c.id === i.player.id)).map((i) => i.player) }
}

/** The changes to a game's two teams as the API takes them: { add: '44', remove: '' }. */
export function changeParams(changes) {
  const ids = (out) => changes.filter((c) => c.out === out).map((c) => c.id).sort((a, b) => a - b).join(',')
  return { add: ids(true), remove: ids(false) }
}
/** ", with your changes: 1 added, 2 taken off", or ''. */
export function changesText({ add = '', remove = '' } = {}) {
  const count = (ids) => ids.split(',').filter(Boolean).length
  const parts = [[count(add), 'added'], [count(remove), 'taken off']].filter(([n]) => n).map(([n, word]) => `${n} ${word}`)
  return parts.length ? `, with your changes: ${parts.join(', ')}` : ''
}

const plain = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
/**
 * Who can still be marked out: the roster without those already out, most minutes first; `text` filters by name
 * (accents and case don't matter; every word must start a word of the name).
 */
export function candidates(team, text = '') {
  const words = plain(text).split(/\s+/).filter(Boolean)
  const status = new Map((team.injuries ?? []).map((i) => [i.player.id, i.status]))
  return team.players
    .filter((p) => status.get(p.player.id) !== 'out')
    .filter((p) => words.every((w) => plain(p.player.name).split(/[\s'-]+/).some((part) => part.startsWith(w))))
    .map((p) => ({ player: p.player, status: status.get(p.player.id) ?? null, minutes: p.averages?.per_game?.minutes ?? null }))
    .sort((a, b) => (b.minutes ?? -1) - (a.minutes ?? -1) || a.player.name.localeCompare(b.player.name))
}
