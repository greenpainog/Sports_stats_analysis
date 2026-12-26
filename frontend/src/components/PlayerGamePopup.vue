<!-- A player's game, opened from a box score: his line (whole game or one quarter) and his
     field-goal attempts on a half court. Made shots are dots, misses are crosses. The name
     opens his player page. Greek league and NBA games have no play-by-play or shot spots, so they
     show the game line only. Closes with Esc, the × button or a click outside. -->
<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getPlayerGame } from '../lib/api.js'
import { venueWord } from '../lib/matchup.js'
import { formatDate } from '../lib/results.js'
import { COURT, lineCells, lineFor, periodOptions, shotCounts, shotsIn, threePointPath } from '../lib/shotchart.js'
import PlayerPhoto from './PlayerPhoto.vue'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({
  gameId: { type: [String, Number], required: true },
  player: { type: Object, required: true }, // { id, name, image } from the box score
})
const emit = defineEmits(['close'])

const loading = ref(true)
const error = ref(null)
const game = ref(null)
const period = ref('all')
const closeButton = ref(null)

let controller = null
watch(() => [props.gameId, props.player.id], async ([gameId, playerId]) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  error.value = null
  period.value = 'all'
  try {
    const result = await getPlayerGame(gameId, playerId, signal)
    if (signal.aborted) return
    error.value = result.error ?? null
    game.value = result.game ?? null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}, { immediate: true })

function onKey(event) {
  if (event.key === 'Escape') emit('close')
}
onMounted(() => {
  document.addEventListener('keydown', onKey)
  nextTick(() => closeButton.value?.focus())
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKey)
  controller?.abort()
})

const options = computed(() => periodOptions(game.value?.periods))
const cells = computed(() => (game.value ? lineCells(lineFor(game.value, period.value), period.value, game.value.competition) : []))
const shown = computed(() => (game.value ? shotsIn(game.value.shots, period.value) : []))
const counts = computed(() => shotCounts(shown.value))
const hasChart = computed(() => game.value && !['greek_league', 'nba'].includes(game.value.competition))
const result = computed(() => {
  const g = game.value
  if (!g || g.team_score == null) return null
  return { won: g.team_score > g.opponent_score, text: `${g.team_score > g.opponent_score ? 'W' : 'L'} ${g.team_score}-${g.opponent_score}` }
})

// SVG: the court is drawn in the shot list's cm, baseline at the top. Shown down to 9 m from
// the baseline, where nearly every shot is; the rare longer heave is pinned to the edge.
const VIEW_BOTTOM = 900 + COURT.baseline
const viewBox = `${-COURT.halfWidth} ${COURT.baseline} ${2 * COURT.halfWidth} ${VIEW_BOTTOM - COURT.baseline}`
const pinned = (s) => ({ x: Math.max(-735, Math.min(735, s.x)), y: Math.min(VIEW_BOTTOM - 15, s.y) })
const tip = (s) => `${s.made ? 'Made' : 'Missed'} ${s.value}-pointer, ${s.period <= 4 ? `Q${s.period}` : 'OT'}${s.clock ? ` ${s.clock} left` : ''}`
</script>

<template>
  <Teleport to="body">
  <div class="overlay" @click.self="emit('close')">
    <div class="popup card" role="dialog" aria-modal="true" :aria-label="`${player.name}'s game`">
      <button ref="closeButton" type="button" class="close" aria-label="Close" @click="emit('close')">×</button>

      <header class="head">
        <PlayerPhoto :player="game?.player ?? player" :size="52" />
        <div class="who">
          <RouterLink class="name" :to="{ name: 'player', params: { id: player.id } }" @click="emit('close')">
            {{ player.name }} <span class="arrow" aria-hidden="true">›</span>
          </RouterLink>
          <p v-if="game" class="game muted">
            <TeamBadge :team="game.team" :size="18" /> {{ venueWord(game.venue, game.competition) }}
            <TeamBadge :team="game.opponent" :size="18" /> {{ game.opponent.name }}
            <span v-if="result" :class="result.won ? 'win' : 'loss'">{{ result.text }}</span>
            · {{ formatDate(game.start_time) }}
          </p>
        </div>
      </header>

      <p v-if="loading" class="muted note">Loading…</p>
      <p v-else-if="error" class="note error">{{ error }}</p>
      <template v-else-if="game">
        <div v-if="options.length" class="periods" role="group" aria-label="Quarter">
          <button v-for="o in options" :key="o.id" type="button" :class="{ active: period === o.id }"
                  :aria-pressed="period === o.id" @click="period = o.id">{{ o.label }}</button>
        </div>

        <dl class="line">
          <div v-for="c in cells" :key="c.label" :class="{ strong: c.strong }"><dt>{{ c.label }}</dt><dd>{{ c.value }}</dd></div>
        </dl>

        <template v-if="hasChart">
          <svg class="court" :viewBox="viewBox" role="img"
               :aria-label="`Shot chart: ${counts.made} made, ${counts.missed} missed`">
            <g class="lines">
              <rect :x="-COURT.halfWidth" :y="COURT.baseline" :width="2 * COURT.halfWidth" :height="VIEW_BOTTOM - COURT.baseline" />
              <rect :x="-COURT.paint.halfWidth" :y="COURT.baseline" :width="2 * COURT.paint.halfWidth"
                    :height="COURT.paint.front - COURT.baseline" class="paint" />
              <circle cx="0" :cy="COURT.paint.front" :r="COURT.freeThrowCircle" />
              <path :d="threePointPath()" />
              <path :d="`M ${-COURT.restricted} 0 A ${COURT.restricted} ${COURT.restricted} 0 0 0 ${COURT.restricted} 0`" />
              <line :x1="-COURT.backboard.halfWidth" :y1="COURT.backboard.y" :x2="COURT.backboard.halfWidth" :y2="COURT.backboard.y" class="board" />
              <circle cx="0" cy="0" :r="COURT.rim" class="rim" />
            </g>
            <g v-for="(s, i) in shown" :key="i" :transform="`translate(${pinned(s).x} ${pinned(s).y})`">
              <title>{{ tip(s) }}</title>
              <circle v-if="s.made" r="22" class="made" />
              <path v-else d="M -18 -18 L 18 18 M -18 18 L 18 -18" class="missed" />
            </g>
          </svg>
          <p class="legend muted">
            <span><span class="dot" /> Made {{ counts.made }}</span>
            <span><span class="cross">✕</span> Missed {{ counts.missed }}</span>
            <span v-if="counts.threes">3P {{ counts.threesMade }}/{{ counts.threes }}</span>
            <span v-if="!shown.length">No field-goal attempts{{ period === 'all' ? '' : ' in this period' }}.</span>
          </p>
        </template>
        <p v-else class="muted note">No shot chart or quarters: {{ game.competition === 'nba' ? "the NBA's play-by-play and shot spots aren't loaded"
          : "the Greek league's data has no play-by-play or shot spots" }}.</p>
      </template>
    </div>
  </div>
  </Teleport>
</template>

<style scoped>
.overlay {
  position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center;
  padding: 16px; background: rgb(0 0 0 / 0.6);
}
.popup {
  position: relative; width: min(460px, 100%); max-height: calc(100vh - 32px); overflow-y: auto;
  padding: 18px 18px 14px; display: flex; flex-direction: column; gap: 12px;
}
.close {
  position: absolute; top: 8px; right: 10px; width: 32px; height: 32px; border-radius: 50%; border: 0;
  background: transparent; color: var(--muted); font-size: 22px; line-height: 1; cursor: pointer;
}
.close:hover, .close:focus-visible { background: var(--accent-soft); color: var(--text); }
.head { display: flex; align-items: center; gap: 12px; padding-right: 30px; }
.who { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.name { font-size: 19px; font-weight: 700; color: var(--text); }
.name:hover { color: var(--accent); }
.arrow { color: var(--accent); }
.game { margin: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 5px; font-size: 13px; }
.win { color: var(--win); font-weight: 600; }
.loss { color: var(--loss); font-weight: 600; }
.note { margin: 0; font-size: 14px; }
.error { color: var(--loss); }

.periods { display: flex; gap: 6px; flex-wrap: wrap; }
.periods button {
  padding: 5px 13px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface);
  color: var(--text); cursor: pointer; font-size: 13px;
}
.periods button:hover { border-color: var(--accent); }
.periods button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }

.line { display: grid; grid-template-columns: repeat(auto-fill, minmax(62px, 1fr)); gap: 6px; margin: 0; }
.line div { padding: 6px 4px; border-radius: 8px; background: var(--accent-soft); text-align: center; }
.line dt { font-size: 10px; font-weight: 700; letter-spacing: 0.04em; color: var(--muted); }
.line dd { margin: 2px 0 0; font-weight: 600; font-variant-numeric: tabular-nums; }
.line .strong dd { font-size: 18px; }

.court { width: 100%; height: auto; display: block; border-radius: 10px; background: var(--bg); }
.lines * { fill: none; stroke: var(--border); stroke-width: 6; }
.lines .paint { fill: var(--accent-soft); fill-opacity: 0.5; }
.lines .board { stroke: var(--muted); stroke-width: 8; }
.lines .rim { stroke: var(--loss); stroke-width: 5; }
.made { fill: var(--accent); stroke: var(--surface); stroke-width: 5; }
.missed { stroke: var(--loss); stroke-width: 8; stroke-linecap: round; fill: none; }
.legend { margin: 0; display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 13px; }
.legend > span { display: inline-flex; align-items: center; gap: 5px; }
.dot { width: 10px; height: 10px; border-radius: 50%; background: var(--accent); display: inline-block; }
.cross { color: var(--loss); font-weight: 700; }
</style>
