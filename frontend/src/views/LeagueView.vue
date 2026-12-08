<!-- One league's page: its latest results and next games, the latest round's best single
     games, this season's standings, and example questions. The three parts load on their
     own (GET /games, /performances, /standings), so a slow or failing one doesn't hold up
     the others. -->
<script setup>
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import ExampleList from '../components/ExampleList.vue'
import GamesStrip from '../components/GamesStrip.vue'
import PerformanceCard from '../components/PerformanceCard.vue'
import StandingsTable from '../components/StandingsTable.vue'
import { getGames, getPerformances, getStandings } from '../lib/api.js'
import { addDays, dayKey, fromDayKey } from '../lib/dates.js'
import { EXAMPLES } from '../lib/examples.js'
import { PERFORMANCE_STATS, roundHeading, STRIP_DAYS, stripGames } from '../lib/league.js'
import { leagueName, LEAGUES } from '../lib/stats.js'

const props = defineProps({ id: { type: String, required: true } })
const known = computed(() => LEAGUES.some((l) => l.id === props.id))

// Each part: { loading, error, data }.
const part = () => ({ loading: true, error: null, data: null })
const state = reactive({ games: part(), performances: part(), standings: part() })

let controller = null
function load(id) {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  Object.assign(state, { games: part(), performances: part(), standings: part() })
  const settle = (name, key) => (result) => {
    if (signal.aborted) return
    state[name] = { loading: false, error: result.error ?? null, data: result[key] ?? null }
  }
  const failed = (name) => (err) => {
    if (!signal.aborted) state[name] = { loading: false, error: String(err), data: null }
  }
  const today = dayKey(new Date())
  const start = fromDayKey(addDays(today, -STRIP_DAYS)).toISOString()
  const end = fromDayKey(addDays(today, STRIP_DAYS + 1)).toISOString()
  getGames(start, end, signal, id).then(settle('games', 'games'), failed('games'))
  getPerformances(id, signal).then(settle('performances', 'performances'), failed('performances'))
  getStandings(id, signal).then(settle('standings', 'standings'), failed('standings'))
}
watch(() => props.id, (id) => { if (known.value) load(id) }, { immediate: true })
onBeforeUnmount(() => controller?.abort())

const strip = computed(() => stripGames(state.games.data ?? []))
const stripEmpty = computed(() => strip.value.played.length + strip.value.coming.length === 0)
const performances = computed(() => state.performances.data)
const standings = computed(() => state.standings.data)
</script>

<template>
  <div v-if="known" class="league">
    <header class="banner">
      <h1>{{ leagueName(id) }}</h1>
      <p v-if="standings" class="season">{{ standings.season }} season</p>
    </header>

    <section class="block">
      <div class="head">
        <h2>Latest games</h2>
        <RouterLink :to="{ name: 'scores', query: { league: id } }">All scores ›</RouterLink>
      </div>
      <p v-if="state.games.loading" class="card note muted">Loading games…</p>
      <p v-else-if="state.games.error" class="card note error">{{ state.games.error }}</p>
      <p v-else-if="stripEmpty" class="card note muted">
        No games in the last or next {{ STRIP_DAYS }} days. The Scores page has the full calendar.
      </p>
      <GamesStrip v-else :played="strip.played" :coming="strip.coming" />
    </section>

    <section class="block">
      <div class="head">
        <h2>Top performances</h2>
        <span v-if="performances" class="muted sub">{{ roundHeading(performances) }}</span>
      </div>
      <p v-if="state.performances.loading" class="card note muted">Loading performances…</p>
      <p v-else-if="state.performances.error" class="card note error">{{ state.performances.error }}</p>
      <p v-else-if="!performances" class="card note muted">No games loaded for this league yet.</p>
      <div v-else class="perfs">
        <PerformanceCard
          v-for="s in PERFORMANCE_STATS" :key="s.key" :title="s.title" :stat="s.key"
          :lines="performances.leaders[s.key] ?? []"
        />
      </div>
    </section>

    <section class="block">
      <div class="head">
        <h2>Standings</h2>
        <span v-if="standings" class="muted sub">Regular season · {{ standings.games }} games played</span>
      </div>
      <p v-if="state.standings.loading" class="card note muted">Loading standings…</p>
      <p v-else-if="state.standings.error" class="card note error">{{ state.standings.error }}</p>
      <p v-else-if="!standings" class="card note muted">No regular-season results yet this season.</p>
      <div v-else class="tables">
        <StandingsTable
          v-for="g in standings.groups" :key="g.name ?? 'all'" :competition="id" :teams="g.teams"
          :title="g.name ? `Group ${g.name}` : ''"
        />
      </div>
    </section>

    <ExampleList :title="`Ask about the ${leagueName(id)}`" :questions="EXAMPLES[id]" />
  </div>
  <section v-else class="card note"><h1>Unknown league</h1></section>
</template>

<style scoped>
.league { display: flex; flex-direction: column; gap: 22px; }
.banner {
  padding: 26px 24px;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.season { margin: 4px 0 0; opacity: 0.85; }
.block { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head h2 { font-size: 18px; margin: 0; }
.sub { font-size: 14px; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.perfs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.tables { display: flex; flex-direction: column; gap: 14px; }
@media (max-width: 640px) {
  .perfs { grid-template-columns: 1fr; }
}
</style>
