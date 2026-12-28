<!-- A league page's Projections tab: one round's games projected, and its picks best first: teams (who wins, who
     gets more of a stat, overs and unders) and players (at the bookmakers' real lines, on the user's PC only).
     A played round shows what came in. The round and stat live in the address (?round=&stat=).
     The team part and the player part load on their own (GET /rounds/{league}/...). -->
<script setup>
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getRoundPlayerPicks, getRoundProjections } from '../lib/api.js'
import { stripDay } from '../lib/league.js'
import { sideOrder } from '../lib/matchup.js'
import { allChanges, changeParams, changesText } from '../lib/myinjuries.js'
import { percent } from '../lib/projection.js'
import { gameLink, gameName, neighbours, outcome, pickDetail, playerOutcome, playerRecordText, recordText, statRows, tally } from '../lib/rounds.js'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({ league: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const text = (value) => (typeof value === 'string' && value ? value : null)
const round = computed(() => text(route.query.round))
const stat = computed(() => text(route.query.stat))
const mine = computed(() => changeParams(allChanges(props.league)))
const setQuery = (change) => router.replace({ query: { ...route.query, ...change } })

const team = reactive({ loading: true, error: null, data: null })
const players = reactive({ loading: true, error: null, data: null })
const controllers = {}
async function load(name, part, request) {
  controllers[name]?.abort()
  const { signal } = (controllers[name] = new AbortController())
  Object.assign(part, { loading: true, error: null })
  try {
    const result = await request(signal)
    if (!signal.aborted) Object.assign(part, { loading: false, error: result.error ?? null, data: result.data ?? null })
  } catch (err) {
    if (!signal.aborted) Object.assign(part, { loading: false, error: String(err), data: null })
  }
}
const asked = computed(() => [props.league, round.value, mine.value.add, mine.value.remove].join('|'))
watch([asked, stat], ([now], [before] = []) => {
  if (now !== before) team.data = null
  load('team', team, (signal) => getRoundProjections(props.league, { round: round.value, stat: stat.value }, mine.value, signal))
}, { immediate: true })
watch(asked, () => {
  players.data = null
  load('players', players, (signal) => getRoundPlayerPicks(props.league, { round: round.value }, mine.value, signal))
}, { immediate: true })
onBeforeUnmount(() => Object.values(controllers).forEach((c) => c.abort()))

const nba = computed(() => props.league === 'nba')
const order = computed(() => sideOrder(props.league))
const step = computed(() => (team.data ? neighbours(team.data.rounds, team.data.round.key) : { before: null, after: null }))
const games = computed(() => new Map((team.data?.games ?? []).map((g) => [g.game.source_game_id, g.game])))
const capital = (name) => name[0].toUpperCase() + name.slice(1)
const lists = computed(() => (team.data ? [
  { id: 'matchups', title: 'Who wins, who gets more', order: 'The surest first.', picks: team.data.matchups,
    empty: 'Nothing sure enough here: these start at a 60% chance.' },
  { id: 'over_unders', title: 'Overs and unders', order: 'The furthest from an average game first.', picks: team.data.over_unders,
    empty: 'None yet: they need some past games to go on.' },
].map((l) => ({ ...l, tally: tally(l.picks), record: recordText(team.data.record[l.id]) })) : []))
const sides = (entry) => order.value.map((side) => ({ side, team: entry.game[side], points: entry[`projected_${side}`],
  final: entry.game[`${side}_score`], wins: entry.home_wins == null ? null : side === 'home' ? entry.home_wins : 1 - entry.home_wins }))
const priced = computed(() => (players.data?.picks ?? []).filter((p) => games.value.has(p.source_game_id)))
const playerTally = computed(() => {
  const known = priced.value.filter((p) => p.result === 'won' || p.result === 'lost')
  return known.length ? `${known.filter((p) => p.result === 'won').length} of ${known.length} came in` : ''
})
</script>

<template>
  <div class="tab-body">
    <div class="bar">
      <div v-if="team.data" class="rounds">
        <button type="button" :disabled="!step.before" aria-label="Previous round" @click="setQuery({ round: step.before })">‹</button>
        <select :value="team.data.round.key" :aria-label="nba ? 'Day' : 'Round'" @change="setQuery({ round: $event.target.value })">
          <option v-for="r in team.data.rounds" :key="r.key" :value="r.key">{{ r.title }}</option>
        </select>
        <button type="button" :disabled="!step.after" aria-label="Next round" @click="setQuery({ round: step.after })">›</button>
        <span class="muted small">{{ team.data.round.played }} of {{ team.data.round.games }} played</span>
      </div>
      <label v-if="team.data" class="muted small">Team picks on
        <select :value="stat ?? ''" @change="setQuery({ stat: $event.target.value || undefined })">
          <option value="">every stat</option>
          <option v-for="s in team.data.stats" :key="s.key" :value="s.key">{{ s.name }}</option>
        </select>
      </label>
    </div>

    <p v-if="!team.data && team.loading" class="card note muted">Working out the round… (the first time after an update can take half a minute)</p>
    <p v-else-if="team.error" class="card note error">{{ team.error }}</p>
    <template v-else-if="team.data">
      <p class="muted small lead">Suggestions, not predictions. <strong>The team lines are ours, not a bookmaker's:</strong>
        each is the boldest line the model still gives 75%. A bookmaker's line is usually closer to the projection, so
        compare it before you trust a pick.{{ changesText(mine).replace(/^, w/, ' W') }}</p>
      <div class="lists" :class="{ busy: team.loading }">
        <section v-for="l in lists" :key="l.id" class="card list">
          <h3>{{ l.title }}<span v-if="l.tally" class="tally">{{ l.tally }}</span></h3>
          <p v-if="l.picks.length" class="muted small">{{ l.order }} {{ l.record }}</p>
          <p v-if="!l.picks.length" class="muted small">{{ l.empty }}</p>
          <ol v-else>
            <li v-for="p in l.picks" :key="`${p.source_game_id}-${p.stat}-${p.kind}-${p.who}`">
              <div class="what">
                <span class="pick">{{ p.text }}</span>
                <span class="muted small"><RouterLink :to="gameLink(games.get(p.source_game_id))">{{ gameName(games.get(p.source_game_id)) }}</RouterLink>
                  · {{ pickDetail(p) }}</span>
              </div>
              <div class="right">
                <span class="chance">{{ percent(p.probability) }}</span>
                <span v-if="outcome(p, league)" class="small" :class="outcome(p, league).won ? 'won' : 'lost'">
                  {{ outcome(p, league).won ? '✓' : '✗' }} {{ outcome(p, league).text }}</span>
              </div>
            </li>
          </ol>
        </section>
      </div>
    </template>

    <section v-if="team.data && (players.loading || players.error || players.data?.available)" class="card list">
      <h3>Player picks<span v-if="playerTally" class="tally">{{ playerTally }}</span></h3>
      <p v-if="players.loading" class="muted small">Reading the bookmakers' lines and working out every player…</p>
      <p v-else-if="players.error" class="error small">{{ players.error }}</p>
      <template v-else>
        <p class="muted small">At Stoiximan's and Superbet's real lines. {{ playerRecordText(players.data.record) }}</p>
        <p v-if="!players.data.priced" class="muted small">{{ team.data.round.played === team.data.round.games
          ? 'No picks were saved before this round.' : "No bookmaker has lines on this round's players yet." }}</p>
        <p v-else-if="!priced.length" class="muted small">No pick: the model finds no side of these lines it can back.</p>
        <ol v-else>
          <li v-for="p in priced" :key="`${p.player.id}-${p.market}`">
            <div class="what">
              <span class="pick">{{ p.text }}</span>
              <span class="muted small"><RouterLink :to="gameLink(games.get(p.source_game_id))">{{ gameName(games.get(p.source_game_id)) }}</RouterLink>
                · Projection {{ p.mean.toFixed(1) }} · {{ p.bookmaker }} {{ p.price.toFixed(2) }} ({{ percent(p.book_probability) }})</span>
            </div>
            <div class="right">
              <span class="chance">{{ percent(p.probability) }}</span>
              <span v-if="playerOutcome(p)" class="small" :class="{ won: playerOutcome(p).won, lost: playerOutcome(p).won === false }">
                {{ playerOutcome(p).won == null ? '' : playerOutcome(p).won ? '✓' : '✗' }} {{ playerOutcome(p).text }}</span>
            </div>
          </li>
        </ol>
        <p v-if="players.data.left_out" class="muted small">{{ players.data.left_out }} players left out: our numbers are too far
          from the bookmakers'. Each game's Player picks lists them.</p>
      </template>
    </section>

    <section v-if="team.data" class="games">
      <h3>Every game</h3>
      <p class="muted small lead">Each team's chance to win and its projected points{{ team.data.round.played ? ', with the final score in grey before them' : '' }}.</p>
      <div class="grid">
        <article v-for="g in team.data.games" :key="g.game.source_game_id" class="card game">
          <div class="when muted small"><span>{{ stripDay(g.game) }}</span>
            <RouterLink :to="gameLink(g.game)">{{ g.game.game_id ? 'Box score' : 'Preview' }} ›</RouterLink></div>
          <div v-for="s in sides(g)" :key="s.side" class="side">
            <TeamBadge :team="s.team" :size="26" />
            <span class="name" :title="s.team.name">{{ s.team.name }}</span>
            <span class="muted small">{{ s.wins == null ? '' : percent(s.wins) }}</span>
            <span v-if="s.final != null" class="final" title="Final score">{{ s.final }}</span>
            <strong class="points" title="Projected points">{{ s.points == null ? '–' : s.points.toFixed(1) }}</strong>
          </div>
          <p v-if="g.missing.length" class="muted small">Out: {{ g.missing.join(', ') }}</p>
          <details v-if="statRows(g, team.data.stats).length">
            <summary class="small">Every projected stat</summary>
            <table class="small">
              <thead><tr><th></th><th v-for="s in sides(g)" :key="s.side" scope="col">{{ s.team.name }}</th></tr></thead>
              <tbody><tr v-for="r in statRows(g, team.data.stats)" :key="r.key">
                <th scope="row">{{ capital(r.name) }}</th><td v-for="(v, i) in r.values" :key="i">{{ v }}</td></tr></tbody>
            </table>
          </details>
        </article>
      </div>
    </section>

    <details v-if="team.data" class="card how">
      <summary>How these are made</summary>
      <ul class="muted small"><li v-for="m in team.data.method" :key="m">{{ m }}</li></ul>
    </details>
  </div>
</template>

<style scoped>
.tab-body { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.bar { display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; flex-wrap: wrap; }
.rounds { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.bar label { display: flex; align-items: center; gap: 8px; }
.bar select, .rounds button {
  border: 1px solid var(--border); border-radius: 10px; background: var(--surface); color: var(--text); font: inherit; padding: 6px 10px;
}
.rounds button { cursor: pointer; min-width: 36px; }
.rounds button:disabled { color: var(--disabled); cursor: default; }
.small { font-size: 13px; }
.lead, .list p, .game p { margin: 0; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.busy { opacity: 0.6; }
.lists { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: start; }
.list { padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
h3 { font-size: 16px; margin: 0; }
.list h3 { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
.tally { font-size: 13px; color: var(--accent); }
ol { list-style: none; margin: 0; padding: 0; counter-reset: rank; }
li { counter-increment: rank; }
ol li { display: flex; gap: 10px; padding: 8px 0; border-top: 1px solid var(--border); }
ol li::before { content: counter(rank); color: var(--muted); font-size: 13px; min-width: 2ch; text-align: right; line-height: 1.6; }
.what { display: flex; flex-direction: column; flex: 1; min-width: 0; }
.pick { font-weight: 600; font-size: 14px; }
.right { display: flex; flex-direction: column; align-items: flex-end; white-space: nowrap; }
.chance { font-weight: 700; font-variant-numeric: tabular-nums; }
.won { color: var(--win); } .lost { color: var(--loss); }
.games { display: flex; flex-direction: column; gap: 10px; }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.game { padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.when { display: flex; justify-content: space-between; }
.side { display: flex; align-items: center; gap: 10px; min-width: 0; }
.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.points { min-width: 5ch; text-align: right; font-variant-numeric: tabular-nums; }
.final { color: var(--muted); font-variant-numeric: tabular-nums; }
summary { cursor: pointer; }
table { width: 100%; border-collapse: collapse; margin-top: 6px; }
th, td { text-align: right; padding: 4px 0 4px 8px; font-variant-numeric: tabular-nums; border-top: 1px solid var(--border); font-weight: 500; }
th:first-child { text-align: left; padding-left: 0; font-weight: 400; color: var(--muted); }
thead th { border-top: 0; font-size: 12px; }
.how { padding: 12px 16px; }
@media (max-width: 760px) { .lists, .grid { grid-template-columns: 1fr; } }
</style>
