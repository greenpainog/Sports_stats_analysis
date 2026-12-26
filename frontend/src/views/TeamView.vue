<!-- One team's page (/team/2): a header with its logo, record and place, a league switch for
     clubs in two leagues, then six tabs.
     Overview: next and latest game, last 5 results, key stats with league ranks, the standings.
     Stats: per-game stats with ranks (1st = best) and what opponents did. Schedule: played and
     upcoming games (an upcoming game opens its preview). Roster: everyone who played, with bio and averages. Splits: the season by
     location, result, margin, phase and month. History: each loaded season.
     The league, season and tab live in the address (?league=greek_league&season=2025-26&tab=stats). -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import PlayerPhoto from '../components/PlayerPhoto.vue'
import StandingsTable from '../components/StandingsTable.vue'
import TeamBadge from '../components/TeamBadge.vue'
import { getTeam } from '../lib/api.js'
import {
  GAME_COLUMNS, ROSTER_COLUMNS, SPLIT_COLUMNS, gameRows, historyRows, keyStats, leagueTabs, placeLine, rosterRows,
  splits, statTables, upcomingRows,
} from '../lib/team.js'
import { groupTitle } from '../lib/league.js'
import { firstSeason, hasPreviews, leagueColumns, leagueName } from '../lib/stats.js'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()

const TABS = [
  { id: 'overview', label: 'Overview' }, { id: 'stats', label: 'Stats' }, { id: 'schedule', label: 'Schedule' },
  { id: 'roster', label: 'Roster' }, { id: 'splits', label: 'Splits' }, { id: 'history', label: 'History' },
]
const tab = computed(() => (TABS.some((t) => t.id === route.query.tab) ? route.query.tab : 'overview'))
const league = computed(() => (typeof route.query.league === 'string' ? route.query.league : null))
const season = computed(() => (typeof route.query.season === 'string' ? route.query.season : null))

const loading = ref(true)
const error = ref(null)
const page = ref(null)

let controller = null
watch([() => props.id, league, season], async ([id, wantedLeague, wantedSeason]) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  loading.value = !page.value || String(page.value.team.id) !== id  // a league or season change keeps the page shown
  error.value = null
  try {
    const result = await getTeam(id, wantedLeague, wantedSeason, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    page.value = result.team ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

watch(() => page.value?.team.name, (name) => { document.title = name ? `${name} · GreenStats` : 'GreenStats' })

const leagues = computed(() => (page.value ? leagueTabs(page.value) : []))
const place = computed(() => (page.value ? placeLine(page.value) : null))
const played = computed(() => (page.value ? gameRows(page.value.games, page.value.competition) : []))
const upcoming = computed(() => (page.value ? upcomingRows(page.value.upcoming, page.value.competition) : []))
const latest = computed(() => played.value[0] ?? null)
const next = computed(() => upcoming.value[0] ?? null)
const recent = computed(() => played.value.slice(0, 5))
const cards = computed(() => (page.value ? keyStats(page.value) : []))
const tables = computed(() => (page.value ? statTables(page.value) : { box: [], advanced: [] }))
const roster = computed(() => (page.value ? rosterRows(page.value.players) : []))
const seasonSplits = computed(() => (page.value ? splits(page.value.games) : []))
const history = computed(() => (page.value ? historyRows(page.value.history, page.value.competition) : []))
// The NBA counts averages and records over the regular season, has no rounds and no PIR.
const nba = computed(() => page.value?.competition === 'nba')
const gameColumns = computed(() => leagueColumns(GAME_COLUMNS, page.value?.competition))
const rosterColumns = computed(() => leagueColumns(ROSTER_COLUMNS, page.value?.competition))
const previews = computed(() => hasPreviews(page.value?.competition))
const record = computed(() => page.value?.record)
const latestSeason = computed(() => page.value?.seasons[0] ?? null)

function setQuery(change) {
  router.replace({ query: { ...route.query, ...change } })
}
function pickLeague(id) {
  // Another league has its own seasons: start from its latest.
  setQuery({ league: id, season: undefined })
}
function pickSeason(value) {
  setQuery({ season: value === latestSeason.value ? undefined : value })
}
function openSeason(value) {
  // From the history tab: that season's overview, in one address change.
  setQuery({ season: value === latestSeason.value ? undefined : value, tab: undefined })
}
function back() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'home' })
}
function openGame(id) {
  router.push({ name: 'game', params: { id } })
}
function openPreview(sourceId) {
  if (!previews.value) return
  router.push({ name: 'preview', params: { league: page.value.competition, id: sourceId } })
}
function openPlayer(id) {
  router.push({ name: 'player', params: { id } })
}
</script>

<template>
  <div class="team-page">
    <button type="button" class="back" @click="back"><AppIcon name="chevron" :size="16" class="left-icon" /> Back</button>
    <p v-if="loading" class="card note muted">Loading the team…</p>
    <p v-else-if="error" class="card note error">{{ error }}</p>
    <p v-else-if="!page" class="card note">No team with this id.</p>

    <template v-else>
      <header class="card head">
        <TeamBadge :team="page.team" :size="88" />
        <div class="who">
          <h1>{{ page.team.name }}</h1>
          <p class="sub muted">
            {{ leagueName(page.competition) }}<template v-if="page.season"> · {{ page.season }}</template>
          </p>
          <dl v-if="page.season && record" class="facts">
            <div><dt>Record</dt><dd>{{ record.wins }}-{{ record.losses }}</dd></div>
            <div v-if="place"><dt>Place</dt><dd>{{ place }}</dd></div>
            <div><dt>Home</dt><dd>{{ record.home_wins }}-{{ record.home_losses }}</dd></div>
            <div><dt>Away</dt><dd>{{ record.away_wins }}-{{ record.away_losses }}</dd></div>
            <div v-if="page.standing?.streak"><dt>Streak</dt>
              <dd :class="page.standing.streak.startsWith('W') ? 'win' : 'loss'">{{ page.standing.streak }}</dd></div>
          </dl>
        </div>
        <div v-if="leagues.length > 1" class="leagues" role="group" aria-label="League">
          <button v-for="l in leagues" :key="l.id" type="button" :class="{ active: l.id === page.competition }"
                  :title="`${l.name}: ${l.games} games`" @click="pickLeague(l.id)">{{ l.short }}</button>
        </div>
      </header>

      <p v-if="!page.season" class="card note muted">
        No {{ leagueName(page.competition) }} games for this team.
      </p>

      <template v-else>
        <nav class="tabs" aria-label="Team page">
          <button v-for="t in TABS" :key="t.id" type="button" :class="{ active: tab === t.id }"
                  @click="setQuery({ tab: t.id === 'overview' ? undefined : t.id })">{{ t.label }}</button>
          <label v-if="tab !== 'history' && page.seasons.length > 1" class="season">
            Season
            <select :value="page.season" @change="pickSeason($event.target.value)">
              <option v-for="s in page.seasons" :key="s" :value="s">{{ s }}</option>
            </select>
          </label>
        </nav>

        <!-- Overview -->
        <template v-if="tab === 'overview'">
          <div class="cards">
            <section v-if="next" class="card mini" :class="{ link: previews }" :role="previews ? 'link' : undefined"
                     :tabindex="previews ? 0 : undefined" :title="previews ? 'Game preview' : undefined"
                     @click="openPreview(next.sourceId)" @keydown.enter="openPreview(next.sourceId)">
              <h2>Next game <span class="muted small">{{ next.round }}</span></h2>
              <p class="big">
                <TeamBadge :team="next.opponent" :size="26" />
                <span>{{ next.at }} {{ next.opponent.name }}</span>
              </p>
              <p class="muted small">{{ next.when }}<template v-if="next.arena"> · {{ next.arena }}</template></p>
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
                <span><b>{{ latest.cells.total_rebounds }}</b> REB</span>
                <span><b>{{ latest.cells.assists }}</b> AST</span>
                <span><b>{{ latest.cells.turnovers }}</b> TOV</span>
                <span><b>{{ latest.cells.fg3 }}</b> 3P</span>
              </p>
            </section>
          </div>

          <section v-if="recent.length" class="card form-card">
            <h2>Last {{ recent.length }} games</h2>
            <ol class="form">
              <li v-for="g in recent" :key="g.id" role="link" tabindex="0" :title="`${g.date} · ${g.round}`"
                  @click="openGame(g.id)" @keydown.enter="openGame(g.id)">
                <span class="dot" :class="g.won ? 'w' : 'l'">{{ g.won ? 'W' : 'L' }}</span>
                <TeamBadge :team="g.opponent" :size="22" />
                <span class="form-text">
                  <span class="opp-name">{{ g.at }} {{ g.opponent.name }}</span>
                  <span class="muted small">{{ g.result.slice(2) }} · {{ g.date }}</span>
                </span>
              </li>
            </ol>
          </section>

          <section v-if="cards.length" class="card ranks">
            <h2>Per game <span class="muted small">Rank among {{ page.team_count }} {{ leagueName(page.competition) }} teams, 1st = best</span></h2>
            <div class="rank-grid">
              <div v-for="c in cards" :key="c.stat" class="rank-cell">
                <span class="rank-label">{{ c.label }}</span>
                <span class="rank-value">{{ c.value }}</span>
                <span class="rank-place" :class="c.tone">{{ c.rank }}</span>
              </div>
            </div>
          </section>

          <StandingsTable v-if="page.standings" :competition="page.competition" :teams="page.standings.teams"
                          :season="page.season === latestSeason ? null : page.season"
                          :highlight="page.team.id"
                          :title="groupTitle(page.competition, page.standings.name) || `${leagueName(page.competition)} standings`" />
        </template>

        <!-- Stats -->
        <template v-else-if="tab === 'stats'">
          <p v-if="!tables.box.length" class="card note muted">No stats for this season yet.</p>
          <section v-if="tables.box.length" class="card table-card">
            <h2>Per game <span class="muted small">{{ page.season }}, {{ nba ? 'regular season' : 'all phases' }} · rank among {{ page.team_count }} teams, 1st = best</span></h2>
            <div class="scroll">
              <table>
                <thead><tr>
                  <th class="left">STAT</th><th>TEAM</th><th>RANK</th>
                  <th title="What opponents did against this team">OPPONENTS</th><th title="1st = allowed the least (or forced the most turnovers and fouls)">RANK</th>
                </tr></thead>
                <tbody>
                  <tr v-for="r in tables.box" :key="r.stat">
                    <td class="left"><b>{{ r.label }}</b> <span class="muted small wide">{{ r.name }}</span></td>
                    <td class="strong">{{ r.value }}</td><td :class="r.tone">{{ r.rank }}</td>
                    <td>{{ r.opponent }}</td><td :class="r.opponentTone">{{ r.opponentRank }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
          <section v-if="tables.advanced.length" class="card table-card">
            <h2>Advanced <span class="muted small">Ratings are points per 100 possessions</span></h2>
            <div class="scroll">
              <table>
                <thead><tr><th class="left">STAT</th><th>TEAM</th><th>RANK</th></tr></thead>
                <tbody>
                  <tr v-for="r in tables.advanced" :key="r.stat">
                    <td class="left"><b>{{ r.label }}</b> <span class="muted small wide">{{ r.name }}</span></td>
                    <td class="strong">{{ r.value }}</td>
                    <td :class="r.tone">{{ r.rank }}<span v-if="r.note" class="muted small"> ({{ r.note }})</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <!-- Schedule -->
        <template v-else-if="tab === 'schedule'">
          <section v-if="upcoming.length" class="card table-card">
            <h2>Upcoming <span class="muted small">{{ upcoming.length }} games</span></h2>
            <div class="scroll">
              <table>
                <thead><tr><th class="left">WHEN</th><th class="left">{{ nba ? 'PHASE' : 'ROUND' }}</th><th class="left">OPP</th><th class="left wide">ARENA</th></tr></thead>
                <tbody>
                  <tr v-for="u in upcoming" :key="u.key" :class="{ clickable: previews }" :title="previews ? 'Game preview' : undefined" @click="openPreview(u.sourceId)">
                    <td class="left">{{ u.when }}</td>
                    <td class="left muted">{{ u.round }}</td>
                    <td class="left"><span class="opp"><TeamBadge :team="u.opponent" :size="20" />{{ u.at }} {{ u.opponent.name }}</span></td>
                    <td class="left wide muted">{{ u.arena ?? '' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
          <section class="card table-card">
            <h2>Results <span class="muted small">{{ played.length }} games, newest first</span></h2>
            <div class="scroll">
              <table>
                <thead><tr>
                  <th class="left">DATE</th><th class="left">{{ nba ? 'PHASE' : 'ROUND' }}</th><th class="left">OPP</th><th class="left">RESULT</th>
                  <th :title="nba ? 'Record after this game, playoffs apart' : 'Record after this game'">W-L</th>
                  <th v-for="c in gameColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="g in played" :key="g.id" class="clickable" @click="openGame(g.id)">
                    <td class="left">{{ g.date }}</td>
                    <td class="left muted">{{ g.round }}</td>
                    <td class="left"><span class="opp"><TeamBadge :team="g.opponent" :size="20" />{{ g.at }} {{ g.opponent.name }}</span></td>
                    <td class="left" :class="g.won ? 'win' : 'loss'">{{ g.result }}</td>
                    <td class="muted">{{ g.record }}</td>
                    <td v-for="c in gameColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ g.cells[c.key] }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <!-- Roster -->
        <section v-else-if="tab === 'roster'" class="card table-card">
          <h2>Roster <span class="muted small">Everyone who played in {{ page.season }}, averages for this team{{ nba ? ' in the regular season' : '' }}</span></h2>
          <div class="scroll">
            <table>
              <thead><tr>
                <th class="left">PLAYER</th><th class="left">#</th><th class="left wide">POS</th><th class="wide">HT</th>
                <th class="wide">AGE</th>
                <th v-for="c in rosterColumns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
              </tr></thead>
              <tbody>
                <tr v-for="r in roster" :key="r.player.id" class="clickable" @click="openPlayer(r.player.id)">
                  <td class="left">
                    <span class="who-cell"><PlayerPhoto :player="r.player" :size="28" />
                      <RouterLink :to="{ name: 'player', params: { id: r.player.id } }" class="plink" @click.stop>{{ r.player.name }}</RouterLink>
                    </span>
                  </td>
                  <td class="left muted">{{ r.jersey }}</td>
                  <td class="left wide muted">{{ r.position }}</td>
                  <td class="wide muted">{{ r.height }}</td>
                  <td class="wide muted">{{ r.age }}</td>
                  <td v-for="c in rosterColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ r.cells[c.key] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Splits -->
        <template v-else-if="tab === 'splits'">
          <section v-for="group in seasonSplits" :key="group.title" class="card table-card">
            <h2>{{ group.title }} <span v-if="group.title === 'Overall'" class="muted small">{{ page.season }}, all phases</span></h2>
            <div class="scroll">
              <table>
                <thead><tr>
                  <th class="left split">SPLIT</th>
                  <th v-for="c in SPLIT_COLUMNS" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="r in group.rows" :key="r.label">
                    <td class="left strong split">{{ r.label }}</td>
                    <td v-for="c in SPLIT_COLUMNS" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ r.cells[c.key] }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <!-- History -->
        <section v-else class="card table-card">
          <h2>{{ leagueName(page.competition) }} seasons <span class="muted small">Loaded seasons only ({{ firstSeason(page.competition) }} on)</span></h2>
          <div class="scroll">
            <table>
              <thead><tr>
                <th class="left">SEASON</th><th :title="nba ? 'Regular season' : 'Every phase'">W-L</th>
                <th class="wide" :title="nba ? 'Play-in and playoffs' : 'Regular season'">{{ nba ? 'POST' : 'REG' }}</th>
                <th class="left" title="Regular-season place">PLACE</th><th class="left">REACHED</th>
                <th class="wide" title="Points per game">PTS</th><th class="wide" title="Points allowed per game">OPP</th>
                <th title="Average margin">+/-</th>
              </tr></thead>
              <tbody>
                <tr v-for="h in history" :key="h.season" class="clickable" :class="{ current: h.season === page.season }"
                    @click="openSeason(h.season)">
                  <td class="left strong">{{ h.season }}</td>
                  <td class="strong">{{ h.record }}</td>
                  <td class="wide">{{ h.regular }}</td>
                  <td class="left">{{ h.place }}</td>
                  <td class="left"><span class="phase" :class="{ ff: h.finalFour }">{{ h.furthest }}</span></td>
                  <td class="wide">{{ h.points }}</td>
                  <td class="wide">{{ h.allowed }}</td>
                  <td>{{ h.margin }}</td>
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
.team-page { display: flex; flex-direction: column; gap: 16px; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.small { font-size: 13px; font-weight: 400; }

.head { display: flex; gap: 20px; align-items: flex-start; padding: 20px; }
.who { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; }
h1 { margin: 0; font-size: 26px; }
.sub { margin: 0; font-weight: 500; }
.facts { display: flex; flex-wrap: wrap; gap: 8px 22px; margin: 6px 0 0; }
.facts div { display: flex; flex-direction: column; }
.facts dt { font-size: 11px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted); }
.facts dd { margin: 0; font-weight: 600; font-size: 17px; }
.leagues { display: flex; gap: 4px; padding: 3px; border: 1px solid var(--border); border-radius: 999px; }
.leagues button {
  padding: 5px 12px; border: 0; border-radius: 999px; background: none; color: var(--text); cursor: pointer;
  font-size: 13px; font-weight: 600;
}
.leagues button.active { background: var(--accent); color: var(--surface); }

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
.mini h2, .form-card h2, .ranks h2 {
  margin: 0; font-size: 13px; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted);
}
.mini.link { cursor: pointer; }
.mini.link:hover, .mini.link:focus-visible { border-color: var(--accent); }
.big { margin: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 16px; font-weight: 600; }
.mini p.small { margin: 0; }
.line { margin: 0; display: flex; flex-wrap: wrap; gap: 6px 16px; color: var(--muted); font-size: 14px; }
.line b { color: var(--text); font-size: 18px; }

.form-card { padding: 16px 18px; }
.form { list-style: none; margin: 10px 0 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px; }
.form li {
  display: flex; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 10px;
  cursor: pointer; min-width: 0;
}
.form li:hover, .form li:focus-visible { border-color: var(--accent); }
.form-text { display: flex; flex-direction: column; min-width: 0; }
.opp-name { font-weight: 500; font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dot {
  flex: none; display: grid; place-items: center; width: 22px; height: 22px; border-radius: 5px;
  font-size: 11px; font-weight: 700; color: #fff;
}
.dot.w { background: var(--win); }
.dot.l { background: var(--loss); }

.ranks { padding: 16px 18px; }
.ranks h2 { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.ranks h2 .small { text-transform: none; letter-spacing: 0; }
.rank-grid { margin-top: 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; }
.rank-cell {
  display: flex; flex-direction: column; gap: 2px; padding: 10px 12px; border-radius: 10px; background: var(--accent-soft);
}
.rank-label { font-size: 12px; color: var(--muted); }
.rank-value { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; }
.rank-place { font-size: 13px; font-weight: 600; }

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
tr.current td { background: var(--accent-soft); }
.strong { font-weight: 700; }
.opp { display: inline-flex; align-items: center; gap: 8px; max-width: 240px; overflow: hidden; text-overflow: ellipsis; }
.who-cell { display: inline-flex; align-items: center; gap: 8px; }
.plink { color: inherit; text-decoration: none; font-weight: 500; }
.plink:hover, .plink:focus-visible { color: var(--accent); text-decoration: underline; }
.split { min-width: 120px; }
.win { color: var(--win); }
.loss { color: var(--loss); }
.top { color: var(--win); font-weight: 600; }
.bottom { color: var(--loss); }
.phase { font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 6px; background: var(--accent-soft); }
.phase.ff { background: var(--accent); color: var(--surface); }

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
  .facts { justify-content: center; }
  .season { margin-left: 0; }
}
</style>
