<!-- "Who steps up": one team's players with and without a teammate (GET /teams/{id}/without/{player_id}).
     The player is picked from a list: the injury report's players first, then the roster. Two tables:
     the games he missed (per game, box scores, every league) and the minutes he sat in the games he
     played (per 40 minutes on the floor, play-by-play: Euroleague and EuroCup only). Each cell shows the
     number without him and the change from with him; hovering shows both. Filters: season (those he
     played for the team) and league. lib/stepup.js builds the rows and sentences. -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import PlayerPhoto from './PlayerPhoto.vue'
import { getWithoutPlayer } from '../lib/api.js'
import {
  STEP_UP_COLUMNS, absentChoices, absentSummary, defaultAbsent, leagueChoices, stepUpRows, teamSummary,
} from '../lib/stepup.js'

const props = defineProps({
  team: { type: Object, required: true }, // a preview side: { team, players, injuries }
  initial: { type: Number, default: null }, // a player to start with (the injury report's link)
  statusLabels: { type: Object, default: () => ({}) },
})

const choices = computed(() => absentChoices(props.team, props.statusLabels))
const selected = ref(props.initial ?? defaultAbsent(props.team))
const season = ref(null) // null: his latest season with the team
const league = ref('all')
// The page gives each team its own card (a new one per team), so only the injury report's link changes this.
watch(() => props.initial, (id) => { if (id) selected.value = id })
watch(selected, () => {
  season.value = null
  league.value = 'all'
})

const loading = ref(false)
const error = ref(null)
const data = ref(null)
let controller = null
watch([() => props.team.team.id, selected, season, league], async ([teamId, playerId, s, l]) => {
  controller?.abort()
  data.value = null
  error.value = null
  if (!playerId) return
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  try {
    const result = await getWithoutPlayer(teamId, playerId, { season: s, competition: l }, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    data.value = result.data ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

const views = computed(() => {
  const d = data.value
  if (!d) return []
  return [
    { kind: 'missed', title: 'Games he missed', view: d.missed,
      caption: `${d.missed.games} game${d.missed.games === 1 ? '' : 's'}, per game, from the box scores`,
      team: teamSummary(d.missed, 'missed', d.team.name), rows: stepUpRows(d.missed, 'missed'), gamesLabel: 'GP' },
    { kind: 'on_floor', title: 'Minutes he sat', view: d.on_floor,
      caption: d.on_floor.games
        ? `in his ${d.on_floor.games} game${d.on_floor.games === 1 ? '' : 's'} with play-by-play, per 40 minutes on the floor`
        : 'in the games he played, per 40 minutes on the floor',
      team: teamSummary(d.on_floor, 'on_floor', d.team.name), rows: stepUpRows(d.on_floor, 'on_floor'), gamesLabel: 'G' },
  ]
})
const leagues = computed(() => leagueChoices(data.value))
</script>

<template>
  <section class="card step-up">
    <div class="head">
      <h2>Who steps up</h2>
      <label class="pick">
        <span class="muted small">without</span>
        <select v-model.number="selected" aria-label="The player who is out">
          <option :value="null" disabled>Pick a player</option>
          <option v-for="c in choices" :key="c.id" :value="c.id">{{ c.name }}{{ c.label ? ` · ${c.label}` : '' }}</option>
        </select>
      </label>
    </div>

    <p v-if="!selected" class="muted small">
      Pick a player to see each teammate's minutes, shots and stats with him and without him.
    </p>
    <p v-else-if="loading" class="muted small">Loading…</p>
    <p v-else-if="error" class="error small">{{ error }}</p>
    <template v-else-if="data">
      <div class="filters">
        <div v-if="data.seasons.length > 1" class="switch" role="group" aria-label="Season">
          <button v-for="s in data.seasons" :key="s" type="button" :class="{ active: s === data.season }"
                  @click="season = s">{{ s }}</button>
        </div>
        <div v-if="data.leagues.length > 1" class="switch" role="group" aria-label="Which league's games count">
          <button v-for="l in leagues" :key="l.id" type="button" :class="{ active: l.id === data.competition }"
                  @click="league = l.id">{{ l.label }}</button>
        </div>
      </div>
      <p class="absent small">{{ absentSummary(data) }}</p>

      <div v-for="v in views" :key="v.kind" class="part">
        <h3>{{ v.title }} <span class="muted small">{{ v.caption }}</span></h3>
        <p v-if="v.team" class="muted small">{{ v.team }}</p>
        <p v-if="v.view.note" class="muted small">{{ v.view.note }}</p>
        <div v-if="v.rows.length" class="scroll">
          <table>
            <thead><tr>
              <th class="left">PLAYER</th>
              <th :title="v.kind === 'missed' ? 'Games without him' : 'Games with time on the floor while he sat'">{{ v.gamesLabel }}</th>
              <th v-for="c in STEP_UP_COLUMNS" :key="c.key" :title="v.kind === 'on_floor' && c.key === 'minutes'
                ? 'Minutes on the floor with him on the bench, in all' : c.title">{{ c.label }}</th>
            </tr></thead>
            <tbody>
              <tr v-for="r in v.rows" :key="r.player.id" :class="{ small: r.small }">
                <td class="left">
                  <span class="who-cell"><PlayerPhoto :player="r.player" :size="24" />
                    <RouterLink :to="{ name: 'player', params: { id: r.player.id } }" class="plink">{{ r.player.name }}</RouterLink>
                    <span v-if="r.small" class="flag" title="Fewer than 3 games, or under 40 minutes, with him or without him">Small sample</span>
                  </span>
                </td>
                <td :title="r.gamesTitle">{{ r.games }}</td>
                <td v-for="c in STEP_UP_COLUMNS" :key="c.key" :title="r.cells[c.key].title" :class="{ strong: c.strong }">
                  <span class="cell">
                    <span>{{ r.cells[c.key].text }}</span>
                    <span v-if="r.cells[c.key].change" class="change" :class="{ up: r.cells[c.key].up, down: r.cells[c.key].down }">{{ r.cells[c.key].change }}</span>
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <p class="foot muted small">
        Each number is without him; under it, the change from with him (hover a cell for both). Most extra shots first.
        Small sample: fewer than 3 games, or under 40 minutes, with him or without him. A missed game is only a game he didn't
        play: it doesn't say why.
      </p>
    </template>
  </section>
</template>

<style scoped>
.step-up { padding: 14px 0 8px; display: flex; flex-direction: column; gap: 8px; }
.step-up > p, .filters, .part > p, .part > h3 { margin-left: 16px; margin-right: 16px; }
.head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; padding: 0 16px; }
h2 { margin: 0; font-size: 16px; font-weight: 700; }
h3 { margin: 8px 0 2px; font-size: 14px; font-weight: 700; display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
.small { font-size: 13px; font-weight: 400; }
p { margin: 0; }
.error { color: var(--loss); }
.pick { display: inline-flex; align-items: center; gap: 8px; }
select {
  padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); font: inherit; font-size: 14px; max-width: 280px;
}
.filters { display: flex; flex-wrap: wrap; gap: 8px 18px; }
.switch { display: flex; flex-wrap: wrap; gap: 6px; }
.switch button {
  padding: 5px 12px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); cursor: pointer; font-size: 13px;
}
.switch button:hover { border-color: var(--accent); }
.switch button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }
.absent { font-weight: 600; }
.part { display: flex; flex-direction: column; gap: 4px; }
.scroll { overflow-x: auto; margin-top: 4px; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 6px 9px; text-align: right; white-space: nowrap; vertical-align: top; }
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
.left { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
tr.small td { color: var(--muted); }
.strong { font-weight: 700; }
.cell { display: inline-flex; flex-direction: column; align-items: flex-end; line-height: 1.2; }
.change { font-size: 11px; font-weight: 600; color: var(--muted); }
.change.up { color: var(--accent); }
.who-cell { display: inline-flex; align-items: center; gap: 8px; }
.plink { color: inherit; text-decoration: none; font-weight: 500; }
.plink:hover, .plink:focus-visible { color: var(--accent); text-decoration: underline; }
.flag {
  padding: 1px 6px; border-radius: 6px; font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: 0.03em; color: var(--warn); background: var(--warn-soft);
}
.foot { margin: 4px 16px 0; }
</style>
