<!-- One played game's box score (/game/123): the final score, the score by quarter, then
     two tabs: Box score (a table per team with every player's line and the team totals) and
     Team stats (both teams' shooting, rebounding, ratings... side by side; lib/boxscore.js).
     The tab lives in the address (?tab=team). Home team first (the NBA: away team), as on the game cards. -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import PlayerGamePopup from '../components/PlayerGamePopup.vue'
import PlayerPhoto from '../components/PlayerPhoto.vue'
import TeamBadge from '../components/TeamBadge.vue'
import VersusCard from '../components/VersusCard.vue'
import { getBoxScore } from '../lib/api.js'
import { boxColumns, boxWinner, cell, didNotPlay, periodLabel, teamStatGroups } from '../lib/boxscore.js'
import { dayKey, dayLabel } from '../lib/dates.js'
import { sideOrder } from '../lib/matchup.js'
import { initials } from '../lib/scores.js'
import { leagueName } from '../lib/stats.js'
import { PHASE_NAMES } from '../lib/team.js'

const props = defineProps({ id: { type: String, required: true } })
const route = useRoute()
const router = useRouter()
const view = computed(() => (route.query.tab === 'team' ? 'team' : 'players'))
function setView(value) {
  router.replace({ query: { ...route.query, tab: value === 'team' ? 'team' : undefined } })
}

const picked = ref(null) // the player whose popup is open
const loading = ref(true)
const error = ref(null)
const box = ref(null)

let controller = null
watch(() => props.id, async (id) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  error.value = null
  box.value = null
  try {
    const result = await getBoxScore(id, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    box.value = result.box ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

// Home team first in European leagues (lib/matchup.js).
const sides = computed(() => (box.value
  ? sideOrder(box.value.competition).map((side) => ({ side, ...box.value[side] })) : []))
const won = computed(() => (box.value ? boxWinner(box.value) : null))
const columns = computed(() => (box.value ? boxColumns(box.value) : []))
const teamGroups = computed(() => (box.value ? teamStatGroups(box.value) : []))
const day = computed(() => (box.value ? dayKey(new Date(box.value.start_time)) : null))

const subtitle = computed(() => {
  const b = box.value
  if (!b) return ''
  const round = b.round_number ? `Round ${b.round_number}` : null
  return [leagueName(b.competition), b.season, b.phase === 'regular_season' ? null : PHASE_NAMES[b.phase], round, dayLabel(day.value, dayKey(new Date()))]
    .filter(Boolean).join(' · ')
})
const hadOvertime = computed(() => box.value?.periods.some((p) => p.period === 'ot'))

function back() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'scores', query: box.value ? { date: day.value } : {} })
}
// A team's name opens its page in this game's league and season.
const teamLink = (team) => ({ name: 'team', params: { id: team.id },
  query: { league: box.value.competition, season: box.value.season } })
</script>

<template>
  <div class="boxscore">
    <button type="button" class="back" @click="back"><AppIcon name="chevron" :size="16" class="left" /> Back</button>

    <p v-if="loading" class="card note muted">Loading the box score…</p>
    <p v-else-if="error" class="card note error">{{ error }}</p>
    <p v-else-if="!box" class="card note">No played game with this id.</p>

    <template v-else>
      <header class="card scoreboard">
        <p class="sub muted">{{ subtitle }}</p>
        <div class="result">
          <div v-for="s in sides" :key="s.side" class="side" :class="[s.side, { won: won === s.side, lost: won && won !== s.side }]">
            <TeamBadge :team="s.team" :size="40" />
            <RouterLink class="name tlink" :to="teamLink(s.team)">{{ s.team.name }}</RouterLink>
            <span class="where muted">{{ box.neutral_venue ? 'neutral' : s.side }}</span>
            <span class="score">{{ s.score }}</span>
          </div>
          <span class="final">Final{{ hadOvertime ? ' (OT)' : '' }}</span>
        </div>

        <table v-if="box.periods.length" class="quarters">
          <thead>
            <tr><th /><th v-for="p in box.periods" :key="p.period">{{ periodLabel(p.period) }}</th><th>T</th></tr>
          </thead>
          <tbody>
            <tr v-for="s in sides" :key="s.side">
              <td class="qteam">{{ initials(s.team.name) }}</td>
              <td v-for="p in box.periods" :key="p.period">{{ p[s.side] ?? '–' }}</td>
              <td class="strong">{{ s.score }}</td>
            </tr>
          </tbody>
        </table>
      </header>

      <nav class="tabs" aria-label="Game">
        <button type="button" :class="{ active: view === 'players' }" @click="setView('players')">Box score</button>
        <button type="button" :class="{ active: view === 'team' }" @click="setView('team')">Team stats</button>
      </nav>

      <template v-if="view === 'team'">
        <p v-if="!teamGroups.length" class="card note muted">This game has no team stats beyond the score.</p>
        <div class="team-grid">
          <VersusCard v-for="g in teamGroups" :key="g.title" :title="g.title" :teams="sides.map((s) => s.team)"
                      :keys="sides.map((s) => s.side)" :groups="[{ rows: g.rows }]" />
        </div>
      </template>

      <template v-else>
      <section v-for="s in sides" :key="s.side" class="card team">
        <h2>
          <TeamBadge :team="s.team" :size="26" />
          <RouterLink class="tlink" :to="teamLink(s.team)">{{ s.team.name }}</RouterLink>
          <span v-if="s.coach" class="coach muted">Coach: {{ s.coach }}</span>
        </h2>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th class="player">PLAYER</th>
                <th v-for="c in columns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in s.players" :key="p.player.id" :class="{ starter: p.started, dnp: didNotPlay(p, box.competition) }">
                <td class="player">
                  <span class="pcell">
                    <PlayerPhoto :player="p.player" :size="24" />
                    <button type="button" class="plink" @click="picked = p.player">{{ p.player.name }}</button><span v-if="p.started" class="tag" title="Starter">S</span>
                  </span>
                </td>
                <td v-if="didNotPlay(p, box.competition)" :colspan="columns.length" class="dnp-text muted">Did not play</td>
                <template v-else>
                  <td v-for="c in columns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">{{ cell(c, p.stats) }}</td>
                </template>
              </tr>
            </tbody>
            <tfoot>
              <tr>
                <td class="player">Team</td>
                <td v-for="c in columns" :key="c.key" :class="{ strong: c.strong, wide: c.wide }">
                  {{ c.key === 'minutes' || c.key === 'plus_minus' ? '' : cell(c, s.totals) }}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      </section>
      </template>

      <p v-if="box.referees.length" class="refs muted">Referees: {{ box.referees.join(', ') }}</p>
      <PlayerGamePopup v-if="picked" :game-id="id" :player="picked" @close="picked = null" />
    </template>
  </div>
</template>

<style scoped>
.boxscore { display: flex; flex-direction: column; gap: 16px; }
.back {
  align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; padding: 6px 12px 6px 8px;
  border: 1px solid var(--border); background: var(--surface); border-radius: 999px; cursor: pointer; font-size: 14px;
}
.back:hover { border-color: var(--accent); }
.left { transform: rotate(90deg); }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }

.scoreboard { padding: 16px 20px; display: flex; flex-direction: column; gap: 12px; }
.sub { margin: 0; font-size: 14px; }
.result { display: flex; flex-direction: column; gap: 8px; }
.side { display: flex; align-items: center; gap: 12px; }
.side .name { flex: 1; font-size: 20px; font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.where { font-size: 12px; }
.side .score { font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; min-width: 3ch; text-align: right; }
.side.won .score { color: var(--accent); }
.side.lost .name, .side.lost .score { color: var(--muted); }
.final { font-size: 13px; font-weight: 600; color: var(--muted); }

table { border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 7px 9px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
.quarters { align-self: flex-start; }
.quarters td, .quarters th { padding: 4px 10px; }
.qteam { text-align: left; font-weight: 600; }
.strong { font-weight: 700; }

.tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.tabs button {
  padding: 7px 16px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); cursor: pointer; font-size: 14px;
}
.tabs button:hover { border-color: var(--accent); }
.tabs button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }
.team-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; }
@media (max-width: 900px) { .team-grid { grid-template-columns: 1fr; } }
.team { padding: 14px 0 6px; overflow: hidden; }
.tlink { color: inherit; text-decoration: none; }
.tlink:hover, .tlink:focus-visible { color: var(--accent); text-decoration: underline; }
.team h2 { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 17px; margin: 0 16px 8px; }
.coach { font-size: 13px; font-weight: 400; }
.scroll { overflow-x: auto; }
.team table { width: 100%; }
tbody tr, tfoot tr { border-top: 1px solid var(--border); }
tfoot td { font-weight: 600; }
.player { text-align: left; position: sticky; left: 0; background: var(--surface); min-width: 150px; }
.pcell { display: inline-flex; align-items: center; gap: 8px; }
.plink { padding: 0; border: 0; background: none; color: inherit; font: inherit; cursor: pointer; text-align: left; }
.plink:hover, .plink:focus-visible { color: var(--accent); text-decoration: underline; }
.tag {
  margin-left: -2px; padding: 0 4px; border-radius: 4px; font-size: 10px; font-weight: 700;
  color: var(--accent); background: var(--accent-soft);
}
.dnp-text { text-align: left; font-style: italic; }
.refs { margin: 0 4px; font-size: 13px; }
@media (max-width: 640px) {
  .wide { display: none; }
  .side .name { font-size: 16px; }
  .side .score { font-size: 24px; }
}
</style>
