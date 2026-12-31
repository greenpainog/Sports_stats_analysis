<!-- One league's page. The green header has the season picker and the tabs:
     Preview: the season's latest games (this season: the next ones too), its standings and its best
     single games. Standings, Match history (every played game) and Schedule (games to come) are the
     full lists. Projections: a round's picks, best first (components/RoundProjections.vue). A finished season has a Playoffs tab too, with its bracket. The season and tab live in the address (/league/euroleague?season=2011-12&tab=history).
     The parts load on their own (GET /seasons, /games, /standings, /performances), so a slow or
     failing one doesn't hold up the others. -->
<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ExampleList from '../components/ExampleList.vue'
import GameRounds from '../components/GameRounds.vue'
import GamesStrip from '../components/GamesStrip.vue'
import PlayoffBracket from '../components/PlayoffBracket.vue'
import PerformanceCard from '../components/PerformanceCard.vue'
import RoundProjections from '../components/RoundProjections.vue'
import StandingsTable from '../components/StandingsTable.vue'
import { getPerformances, getSeasonGames, getSeasons, getStandings } from '../lib/api.js'
import { bracket } from '../lib/bracket.js'
import { EXAMPLES } from '../lib/examples.js'
import { groupTitle, performanceStats, stripGames } from '../lib/league.js'
import { leagueName, LEAGUES } from '../lib/stats.js'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const known = computed(() => LEAGUES.some((l) => l.id === props.id))

const TABS = [
  { id: 'preview', label: 'Preview' }, { id: 'standings', label: 'Standings' },
  { id: 'history', label: 'Match history' }, { id: 'schedule', label: 'Schedule' },
  { id: 'projections', label: 'Projections' },
  { id: 'playoffs', label: 'Playoffs' },
]
const tab = computed(() => (TABS.some((t) => t.id === route.query.tab) ? route.query.tab : 'preview'))
// The address's season; null means the league's newest.
const asked = computed(() => (/^\d{4}-\d{2}$/.test(route.query.season ?? '') ? route.query.season : null))

// Each part: { loading, error, data }.
const part = () => ({ loading: true, error: null, data: null })
const state = reactive({ seasons: part(), games: part(), performances: part(), standings: part() })

const controllers = {}
function start(group, requests) {
  controllers[group]?.abort()
  const { signal } = (controllers[group] = new AbortController())
  for (const [name, key, request] of requests) {
    state[name] = part()
    request(signal).then((result) => {
      if (!signal.aborted) state[name] = { loading: false, error: result.error ?? null, data: result[key] ?? null }
    }, (err) => {
      if (!signal.aborted) state[name] = { loading: false, error: String(err), data: null }
    })
  }
}
watch(() => props.id, (id) => {
  if (known.value) start('league', [['seasons', 'seasons', (signal) => getSeasons(id, signal)]])
}, { immediate: true })
watch([() => props.id, asked], ([id, season]) => {
  if (!known.value) return
  start('season', [
    ['games', 'season', (signal) => getSeasonGames(id, season, signal)],
    ['standings', 'standings', (signal) => getStandings(id, season, signal)],
    ['performances', 'performances', (signal) => getPerformances(id, season, signal)],
  ])
}, { immediate: true })
onBeforeUnmount(() => Object.values(controllers).forEach((c) => c.abort()))

const latest = computed(() => state.seasons.data?.latest ?? null)
const season = computed(() => asked.value ?? latest.value ?? state.games.data?.name ?? null)
const seasons = computed(() => {
  const names = state.seasons.data?.names ?? []
  return season.value && !names.includes(season.value) ? [season.value, ...names] : names
})
// An older season than the league's newest: links to teams and players keep it.
const past = computed(() => (asked.value && latest.value && asked.value < latest.value ? asked.value : null))

const games = computed(() => state.games.data?.games ?? [])
const strip = computed(() => stripGames(games.value))
const played = computed(() => games.value.filter((g) => g.status === 'final'))
const coming = computed(() => games.value.filter((g) => g.status !== 'final'))
const playoffs = computed(() => bracket(games.value))
// The Playoffs tab is there when the season has a bracket (or the address asks for it).
// Projections are about the newest season only.
const tabs = computed(() => TABS.filter((t) => (t.id === 'playoffs' ? playoffs.value : t.id !== 'projections' || !past.value) || tab.value === t.id))
const performances = computed(() => state.performances.data)
const standings = computed(() => state.standings.data)

// On a phone the tabs scroll: bring the open one into view.
const tabBar = ref(null)
watch([tab, tabBar], async () => {
  await nextTick()
  const open = tabBar.value?.querySelector('.active')
  if (open) tabBar.value.scrollLeft = open.offsetLeft - tabBar.value.offsetLeft - 14
}, { immediate: true })

function setQuery(change) {
  router.replace({ query: { ...route.query, ...change } })
}
const tabLink = (id) => ({ query: { ...route.query, tab: id === 'preview' ? undefined : id, round: undefined, stat: undefined } })
const pickSeason = (event) => {
  const value = event.target.value
  setQuery({ season: value === latest.value ? undefined : value })
}
</script>

<template>
  <div v-if="known" class="league">
    <header class="banner">
      <div class="title">
        <h1>{{ leagueName(id) }}</h1>
        <select v-if="seasons.length" class="season" aria-label="Season" :value="season" @change="pickSeason">
          <option v-for="s in seasons" :key="s" :value="s">{{ s }}</option>
        </select>
      </div>
      <nav ref="tabBar" class="tabs" :aria-label="`${leagueName(id)} pages`">
        <RouterLink v-for="t in tabs" :key="t.id" :to="tabLink(t.id)" replace class="tab"
                    :class="{ active: tab === t.id }" :aria-current="tab === t.id ? 'page' : undefined"
                    active-class="" exact-active-class="">{{ t.label }}</RouterLink>
      </nav>
    </header>

    <section v-if="tab === 'preview'" class="block">
      <div class="head">
        <h2>Latest games</h2>
        <RouterLink :to="tabLink('history')" replace>Match history ›</RouterLink>
      </div>
      <p v-if="state.games.loading" class="card note muted">Loading games…</p>
      <p v-else-if="state.games.error" class="card note error">{{ state.games.error }}</p>
      <p v-else-if="!games.length" class="card note muted">No games for this season.</p>
      <GamesStrip v-else :played="strip.played" :coming="strip.coming" />
    </section>

    <section v-if="tab === 'preview' || tab === 'standings'" class="block">
      <div class="head">
        <h2>Standings</h2>
        <span v-if="standings" class="muted sub">Regular season · {{ standings.games }} games played</span>
      </div>
      <p v-if="state.standings.loading" class="card note muted">Loading standings…</p>
      <p v-else-if="state.standings.error" class="card note error">{{ state.standings.error }}</p>
      <p v-else-if="!standings" class="card note muted">No regular-season results for this season.</p>
      <div v-else class="tables">
        <StandingsTable
          v-for="g in standings.groups" :key="g.name ?? 'all'" :competition="id" :teams="g.teams"
          :title="groupTitle(id, g.name)" :season="past"
        />
      </div>
    </section>

    <section v-if="tab === 'preview'" class="block">
      <div class="head">
        <h2>Top performances</h2>
        <span v-if="performances" class="muted sub">
          Best single games of {{ performances.season }} · {{ performances.games_played }} games played
        </span>
      </div>
      <p v-if="state.performances.loading" class="card note muted">Loading performances…</p>
      <p v-else-if="state.performances.error" class="card note error">{{ state.performances.error }}</p>
      <p v-else-if="!performances" class="card note muted">No games for this season.</p>
      <div v-else class="perfs">
        <PerformanceCard
          v-for="s in performanceStats(id)" :key="s.key" :title="s.title" :stat="s.key" :competition="id"
          :lines="performances.leaders[s.key] ?? []" :season="past"
        />
      </div>
    </section>

    <section v-if="tab === 'history' || tab === 'schedule'" class="block">
      <div class="head">
        <h2>{{ tab === 'history' ? 'Match history' : 'Schedule' }}</h2>
        <RouterLink v-if="!past" :to="{ name: 'scores', query: { league: id } }">Calendar ›</RouterLink>
      </div>
      <p v-if="state.games.loading" class="card note muted">Loading games…</p>
      <p v-else-if="state.games.error" class="card note error">{{ state.games.error }}</p>
      <GameRounds v-else-if="tab === 'history' && played.length" :key="`history-${id}`" :games="played" latest />
      <GameRounds v-else-if="tab === 'schedule' && coming.length" :key="`schedule-${id}`" :games="coming" />
      <p v-else-if="tab === 'history'" class="card note muted">No games played yet this season.</p>
      <p v-else class="card note muted">
        <template v-if="past">The {{ season }} season is over. </template>
        <template v-else>No more games are scheduled for now. </template>
        <RouterLink :to="tabLink('history')" replace>See its match history ›</RouterLink>
      </p>
    </section>

    <section v-if="tab === 'projections'" class="block">
      <div class="head"><h2>Projections</h2></div>
      <p v-if="past" class="card note muted">Projections cover this season only.
        <RouterLink :to="{ query: { ...route.query, season: undefined } }" replace>Go to this season ›</RouterLink></p>
      <RoundProjections v-else :key="id" :league="id" />
    </section>

    <section v-if="tab === 'playoffs'" class="block">
      <div class="head"><h2>Playoffs</h2></div>
      <p v-if="state.games.loading" class="card note muted">Loading games…</p>
      <p v-else-if="state.games.error" class="card note error">{{ state.games.error }}</p>
      <PlayoffBracket v-else-if="playoffs" :bracket="playoffs" />
      <p v-else class="card note muted">
        {{ past ? `The ${season} season has no finished playoffs.` : 'The bracket appears here once the playoffs are over.' }}
      </p>
    </section>

    <p v-if="id === 'nba'" class="muted sub">
      NBA data: <a href="https://sportsdataverse.org" target="_blank" rel="noopener">SportsDataverse</a>
      (<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC BY 4.0</a>), adapted.
      GreenStats isn't affiliated with the NBA.
    </p>
    <ExampleList v-if="tab === 'preview' && !past && EXAMPLES[id]" :title="`Ask about the ${leagueName(id)}`" :questions="EXAMPLES[id]" />
  </div>
  <section v-else class="card note"><h1>Unknown league</h1></section>
</template>

<style scoped>
.league { display: flex; flex-direction: column; gap: 22px; }
.banner {
  padding: 24px 24px 0;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.title { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.season {
  appearance: none; cursor: pointer; font: inherit; font-size: 14px; font-weight: 600; color: var(--on-brand);
  padding: 6px 32px 6px 14px; border-radius: 999px; border: 1px solid rgb(255 255 255 / 0.28);
  /* the arrow: a small chevron, white like the text in both themes */
  background: rgb(255 255 255 / 0.12) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='2.6' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E") no-repeat right 12px center;
}
.season:hover { background-color: rgb(255 255 255 / 0.2); }
.season option { background: var(--surface); color: var(--text); }
.tabs { display: flex; gap: 26px; margin-top: 18px; overflow-x: auto; scrollbar-width: none; }
.tab {
  flex: none; padding: 8px 0 13px; border-bottom: 3px solid transparent; color: var(--on-brand); opacity: 0.72;
  font-weight: 600; text-decoration: none; white-space: nowrap;
}
.tab:hover { opacity: 1; }
.tab.active { opacity: 1; border-bottom-color: var(--on-brand); }
.banner :focus-visible { outline-color: var(--on-brand); outline-offset: -2px; }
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
  .banner { padding: 20px 14px 0; }
  /* to the header's edges, so a fifth tab shows (and scrolls) instead of hiding */
  .tabs { gap: 12px; margin-inline: -14px; padding-inline: 14px; }
  .tab { font-size: 13px; }
}
</style>
