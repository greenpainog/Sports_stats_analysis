<!-- One game's preview (/preview/euroleague/E2026-160): the two teams side by side.
     Header: both teams with record, last 10 and streak; the tip-off (or final score) between.
     Preview tab: season leaders and team stats (the better number marked) on the left; the table
     with both teams marked, each team's last 5, the game's facts and the head-to-head on the right.
     Under the team stats, the injury report, per Basketnews: each team's players on the latest report
     (loaded from the injury script's saved file, ingestion/injury_report.py) with the report's status,
     position, round, comment and a "New" badge for a line's first 24 hours; players with no game here yet
     are listed by name. A button per team opens that team's table of the report in a small window
     (lib/injuries.js); the + next to it marks a player out and the × on a line takes him off, for this
     reader only (lib/myinjuries.js), and the projections count it.
     Lineups tab: both teams, one after the other: leaders and roster, with a Season / Career vs <opponent>
     switch for both, and each team's "Who steps up" without a player (components/StepUpCard.vue;
     ?without=<player id>&side=<home|away> picks him).
     History tab: every game each team played this season, in every league it plays in (a
     filter per league, the record in each), and the head-to-head below.
     Statistics tab: every team stat for both teams side by side, by group, with a Per game /
     Allowed switch (what each team does, or what its opponents do against it; lib/compare.js),
     and an All / Home / Away slider per team (which of its games count; components/TriToggle.vue).
     Advanced Stats tab: every advanced stat (ratings, four factors, style), with the same sliders.
     Projections tab: a Team projections / Player picks switch (?view=players). Team projections: the
     model's projected score next to a bookmaker's lines, with this week's picture for each team
     (components/ProjectionsTab.vue). Player picks: each player's projected line, where the stats lean
     against his season average, and a box for the bookmaker's line (components/PlayerPicks.vue).
     Each is loaded only when opened. Player projections live here only, not in the Lineups tables.
     Home team first, as on the game cards (European style; lib/matchup.js). The tab lives in the
     address (?tab=lineups, ?tab=history, ?tab=statistics, ?tab=advanced, ?tab=projections; the old
     ?tab=home, ?tab=away and ?tab=compare still work). -->
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import AddInjury from '../components/AddInjury.vue'
import AppIcon from '../components/AppIcon.vue'
import PlayerPhoto from '../components/PlayerPhoto.vue'
import PlayerPicks from '../components/PlayerPicks.vue'
import ProjectionsTab from '../components/ProjectionsTab.vue'
import StandingsTable from '../components/StandingsTable.vue'
import StepUpCard from '../components/StepUpCard.vue'
import TriToggle from '../components/TriToggle.vue'
import TeamBadge from '../components/TeamBadge.vue'
import VersusCard from '../components/VersusCard.vue'
import { getPreview } from '../lib/api.js'
import { REPORT_URLS, TEAM_PAGE_LEAGUES, popupFeatures, reportName, reportUrl, teamReportUrl } from '../lib/injuries.js'
import {
  INJURY_STATUS, gameInfo, headToHead, headerSide, injuryByPlayer, injuryRows, lastGameRows, leaderRows,
  previewRoster, reportOnlyRows, reportSource, seasonHistory, teamStatRows,
} from '../lib/preview.js'
import { change, changeParams, changesOf, undo, withChanges } from '../lib/myinjuries.js'
import { ROSTER_COLUMNS, roundText } from '../lib/team.js'
import { keepInView } from '../lib/anchor.js'
import { timeLabel } from '../lib/dates.js'
import { matchupText, sideOrder } from '../lib/matchup.js'
import { firstSeason, formatAverage, leagueColumns, leagueName } from '../lib/stats.js'
import { VENUES, advancedGroups, compareGroups, ranksApart, venueCaption } from '../lib/compare.js'

const props = defineProps({ league: { type: String, required: true }, id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()

const TABS = ['lineups', 'history', 'statistics', 'advanced', 'projections']
const OLD_TABS = { home: 'lineups', away: 'lineups', compare: 'statistics' } // addresses from before the rename
const tab = computed(() => {
  const asked = OLD_TABS[route.query.tab] ?? route.query.tab
  return TABS.includes(asked) ? asked : 'preview'
})
const mode = ref('season')  // the Lineups tab's switch: 'season' or 'versus'

const loading = ref(true)
const error = ref(null)
const preview = ref(null)

let controller = null
watch([() => props.league, () => props.id], async ([league, id]) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  error.value = null
  try {
    const result = await getPreview(league, id, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    preview.value = result.preview ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

// After the router's own title (it runs on every address change, the tab switch included).
watch([preview, () => route.query.tab], ([p]) => {
  document.title = p ? `${matchupText(p.competition, p.home.team.name, p.away.team.name)} · GreenStats` : 'GreenStats'
}, { flush: 'post' })

// The two sides in the order shown ('first' on the left): home first in European leagues.
const order = computed(() => sideOrder(preview.value?.competition))
const heads = computed(() => {
  const p = preview.value
  if (!p) return []
  return order.value.map((side, i) => {
    const other = side === 'home' ? 'away' : 'home'
    return { side, pos: i ? 'second' : 'first', ...headerSide(p[side]), score: p[`${side}_score`],
      lost: p[`${side}_score`] < p[`${other}_score`] }
  })
})
const info = computed(() => (preview.value ? gameInfo(preview.value) : []))
const leaders = computed(() => (preview.value ? leaderRows(preview.value) : []))
const stats = computed(() => (preview.value ? teamStatRows(preview.value) : []))
const compareView = ref('own') // the Statistics tab's switch: 'own' or 'allowed'
const venues = ref({ home: 'all', away: 'all' }) // each team's All / Home / Away switch
const compared = computed(() => (preview.value ? compareGroups(preview.value, compareView.value, venues.value) : []))
const advanced = computed(() => (preview.value ? advancedGroups(preview.value, venues.value) : []))
const shownGroups = computed(() => (tab.value === 'advanced' ? advanced.value : compared.value))
const venueSwitches = computed(() => (preview.value ? order.value.map((side) => ({ side, team: preview.value[side].team,
  caption: venueCaption(preview.value[side], venues.value[side]) })) : []))
// "As in this game": the home team's home games against the away team's away games.
const asThisGame = computed(() => venues.value.home === 'home' && venues.value.away === 'away')
function setVenue(side, value) {
  venues.value = { ...venues.value, [side]: value }
}
const last = computed(() => (preview.value ? order.value.map((side) => ({ side, team: preview.value[side].team,
  games: lastGameRows(preview.value[side]) })) : []))
// The History tab: each team's season in every league, with a league filter per team.
const historyLeague = ref({ home: 'all', away: 'all' })
const histories = computed(() => (preview.value ? order.value.map((side) => ({ side, team: preview.value[side].team,
  league: historyLeague.value[side], ...seasonHistory(preview.value[side], historyLeague.value[side]) })) : []))
function setHistoryLeague(side, value) {
  historyLeague.value = { ...historyLeague.value, [side]: value }
}
const meetings = computed(() => (preview.value ? headToHead(preview.value) : { rows: [], summary: '' }))
const both = computed(() => (preview.value ? order.value.map((side) => preview.value[side].team.id) : []))
const round = computed(() => (preview.value ? roundText(preview.value.phase, preview.value.round_number) : ''))
const kickoff = computed(() => {
  const p = preview.value
  if (!p) return ''
  if (p.status === 'final') return 'Final'
  return p.time_confirmed ? timeLabel(p.start_time) : 'Time TBA'
})
const day = computed(() => (preview.value ? new Date(preview.value.start_time).toLocaleDateString('en-GB', {
  weekday: 'short', day: 'numeric', month: 'short' }) : ''))

// The reader's own changes to the injury report, before the game only (a played one's lineups are known).
const mineOf = (side) => (preview.value && preview.value.status !== 'final'
  ? changesOf(preview.value.competition, preview.value[side].team.id) : [])
const teams = computed(() => (preview.value ? { home: withChanges(preview.value.home, mineOf('home')),
  away: withChanges(preview.value.away, mineOf('away')) } : {}))
const mine = computed(() => changeParams([...mineOf('home'), ...mineOf('away')]))
const canChange = computed(() => preview.value?.status !== 'final')
const markOut = (t, player) => change(preview.value.competition, t.team.id, player, true)
/** The × on a line: the reader's own addition goes, or the report's player comes off. */
function takeOff(t, row) {
  if (row.mine) undo(preview.value.competition, t.team.id, row.player.id)
  else change(preview.value.competition, t.team.id, row.player, false)
}
const putBack = (t, player) => undo(preview.value.competition, t.team.id, player.id)

// The Lineups tab: both teams in the order shown, each with the other (for "Career vs").
const LEADER_LABELS = { points: 'PPG', total_rebounds: 'RPG', assists: 'APG', pir: 'PIR', efficiency: 'EFF' }
const rosterColumns = computed(() => leagueColumns(ROSTER_COLUMNS, props.league))
const nba = computed(() => props.league === 'nba')
const phases = computed(() => (nba.value ? 'regular season' : 'all phases'))
const lineups = computed(() => (preview.value && tab.value === 'lineups' ? order.value.map((side) => {
  const team = teams.value[side]
  return {
    side, team, opponent: preview.value[side === 'home' ? 'away' : 'home'],
    roster: previewRoster(team, mode.value), marks: injuryByPlayer(team),
    leaders: team.leaders.map((l) => ({ ...l, label: LEADER_LABELS[l.stat], value: formatAverage(l.value) })),
  }
}) : []))

// The injury report: each team's players on the latest Basketnews report (per Basketnews).
const injuries = computed(() => (preview.value ? order.value.map((side) => ({ side, team: preview.value[side].team,
  full: teams.value[side], rows: injuryRows(teams.value[side]), takenOff: teams.value[side].taken_off ?? [], others: reportOnlyRows(preview.value[side]),
  source: reportSource(preview.value[side]),
  reportUrl: teamReportUrl(preview.value.competition, preview.value[side].team.name)
    ?? reportSource(preview.value[side])?.url })) : []))
const reportLink = computed(() => (preview.value ? reportUrl(preview.value.competition) : ''))
const hasReport = computed(() => Boolean(preview.value && REPORT_URLS[preview.value.competition]))
const onTeamPages = computed(() => Boolean(preview.value && TEAM_PAGE_LEAGUES.includes(preview.value.competition)))
const anyStored = computed(() => Boolean(preview.value) && order.value.some((side) => preview.value[side].injuries?.length
  || preview.value[side].report_only?.length))

/**
 * One team's part of the Basketnews report, in a small window (the same one for both buttons).
 * Without popups (or with a modifier key) the link opens as usual.
 */
function openReport(event, url) {
  if (event.ctrlKey || event.metaKey || event.shiftKey) return
  const popup = window.open(url, 'basketnews-injuries', popupFeatures(window))
  if (popup) {
    event.preventDefault()
    popup.opener = null // Basketnews's page gets no handle on ours
    popup.focus()
  }
}

function setTab(value) {
  router.replace({ query: { ...route.query, tab: value === 'preview' ? undefined : value, without: undefined,
    side: undefined, view: undefined, out: undefined }, hash: '' })
}
// "Who steps up" in the Lineups tab, starting with the address's player on his team's card.
const stepUpPlayer = computed(() => Number(route.query.without) || null)
const stepUpSide = computed(() => (['home', 'away'].includes(route.query.side) ? route.query.side
  : OLD_TABS[route.query.tab] === 'lineups' ? route.query.tab : null))
let stopKeeping = () => {}
// Opened at an address like ?tab=lineups&without=<id>&side=home#step-up-home: the card only exists once
// the preview has loaded, so scroll to it then; keepInView holds it there while the cards above it load.
watch(() => tab.value === 'lineups' && Boolean(preview.value), async (ready) => {
  const target = /^#step-up-(home|away)$/.test(route.hash) ? route.hash.slice(1) : null
  if (!ready || !target) return
  await nextTick()
  stopKeeping()
  stopKeeping = keepInView(document.getElementById(target))
}, { immediate: true })
onBeforeUnmount(() => stopKeeping())
// The Projections tab's switch: team projections or player picks.
const projectionView = computed(() => (route.query.view === 'players' ? 'players' : 'teams'))
function setProjectionView(value) {
  router.replace({ query: { ...route.query, view: value === 'players' ? 'players' : undefined } })
}
function back() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'scores' })
}
const teamLink = (team) => ({ name: 'team', params: { id: team.id }, query: { league: preview.value.competition } })
function openGame(id) {
  router.push({ name: 'game', params: { id } })
}
function openPlayer(id) {
  router.push({ name: 'player', params: { id } })
}
</script>

<template>
  <div class="preview-page">
    <button type="button" class="back" @click="back"><AppIcon name="chevron" :size="16" class="left-icon" /> Back</button>
    <p v-if="loading" class="card note muted">Loading the preview…</p>
    <p v-else-if="error" class="card note error">{{ error }}</p>
    <p v-else-if="!preview" class="card note">No {{ leagueName(league) }} game with this id.</p>

    <template v-else>
      <header class="card matchup">
        <div v-for="h in heads" :key="h.side" class="side" :class="h.pos">
          <TeamBadge :team="h.team" :size="64" />
          <div class="side-text">
            <RouterLink :to="teamLink(h.team)" class="team-name">{{ h.team.name }}</RouterLink>
            <span class="record">{{ h.record }}</span>
            <span class="muted small">{{ h.lastTen }}<template v-if="h.streak"> · <span :class="h.streak.startsWith('W') ? 'win' : 'loss'">{{ h.streak }}</span></template></span>
          </div>
          <span v-if="preview.status === 'final'" class="final-score" :class="{ lost: h.lost }">{{ h.score }}</span>
        </div>
        <div class="middle">
          <span class="kickoff">{{ kickoff }}</span>
          <span class="muted small">{{ day }}</span>
          <span class="muted small">{{ leagueName(preview.competition) }}<template v-if="round"> · {{ round }}</template></span>
          <RouterLink v-if="preview.game_id" :to="{ name: 'game', params: { id: preview.game_id } }" class="box-link small">Box score</RouterLink>
        </div>
      </header>

      <nav class="tabs" aria-label="Game preview">
        <button type="button" :class="{ active: tab === 'preview' }" @click="setTab('preview')">Preview</button>
        <button type="button" :class="{ active: tab === 'lineups' }" @click="setTab('lineups')">Lineups</button>
        <button type="button" :class="{ active: tab === 'history' }" @click="setTab('history')">History</button>
        <button type="button" :class="{ active: tab === 'statistics' }" @click="setTab('statistics')">Statistics</button>
        <button type="button" :class="{ active: tab === 'advanced' }" @click="setTab('advanced')">Advanced Stats</button>
        <button type="button" :class="{ active: tab === 'projections' }" @click="setTab('projections')">Projections</button>
      </nav>

      <!-- Preview -->
      <template v-if="tab === 'preview'">
        <div class="columns">
          <div class="column">
            <section v-if="leaders.length" class="card versus">
              <div class="versus-head">
                <span class="team-cell"><TeamBadge :team="preview[order[0]].team" :size="22" /></span>
                <h2>Season leaders</h2>
                <span class="team-cell right"><TeamBadge :team="preview[order[1]].team" :size="22" /></span>
              </div>
              <div v-for="r in leaders" :key="r.stat" class="leader-row">
                <template v-for="(side, i) in order" :key="side">
                  <div v-if="r[side]" class="leader" :class="i ? 'second' : 'first'" role="link" tabindex="0"
                       @click="openPlayer(r[side].player.id)" @keydown.enter="openPlayer(r[side].player.id)">
                    <PlayerPhoto :player="r[side].player" :size="36" />
                    <span class="leader-text">
                      <span class="value" :class="{ best: r.better === side }">{{ r[side].value }}</span>
                      <span class="muted small name">{{ r[side].player.name }}</span>
                    </span>
                  </div>
                  <div v-else class="leader" :class="i ? 'second' : 'first'"><span class="muted">–</span></div>
                  <span v-if="i === 0" class="stat-label">{{ r.label }}</span>
                </template>
              </div>
              <p class="foot muted small">Per game, at least half of the team's games played.</p>
            </section>

            <VersusCard v-if="stats.length" title="Team stats" :teams="[preview[order[0]].team, preview[order[1]].team]"
                        :keys="order" :groups="[{ rows: stats }]">
              <p class="foot muted small">Per game, {{ preview.season }}, {{ phases }}. Rank among {{ preview.team_count }} teams, 1st = best (pace: fastest).</p>
            </VersusCard>

            <section class="card injuries">
              <h2>Injury report <span class="muted small">per {{ reportName(preview.competition) }}</span></h2>
              <div class="injury-grid">
                <div v-for="t in injuries" :key="t.side" class="injury-col">
                  <p class="last-team"><TeamBadge :team="t.team" :size="20" /> <span>{{ t.team.name }}</span></p>
                  <div class="report-buttons">
                  <a v-if="t.reportUrl" :href="t.reportUrl" target="basketnews-injuries" rel="noopener" class="show-report"
                     @click="openReport($event, t.reportUrl)">Injury report <span aria-hidden="true">↗</span></a>
                  <AddInjury v-if="canChange" :team="t.full" @add="markOut(t, $event)" />
                  </div>
                  <template v-if="anyStored || t.rows.length">
                    <p v-if="!t.rows.length && !t.others.length" class="muted small">{{ t.takenOff.length ? 'Nobody left on it.' : 'Not on the report.' }}</p>
                    <ul v-else class="injury-list">
                      <li v-for="r in t.rows" :key="r.player.id">
                        <span class="injury-line">
                          <span class="status" :class="r.status">{{ r.label }}</span>
                          <span v-if="r.isNew" class="new-badge" title="New on the report in the last 24 hours">New</span>
                          <RouterLink :to="{ name: 'player', params: { id: r.player.id } }" class="plink">{{ r.player.name }}</RouterLink>
                          <span v-if="r.position" class="muted small">{{ r.position }}</span>
                          <span v-if="r.mine" class="muted small">added by you</span>
                          <button v-if="canChange" type="button" class="take-off" :aria-label="`Take ${r.player.name} off the report`"
                                  :title="r.mine ? 'Undo' : 'Take him off: he counts as playing'" @click="takeOff(t, r)"><AppIcon name="close" :size="14" /></button>
                        </span>
                        <span class="muted small">{{ r.usage }}<template v-if="r.round"> · {{ r.round }}</template></span>
                        <span v-if="r.note && r.note !== r.label" class="muted small report-line">{{ r.note }}</span>
                      </li>
                      <li v-for="r in t.others" :key="`report-${r.name}`">
                        <span class="injury-line">
                          <span class="status" :class="r.status">{{ r.label }}</span>
                          <span v-if="r.isNew" class="new-badge" title="New on the report in the last 24 hours">New</span>
                          <span>{{ r.name }}</span>
                          <span v-if="r.position" class="muted small">{{ r.position }}</span>
                        </span>
                        <span class="muted small">No games here yet<template v-if="r.round"> · {{ r.round }}</template></span>
                        <span v-if="r.note" class="muted small report-line">{{ r.note }}</span>
                      </li>
                    </ul>
                    <p v-if="t.takenOff.length" class="muted small updated">Taken off by you:
                      <template v-for="(x, i) in t.takenOff" :key="x.id">{{ i ? ', ' : '' }}{{ x.name }}
                        <button type="button" class="link-button" :aria-label="`Put ${x.name} back`" @click="putBack(t, x)">put back</button></template>
                    </p>
                    <p v-if="t.source" class="muted small updated">
                      <a :href="t.source.url" target="_blank" rel="noopener" class="source-link">{{ t.source.text }}</a>
                    </p>
                  </template>
                </div>
              </div>
              <p v-if="hasReport" class="muted small">Each button opens that team's part of Basketnews's report in a small window.</p>
              <p v-else-if="nba" class="muted small">{{ anyStored ? "The official status counts until that game starts; after it, ESPN's." : 'No report has been read yet.' }}</p>
              <p v-else-if="onTeamPages" class="muted small">{{ anyStored ? 'Each button opens the Basketnews page the team\'s list comes from.' : 'Basketnews lists no injured players for these teams.' }}</p>
              <p v-else class="muted small">Basketnews has no injury report for the {{ leagueName(preview.competition) }} that we know of.
                <a :href="reportLink" target="_blank" rel="noopener" class="source-link">Open Basketnews ↗</a></p>
            </section>
          </div>

          <div class="column">
            <StandingsTable v-for="g in preview.standings" :key="g.name ?? 'table'" :competition="preview.competition"
                            :teams="g.teams" :highlight="both"
                            :title="g.name ? `Group ${g.name}` : `${preview.season} ${leagueName(preview.competition)} standings`" />

            <section class="card last5">
              <h2>Last 5</h2>
              <div class="last-grid">
                <div v-for="t in last" :key="t.side" class="last-col">
                  <p class="last-team"><TeamBadge :team="t.team" :size="20" /> <span>{{ t.team.name }}</span></p>
                  <p v-if="!t.games.length" class="muted small">No games yet.</p>
                  <ol>
                    <li v-for="g in t.games" :key="g.id" role="link" tabindex="0" @click="openGame(g.id)" @keydown.enter="openGame(g.id)">
                      <span class="muted small date">{{ g.date }}</span>
                      <span class="game-line">
                        <span class="league small">{{ g.league }}</span>
                        <span :class="g.won ? 'win' : 'loss'">{{ g.result }}</span>
                        <span class="opp">{{ g.at }} <TeamBadge :team="g.opponent" :size="16" /> {{ g.opponent.name }}</span>
                      </span>
                    </li>
                  </ol>
                </div>
              </div>
            </section>

            <section class="card info">
              <h2>Game info</h2>
              <dl>
                <div v-for="r in info" :key="r.label"><dt>{{ r.label }}</dt><dd>{{ r.value }}</dd></div>
              </dl>
            </section>

            <section class="card h2h">
              <h2>Head-to-head</h2>
              <p class="summary">{{ meetings.summary }}</p>
              <ol v-if="meetings.rows.length">
                <li v-for="m in meetings.rows" :key="m.id" role="link" tabindex="0" @click="openGame(m.id)" @keydown.enter="openGame(m.id)">
                  <span class="muted small date">{{ m.date }}</span>
                  <span class="league small">{{ m.league }}</span>
                  <span class="h2h-text">{{ m.text }}</span>
                </li>
              </ol>
            </section>
          </div>
        </div>
      </template>

      <!-- History -->
      <template v-else-if="tab === 'history'">
        <p class="muted small history-note">Every game each team played in {{ preview.season }}, in every competition,
          newest first. Click a game for its box score.</p>
        <div class="history-grid">
          <section v-for="h in histories" :key="h.side" class="card history">
            <h2><TeamBadge :team="h.team" :size="24" /> <span>{{ h.team.name }}</span></h2>
            <div class="switch" role="group" :aria-label="`${h.team.name}: which competition`">
              <button type="button" :class="{ active: h.league === 'all' }" @click="setHistoryLeague(h.side, 'all')">
                All · {{ h.records.reduce((n, r) => n + r.wins, 0) }}-{{ h.records.reduce((n, r) => n + r.losses, 0) }}</button>
              <button v-for="r in h.records" :key="r.competition" type="button" :class="{ active: h.league === r.competition }"
                      @click="setHistoryLeague(h.side, r.competition)">{{ r.label }} · {{ r.wins }}-{{ r.losses }}</button>
            </div>
            <p v-if="!h.rows.length" class="muted small">No games yet.</p>
            <ol>
              <li v-for="g in h.rows" :key="g.id" role="link" tabindex="0" @click="openGame(g.id)" @keydown.enter="openGame(g.id)">
                <span class="muted small date">{{ g.date }}</span>
                <span class="league small">{{ g.league }}</span>
                <span :class="['result', g.won ? 'win' : 'loss']">{{ g.result }}</span>
                <span class="opp">{{ g.at }} <TeamBadge :team="g.opponent" :size="16" /> {{ g.opponent.name }}</span>
                <span class="muted small round">{{ g.round }}</span>
              </li>
            </ol>
          </section>
        </div>
        <section class="card h2h">
          <h2>Head-to-head</h2>
          <p class="summary">{{ meetings.summary }}</p>
          <ol v-if="meetings.rows.length">
            <li v-for="m in meetings.rows" :key="m.id" role="link" tabindex="0" @click="openGame(m.id)" @keydown.enter="openGame(m.id)">
              <span class="muted small date">{{ m.date }}</span>
              <span class="league small">{{ m.league }}</span>
              <span class="h2h-text">{{ m.text }}</span>
            </li>
          </ol>
        </section>
      </template>

      <!-- Statistics and Advanced Stats: the same All / Home / Away sliders, box-score or advanced stats -->
      <template v-else-if="tab === 'statistics' || tab === 'advanced'">
        <div class="compare-top">
          <p v-if="tab === 'advanced'" class="muted small">Every advanced stat, {{ preview.season }}, {{ phases }}, from
            the box scores: ratings are points per 100 possessions, the four factors are what wins games (shooting,
            turnovers, rebounding, free throws). Rank among {{ preview.team_count }} teams, 1st = best (pace,
            possessions and shot mix just describe a style). Green marks the better number.</p>
          <div v-else class="switch" role="group" aria-label="Stats">
            <button type="button" :class="{ active: compareView === 'own' }" @click="compareView = 'own'">Per game</button>
            <button type="button" :class="{ active: compareView === 'allowed' }" @click="compareView = 'allowed'">Allowed</button>
          </div>
          <p v-if="tab === 'statistics'" class="muted small">{{ compareView === 'own'
            ? `What each team does per game, ${preview.season}, ${phases}. Rank among ${preview.team_count} teams, 1st = best.`
            : `What opponents do against each team per game, ${preview.season}. 1st = allowed the least (forced the most turnovers and fouls, blocked the most shots).` }}
            Green marks the better number.</p>
        </div>
        <div class="venue-row">
          <div v-for="v in venueSwitches" :key="v.side" class="venue-team">
            <span class="venue-name"><TeamBadge :team="v.team" :size="20" /> <b>{{ v.team.name }}</b></span>
            <TriToggle :model-value="venues[v.side]" :options="VENUES" :label="`${v.team.name}: which games`"
                       @update:model-value="setVenue(v.side, $event)" />
            <span class="muted small caption">{{ v.caption }}</span>
          </div>
          <button type="button" class="as-game" :class="{ active: asThisGame }"
                  @click="venues = asThisGame ? { home: 'all', away: 'all' } : { home: 'home', away: 'away' }">
            {{ asThisGame ? 'Back to all games' : 'As in this game: home vs away' }}
          </button>
        </div>
        <p v-if="ranksApart(venues) && shownGroups.length" class="muted small apart">The two teams' ranks come from different
          lists: "at home" is among every team's home games, "away" among every team's away games, "overall" among all games.
          Teams usually do better at home, so a lower number away can rank higher.</p>
        <p v-if="!shownGroups.length" class="muted">No team stats for this season yet.</p>
        <div class="compare-grid">
          <VersusCard v-for="g in shownGroups" :key="g.title" :title="g.title"
                      :teams="[preview[order[0]].team, preview[order[1]].team]" :keys="order" :groups="[{ rows: g.rows }]" />
        </div>
      </template>

      <!-- Projections: team projections or player picks -->
      <template v-else-if="tab === 'projections'">
        <div class="switch" role="group" aria-label="Projections">
          <button type="button" :class="{ active: projectionView === 'teams' }" @click="setProjectionView('teams')">Team projections</button>
          <button type="button" :class="{ active: projectionView === 'players' }" @click="setProjectionView('players')">Player picks</button>
        </div>
        <ProjectionsTab v-if="projectionView === 'teams'" :league="league" :id="id" :order="order" :mine="mine" />
        <PlayerPicks v-else :league="league" :id="id" :order="order" :mine="mine" />
      </template>

      <!-- Lineups: both teams, one after the other -->
      <template v-else-if="tab === 'lineups'">
        <div class="switch" role="group" aria-label="Averages">
          <button type="button" :class="{ active: mode === 'season' }" @click="mode = 'season'">Season</button>
          <button type="button" :class="{ active: mode === 'versus' }" @click="mode = 'versus'">Career vs the opponent</button>
        </div>

        <div v-for="l in lineups" :key="l.side" class="lineup">
          <h2 class="lineup-head"><TeamBadge :team="l.team.team" :size="28" />
            <RouterLink :to="teamLink(l.team.team)" class="plink">{{ l.team.team.name }}</RouterLink></h2>

          <section v-if="l.leaders.length" class="card team-leaders">
            <h2>Team leaders <span class="small">{{ preview.season }}, per game</span></h2>
            <div class="leader-cards">
              <div v-for="x in l.leaders" :key="x.stat" class="leader-card" role="link" tabindex="0"
                   @click="openPlayer(x.player.id)" @keydown.enter="openPlayer(x.player.id)">
                <span class="big-label">{{ x.label }}</span>
                <span class="big-value">{{ x.value }}</span>
                <span class="big-name">{{ x.player.name }}</span>
                <PlayerPhoto :player="x.player" :size="84" />
              </div>
            </div>
          </section>

          <section class="card table-card">
            <h2 v-if="mode === 'season'">Roster <span class="muted small">{{ preview.season }} {{ leagueName(preview.competition) }}, averages for this team</span></h2>
            <h2 v-else>Career vs {{ l.opponent.team.name }} <span class="muted small">Every loaded game against them ({{ firstSeason(league) }} on), any club{{ nba ? '' : ', every league' }}</span></h2>
            <div class="scroll">
              <table>
                <thead><tr>
                  <th class="left">PLAYER</th><th class="left">#</th><th class="left wide">POS</th>
                  <th v-for="c in rosterColumns" :key="c.key" :title="mode === 'versus' && c.key === 'games' ? 'Games against them' : c.title"
                      :class="{ wide: c.wide }">{{ c.label }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="r in l.roster" :key="r.player.id" class="clickable" :class="{ never: r.never }" @click="openPlayer(r.player.id)">
                    <td class="left">
                      <span class="who-cell"><PlayerPhoto :player="r.player" :size="28" />
                        <RouterLink :to="{ name: 'player', params: { id: r.player.id } }" class="plink" @click.stop>{{ r.player.name }}</RouterLink>
                        <span v-if="l.marks.get(r.player.id)" class="status" :class="l.marks.get(r.player.id).status">{{ l.marks.get(r.player.id).label }}</span>
                      </span>
                    </td>
                    <td class="left muted">{{ r.jersey }}</td>
                    <td class="left wide muted">{{ r.position }}</td>
                    <td v-for="c in rosterColumns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ r.cells[c.key] }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-if="mode === 'versus' && l.roster.some((r) => r.never)" class="foot muted small">
              Greyed out: never played them in the loaded seasons.
            </p>
          </section>

          <div :id="`step-up-${l.side}`" class="step-up-anchor">
            <StepUpCard :key="l.team.team.id" :team="l.team" :initial="stepUpSide === l.side ? stepUpPlayer : null"
                        :status-labels="INJURY_STATUS" />
          </div>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
.preview-page { display: flex; flex-direction: column; gap: 16px; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.small { font-size: 13px; font-weight: 400; }
h2 { margin: 0; font-size: 15px; font-weight: 700; }

/* Header */
.matchup { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 16px; padding: 18px 20px; }
.side { display: flex; align-items: center; gap: 14px; min-width: 0; }
.side.first { grid-column: 1; }
.side.second { grid-column: 3; flex-direction: row-reverse; text-align: right; }
.middle { grid-column: 2; grid-row: 1; display: flex; flex-direction: column; align-items: center; gap: 2px; text-align: center; }
.side-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.team-name { font-size: 20px; font-weight: 700; color: inherit; text-decoration: none; }
.team-name:hover, .team-name:focus-visible { color: var(--accent); text-decoration: underline; }
.record { font-size: 16px; font-weight: 600; }
.kickoff { font-size: 20px; font-weight: 700; }
.final-score { font-size: 34px; font-weight: 700; font-variant-numeric: tabular-nums; margin-left: auto; }
.side.second .final-score { margin-left: 0; margin-right: auto; }
.final-score.lost { color: var(--muted); }
.box-link { color: var(--accent); }

.tabs { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.tabs button, .switch button {
  padding: 7px 16px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); cursor: pointer; font-size: 14px;
}
.tabs button:hover, .switch button:hover { border-color: var(--accent); }
.tabs button.active, .switch button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }

/* Preview tab */
.columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; }
.column { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.versus { padding: 12px 0 8px; }
.versus-head { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; padding: 0 16px 8px; }
.versus-head h2 { text-align: center; }
.team-cell.right { justify-self: end; }
.leader-row {
  display: grid; grid-template-columns: 1fr 130px 1fr; align-items: center; padding: 7px 16px; border-top: 1px solid var(--border);
}
.stat-label { text-align: center; font-size: 13px; color: var(--muted); }
.leader { display: flex; align-items: center; gap: 10px; min-width: 0; cursor: pointer; }
.leader.second { flex-direction: row-reverse; text-align: right; }
.leader-text { display: flex; flex-direction: column; min-width: 0; }
.leader.second .leader-text { align-items: flex-end; }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.leader:hover .name { color: var(--accent); }
.value {
  font-weight: 700; font-variant-numeric: tabular-nums; padding: 1px 8px; border-radius: 999px; align-self: flex-start;
}
.leader.second .value { align-self: flex-end; }
.value.best { background: var(--accent); color: var(--surface); }
.cell { display: flex; align-items: center; gap: 8px; font-size: 15px; }
.cell.second { justify-content: flex-end; }
.rank { color: var(--muted); min-width: 3ch; }
.cell.second .rank { text-align: right; }
.top { color: var(--win); font-weight: 600; }
.bottom { color: var(--loss); }
.foot { margin: 8px 16px 0; }

.last5, .h2h, .info { padding: 14px 16px; }
.last-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 10px; }
.last-col { min-width: 0; }
.last-team { margin: 0 0 6px; display: flex; align-items: center; gap: 6px; font-weight: 600; font-size: 14px; }
.last-team span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
ol { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.last-col li, .h2h li {
  display: flex; flex-direction: column; gap: 1px; padding: 6px 4px; border-top: 1px solid var(--border); cursor: pointer;
  min-width: 0;
}
.last-col li:hover, .h2h li:hover { background: var(--accent-soft); }
.game-line { display: flex; gap: 8px; font-size: 14px; min-width: 0; }
.game-line .win, .game-line .loss { font-weight: 600; flex: none; }
.opp { display: inline-flex; align-items: center; gap: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.summary { margin: 6px 0 8px; font-weight: 600; }
.h2h li { flex-direction: row; align-items: baseline; gap: 10px; }
.date { flex: none; min-width: 84px; }
.league { flex: none; font-weight: 600; padding: 0 6px; border-radius: 6px; background: var(--accent-soft); }
.h2h-text { font-size: 14px; }

/* History tab */
.history-note { margin: 0 0 12px; }
.history-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; margin-bottom: 16px; }
@media (max-width: 900px) { .history-grid { grid-template-columns: 1fr; } }
.history { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.history h2 { margin: 0; font-size: 17px; display: flex; align-items: center; gap: 8px; }
.history .switch button { font-size: 13px; padding: 4px 10px; }
.history li {
  display: flex; align-items: center; gap: 10px; padding: 7px 4px; border-top: 1px solid var(--border);
  cursor: pointer; min-width: 0; font-size: 14px;
}
.history li:hover { background: var(--accent-soft); }
.history .date { min-width: 76px; }
.history .result { flex: none; font-weight: 600; min-width: 64px; }
.history .opp { flex: 1; }
.history .round { flex: none; }
.info dl { margin: 8px 0 0; display: flex; flex-direction: column; }
.info dl div { display: flex; justify-content: space-between; gap: 16px; padding: 7px 0; border-top: 1px solid var(--border); }
.info dt { color: var(--muted); font-size: 14px; }
.info dd { margin: 0; font-weight: 600; text-align: right; }

/* Injury report */
.injuries { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.injuries > p { margin: 0; }
.show-report {
  font-size: 13px; display: inline-flex; align-items: center; gap: 5px; padding: 7px 11px; border-radius: 999px; white-space: nowrap;
  background: var(--accent); color: var(--surface); font-weight: 600; text-decoration: none;
}
.show-report:hover, .show-report:focus-visible { filter: brightness(1.08); }
.report-buttons { position: relative; display: flex; align-items: center; gap: 6px; margin-bottom: 8px; }
.injury-list li { position: relative; padding-right: 26px; }
.take-off { position: absolute; top: 4px; right: 0; display: grid; place-items: center; width: 24px; height: 24px; border: 0; border-radius: 50%; background: none; color: var(--muted); cursor: pointer; }
.take-off:hover, .take-off:focus-visible { background: var(--surface-2); color: var(--loss); }
.source-link { color: inherit; }
.source-link:hover { color: var(--accent); }
.injury-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.injury-col { min-width: 0; display: flex; flex-direction: column; }
.injury-list { list-style: none; margin: 0; padding: 0; }
.injury-list li { display: flex; flex-direction: column; gap: 1px; padding: 6px 0; border-top: 1px solid var(--border); min-width: 0; }
.injury-line { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; min-width: 0; }
.report-line { overflow-wrap: anywhere; }
.new-badge {
  flex: none; font-size: 10px; font-weight: 700; padding: 0 6px; border-radius: 999px; line-height: 16px;
  background: var(--accent); color: var(--surface); text-transform: uppercase; letter-spacing: 0.03em;
}
.updated { margin: 6px 0 0; }
.link-button { border: none; background: none; padding: 0; color: var(--accent); cursor: pointer; font: inherit; }
.link-button:hover { text-decoration: underline; }
.status {
  flex: none; font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 999px; border: 1px solid currentColor;
  text-transform: uppercase; letter-spacing: 0.03em; line-height: 18px;
}
.status.out { color: var(--loss); }
.status.doubtful { color: #c2410c; }
.status.questionable { color: #b45309; }
.status.probable, .status.available { color: var(--win); }
.status.listed { color: var(--muted); }

/* Compare tab */
.compare-top { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin-bottom: 12px; }
.compare-top p { margin: 0; flex: 1 1 320px; }
.apart { margin: 0 0 12px; }
.venue-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 24px; margin-bottom: 14px; }
.venue-team { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; }
.venue-team .caption { min-width: 92px; }
.venue-name { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; }
.as-game {
  margin-left: auto; padding: 6px 12px; border: 1px dashed var(--border); border-radius: 999px;
  background: none; color: inherit; font: inherit; font-size: 13px; cursor: pointer;
}
.as-game:hover, .as-game.active { border-color: var(--accent); color: var(--accent); }
.compare-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; }
@media (max-width: 900px) { .compare-grid { grid-template-columns: 1fr; } }

/* Lineups tab */
.lineup { display: flex; flex-direction: column; gap: 12px; }
.lineup + .lineup { margin-top: 12px; padding-top: 20px; border-top: 2px solid var(--border); }
.lineup-head { display: flex; align-items: center; gap: 10px; font-size: 18px; }
.step-up-anchor { scroll-margin-top: 16px; }
.team-leaders { padding: 14px 16px; background: var(--accent); color: var(--surface); border-color: var(--accent); }
.team-leaders h2 .small { opacity: 0.8; margin-left: 6px; }
.leader-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-top: 12px; }
.leader-card {
  display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 10px; border-radius: 12px;
  background: rgba(255, 255, 255, 0.1); cursor: pointer; text-align: center;
}
.leader-card:hover, .leader-card:focus-visible { background: rgba(255, 255, 255, 0.2); }
.big-label { font-size: 12px; font-weight: 600; letter-spacing: 0.05em; opacity: 0.85; }
.big-value { font-size: 26px; font-weight: 700; font-variant-numeric: tabular-nums; }
.big-name { font-size: 14px; font-weight: 600; margin-bottom: 6px; }
.switch { display: flex; flex-wrap: wrap; gap: 6px; }

.table-card { padding: 14px 0 6px; overflow: hidden; }
.table-card h2 { font-size: 16px; margin: 0 16px 8px; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.table-card .foot { margin: 6px 16px 4px; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 8px 10px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
.left { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
tr.clickable { cursor: pointer; }
tr.clickable:hover td { background: var(--accent-soft); }
tr.never td { color: var(--muted); }
.strong { font-weight: 700; }
.who-cell { display: inline-flex; align-items: center; gap: 8px; }
.plink { color: inherit; text-decoration: none; font-weight: 500; }
.plink:hover, .plink:focus-visible { color: var(--accent); text-decoration: underline; }
.win { color: var(--win); }
.loss { color: var(--loss); }

.back {
  align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; padding: 6px 12px 6px 8px;
  border: 1px solid var(--border); background: var(--surface); border-radius: 999px; cursor: pointer; font-size: 14px;
  color: var(--text);
}
.back:hover { border-color: var(--accent); }
.left-icon { transform: rotate(90deg); }

@media (max-width: 980px) {
  .columns { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  .wide { display: none; }
  .matchup { grid-template-columns: 1fr; }
  .side.second { grid-column: 1; flex-direction: row; text-align: left; order: 2; }
  .middle { grid-column: 1; grid-row: auto; order: 1; }
  .side.second .final-score { margin-left: auto; margin-right: 0; }
  .last-grid, .injury-grid { grid-template-columns: 1fr; }
}
</style>
