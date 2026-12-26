<!-- One player's page (/player/123): a header with his photo, team and bio, then three tabs.
     Overview: next game, latest game, last 5 games, averages per league and season.
     Games: the game log of a season. Splits: that season by location, result, league, month.
     The tab and season live in the address (?tab=games&season=2025-26), so they can be shared. -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import PlayerPhoto from '../components/PlayerPhoto.vue'
import TeamBadge from '../components/TeamBadge.vue'
import { getPlayer } from '../lib/api.js'
import {
  AVERAGE_COLUMNS, GAME_COLUMNS, bioFacts, gameRows, logSeasons, nextGameLine, seasonRows, splits, versusLine,
} from '../lib/player.js'
import { firstSeason, hasPreviews, leagueColumns } from '../lib/stats.js'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()

const TABS = [{ id: 'overview', label: 'Overview' }, { id: 'games', label: 'Games' }, { id: 'splits', label: 'Splits' }]
const tab = computed(() => (TABS.some((t) => t.id === route.query.tab) ? route.query.tab : 'overview'))
const season = computed(() => (typeof route.query.season === 'string' ? route.query.season : null))

const loading = ref(true)
const error = ref(null)
const page = ref(null)

let controller = null
watch([() => props.id, season], async ([id, wanted]) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  loading.value = !page.value || String(page.value.player.id) !== id  // a season change keeps the page shown
  error.value = null
  try {
    const result = await getPlayer(id, wanted, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    page.value = result.player ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

watch(() => page.value?.player.name, (name) => { document.title = name ? `${name} · GreenStats` : 'GreenStats' })

const facts = computed(() => (page.value ? bioFacts(page.value.bio) : []))
const seasons = computed(() => (page.value ? seasonRows(page.value) : []))
const games = computed(() => (page.value ? gameRows(page.value.games) : []))
const recent = computed(() => games.value.slice(0, 5))
const latest = computed(() => games.value[0] ?? null)
const seasonSplits = computed(() => (page.value ? splits(page.value.games) : []))
const seasonOptions = computed(() => (page.value ? logSeasons(page.value) : []))
const next = computed(() => page.value?.next_game ?? null)
const league = computed(() => page.value?.seasons[0]?.competition)
const nba = computed(() => league.value === 'nba')
const gameColumns = computed(() => leagueColumns(GAME_COLUMNS, league.value))
const averageColumns = computed(() => leagueColumns(AVERAGE_COLUMNS, league.value))
const previews = computed(() => hasPreviews(next.value?.competition))

function setQuery(change) {
  router.replace({ query: { ...route.query, ...change } })
}
function pickSeason(event) {
  const value = event.target.value
  setQuery({ season: value === seasonOptions.value[0] ? undefined : value })
}
function back() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'home' })
}
function openPreview(game) {
  if (!previews.value) return
  router.push({ name: 'preview', params: { league: game.competition, id: game.source_game_id } })
}
function openGame(id) {
  router.push({ name: 'game', params: { id } })
}
</script>

<template>
  <div class="player-page">
    <button type="button" class="back" @click="back"><AppIcon name="chevron" :size="16" class="left-icon" /> Back</button>
    <p v-if="loading" class="card note muted">Loading the player…</p>
    <p v-else-if="error" class="card note error">{{ error }}</p>
    <p v-else-if="!page" class="card note">No player with this id.</p>

    <template v-else>
      <header class="card head">
        <PlayerPhoto :player="page.player" :size="88" class="photo" />
        <div class="who">
          <h1>{{ page.player.name }}</h1>
          <p v-if="page.team" class="team">
            <TeamBadge :team="page.team" :size="22" />
            <RouterLink class="tlink" :to="{ name: 'team', params: { id: page.team.id } }">{{ page.team.name }}</RouterLink>
          </p>
          <dl v-if="facts.length" class="facts">
            <div v-for="f in facts" :key="f.label"><dt>{{ f.label }}</dt><dd>{{ f.value }}</dd></div>
          </dl>
          <p v-else class="muted small">No bio for him yet.</p>
        </div>
      </header>

      <nav class="tabs" aria-label="Player page">
        <button v-for="t in TABS" :key="t.id" type="button" :class="{ active: tab === t.id }"
                @click="setQuery({ tab: t.id === 'overview' ? undefined : t.id })">{{ t.label }}</button>
        <label v-if="tab !== 'overview' && seasonOptions.length > 1" class="season">
          Season
          <select :value="page.season" @change="pickSeason">
            <option v-for="s in seasonOptions" :key="s" :value="s">{{ s }}</option>
          </select>
        </label>
      </nav>

      <!-- Overview -->
      <template v-if="tab === 'overview'">
        <div class="cards">
          <section v-if="next" class="card mini" :class="{ link: previews }" :role="previews ? 'link' : undefined"
                   :tabindex="previews ? 0 : undefined" :title="previews ? 'Game preview' : undefined"
                   @click="openPreview(next)" @keydown.enter="openPreview(next)">
            <h2>Next game</h2>
            <p class="big">
              <TeamBadge :team="next.opponent" :size="26" />
              <span>{{ nextGameLine(next) }}</span>
            </p>
            <p class="muted small">{{ versusLine(next) ?? 'He has no loaded games against them yet.' }}</p>
          </section>
          <section v-if="latest" class="card mini link" role="link" tabindex="0"
                   @click="openGame(latest.id)" @keydown.enter="openGame(latest.id)">
            <h2>Latest game <span class="muted small">{{ latest.date }}</span></h2>
            <p class="big">
              <TeamBadge :team="latest.opponent" :size="26" />
              <span>{{ latest.at }} {{ latest.opponent.name }}</span>
              <span :class="latest.won ? 'win' : 'loss'">{{ latest.result }}</span>
            </p>
            <p class="line">
              <span><b>{{ latest.cells.points }}</b> PTS</span>
              <span><b>{{ latest.cells.total_rebounds }}</b> REB</span>
              <span><b>{{ latest.cells.assists }}</b> AST</span>
              <span><b>{{ latest.cells.fg }}</b> FG</span>
              <span><b>{{ latest.cells.minutes }}</b> MIN</span>
              <span><b>{{ nba ? latest.cells.efficiency : latest.cells.pir }}</b> {{ nba ? 'EFF' : 'PIR' }}</span>
            </p>
          </section>
        </div>

        <section v-if="recent.length" class="card table-card">
          <h2>Last {{ recent.length }} games</h2>
          <div class="scroll">
            <table>
              <thead><tr>
                <th class="left">DATE</th><th class="left">LG</th><th class="left">OPP</th><th class="left">RESULT</th>
                <th v-for="c in gameColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
              </tr></thead>
              <tbody>
                <tr v-for="g in recent" :key="g.id" class="clickable" @click="openGame(g.id)">
                  <td class="left">{{ g.date }}</td>
                  <td class="left"><span class="league" :title="g.leagueName">{{ g.league }}</span></td>
                  <td class="left opp">{{ g.at }} {{ g.opponent.name }}</td>
                  <td class="left" :class="g.won ? 'win' : 'loss'">{{ g.result }}</td>
                  <td v-for="c in gameColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ g.cells[c.key] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section v-if="seasons.length" class="card table-card">
          <h2>Averages by season <span class="muted small">{{ nba ? 'Regular season, playoffs apart. ' : '' }}Career: loaded seasons only ({{ firstSeason(league) }} on)</span></h2>
          <div class="scroll">
            <table>
              <thead><tr>
                <th class="left">SEASON</th><th class="left">LG</th><th class="left wide">TEAM</th>
                <th v-for="c in averageColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
              </tr></thead>
              <tbody>
                <tr v-for="r in seasons" :key="r.key" :class="{ career: r.career }">
                  <td class="left strong">{{ r.label }}</td>
                  <td class="left"><span class="league" :title="r.leagueName">{{ r.league }}</span></td>
                  <td class="left wide teams">{{ r.career ? '' : r.teams }}</td>
                  <td v-for="c in averageColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ r.cells[c.key] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
        <p v-else class="card note muted">No loaded games yet.</p>
      </template>

      <!-- Games -->
      <section v-else-if="tab === 'games'" class="card table-card">
        <h2>{{ page.season }} game log <span class="muted small">{{ games.length }} games, newest first</span></h2>
        <div class="scroll">
          <table>
            <thead><tr>
              <th class="left">DATE</th><th class="left">LG</th><th class="left">OPP</th><th class="left">RESULT</th>
              <th v-for="c in gameColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
            </tr></thead>
            <tbody>
              <tr v-for="g in games" :key="g.id" class="clickable" @click="openGame(g.id)">
                <td class="left">{{ g.date }}</td>
                <td class="left"><span class="league" :title="g.leagueName">{{ g.league }}</span></td>
                <td class="left opp">{{ g.at }} {{ g.opponent.name }}</td>
                <td class="left" :class="g.won ? 'win' : 'loss'">{{ g.result }}</td>
                <td v-for="c in gameColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ g.cells[c.key] }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- Splits -->
      <template v-else>
        <section v-for="group in seasonSplits" :key="group.title" class="card table-card">
          <h2>{{ group.title }} <span v-if="group.title === 'Overall'" class="muted small">{{ page.season }}</span></h2>
          <div class="scroll">
            <table>
              <thead><tr>
                <th class="left split">SPLIT</th>
                <th v-for="c in averageColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
              </tr></thead>
              <tbody>
                <tr v-for="r in group.rows" :key="r.label">
                  <td class="left strong split">{{ r.label }}</td>
                  <td v-for="c in averageColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ r.cells[c.key] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>

    </template>
  </div>
</template>

<style scoped>
.player-page { display: flex; flex-direction: column; gap: 16px; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.small { font-size: 13px; font-weight: 400; }

.head { display: flex; gap: 20px; align-items: flex-start; padding: 20px; }
.who { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
h1 { margin: 0; font-size: 26px; }
.team { margin: 0; display: flex; align-items: center; gap: 8px; font-weight: 500; }
.tlink { color: inherit; text-decoration: none; }
.tlink:hover, .tlink:focus-visible { color: var(--accent); text-decoration: underline; }
.facts { display: flex; flex-wrap: wrap; gap: 8px 22px; margin: 4px 0 0; }
.facts div { display: flex; flex-direction: column; }
.facts dt { font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted); }
.facts dd { margin: 0; font-weight: 500; }

.tabs { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.tabs button {
  padding: 7px 16px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); cursor: pointer; font-size: 14px;
}
.tabs button:hover { border-color: var(--accent); }
.tabs button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }
.season { margin-left: auto; display: flex; align-items: center; gap: 8px; font-size: 14px; color: var(--muted); }
.season select {
  padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--text);
}

.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
.mini { padding: 16px 18px; display: flex; flex-direction: column; gap: 8px; }
.mini h2 { margin: 0; font-size: 13px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted); }
.mini.link { cursor: pointer; }
.mini.link:hover, .mini.link:focus-visible { border-color: var(--accent); }
.big { margin: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 16px; font-weight: 600; }
.mini p.small { margin: 0; }
.line { margin: 0; display: flex; flex-wrap: wrap; gap: 6px 16px; color: var(--muted); font-size: 14px; }
.line b { color: var(--text); font-size: 18px; }

.table-card { padding: 14px 0 6px; overflow: hidden; }
.table-card h2 { font-size: 16px; margin: 0 16px 8px; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 8px 10px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
.left { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
tr.clickable { cursor: pointer; }
tr.clickable:hover td { background: var(--accent-soft); }
tr.career { background: var(--accent-soft); }
.strong { font-weight: 700; }
.opp { max-width: 220px; overflow: hidden; text-overflow: ellipsis; }
.teams { max-width: 220px; overflow: hidden; text-overflow: ellipsis; color: var(--muted); }
.split { min-width: 110px; }
.win { color: var(--win); }
.loss { color: var(--loss); }
.league { font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 6px; background: var(--accent-soft); }
tr.career .league { background: var(--surface); }

.back {
  align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; padding: 6px 12px 6px 8px;
  border: 1px solid var(--border); background: var(--surface); border-radius: 999px; cursor: pointer; font-size: 14px;
  color: var(--text);
}
.back:hover { border-color: var(--accent); }
.left-icon { transform: rotate(90deg); }

@media (max-width: 640px) {
  .wide { display: none; }
  .head { flex-direction: column; align-items: center; text-align: center; }
  .team, .facts { justify-content: center; }
  .season { margin-left: 0; }
}
</style>
