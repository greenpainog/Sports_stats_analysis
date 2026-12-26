<!-- Scores: one day's games, played and upcoming, for one league or all of them.
     The day and league live in the address (/scores?date=2026-12-05&league=euroleague),
     so the back button and links work. Games are fetched a month at a time (GET /games)
     and kept, so moving between days of a loaded month needs no request. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import CalendarPopup from '../components/CalendarPopup.vue'
import GameCard from '../components/GameCard.vue'
import { getGames } from '../lib/api.js'
import { addMonths, dayKey, dayLabel, groupByDay, isDayKey, monthKey, monthRange, nearestDay } from '../lib/dates.js'
import { byLeague } from '../lib/scores.js'
import { shownLeagues } from '../lib/session.js'
import { LEAGUES, leagueName } from '../lib/stats.js'

const SEARCH_MONTHS = 6 // how far the ‹ › arrows look for the next game day

const route = useRoute()
const router = useRouter()
const today = dayKey(new Date())

const league = computed(() => (LEAGUES.some((l) => l.id === route.query.league) ? route.query.league : 'all'))
const selected = computed(() => (isDayKey(route.query.date) ? route.query.date : today))

function go(changes) {
  const query = { ...route.query, ...changes }
  if (query.league === 'all') delete query.league
  if (query.date === today) delete query.date
  router.replace({ query })
}

// --- games, a month at a time ---------------------------------------------------------
const months = reactive({}) // 'YYYY-MM' -> { promise, games, error }

function loadMonth(month) {
  if (!months[month]) {
    const entry = (months[month] = { games: null, error: null, promise: null })
    const { start, end } = monthRange(month)
    entry.promise = getGames(start, end).then((result) => {
      if (result.error) {
        entry.error = result.error
        delete months[month] // try again next time
        lastError.value = result.error
      } else {
        months[month].games = result.games
      }
    })
  }
  return months[month].promise
}
const lastError = ref(null)

const shown = (games) => (league.value === 'all' ? games : games.filter((g) => g.competition === league.value))
const loadedGames = computed(() => Object.values(months).flatMap((m) => m.games ?? []))
const days = computed(() => groupByDay(shown(loadedGames.value)))
const gameDays = computed(() => new Set(Object.keys(days.value)))

const monthLoaded = computed(() => Boolean(months[monthKey(selected.value)]?.games))
const dayGames = computed(() => days.value[selected.value] ?? [])
const groups = computed(() => (league.value === 'all' ? byLeague(dayGames.value) : [{ league: null, games: dayGames.value }]))

watch(() => monthKey(selected.value), (month) => {
  lastError.value = null
  loadMonth(month)
}, { immediate: true })

// --- ‹ › : the previous / next day with games, loading months as needed ----------------
const stepping = ref(false)
const nothingFound = ref(null) // -1 or 1 when that direction has no games within SEARCH_MONTHS

async function step(direction) {
  stepping.value = true
  nothingFound.value = null
  try {
    let month = monthKey(selected.value)
    for (let i = 0; i <= SEARCH_MONTHS; i++) {
      await loadMonth(month)
      if (lastError.value) return
      const inMonth = [...gameDays.value].filter((d) => monthKey(d) === month)
      const found = nearestDay(inMonth, selected.value, direction)
      if (found) return go({ date: found })
      month = addMonths(month, direction)
    }
    nothingFound.value = direction
  } finally {
    stepping.value = false
  }
}
watch([selected, league], () => { nothingFound.value = null })

// --- calendar ---------------------------------------------------------------------------
const calendarOpen = ref(false)
const calendarMonth = ref(null)
const calendarLoading = computed(() => calendarMonth.value && !months[calendarMonth.value]?.games)
function onCalendarMonth(month) {
  calendarMonth.value = month
  // The months around it too: their greyed days at the grid's edges get dots as well.
  for (const m of [month, addMonths(month, -1), addMonths(month, 1)]) loadMonth(m)
}
function pick(day) {
  calendarOpen.value = false
  go({ date: day })
}

const emptyText = computed(() => {
  const what = league.value === 'all' ? 'No games' : `No ${leagueName(league.value)} games`
  const label = dayLabel(selected.value, today)
  return `${what} ${/^(Today|Yesterday|Tomorrow)$/.test(label) ? label.toLowerCase() : `on ${label}`}.`
})
</script>

<template>
  <div class="scores">
    <header class="banner"><h1>Scores</h1></header>

    <div class="toolbar">
      <nav class="tabs" aria-label="League">
        <button type="button" :class="{ active: league === 'all' }" @click="go({ league: 'all' })">All</button>
        <button
          v-for="l in shownLeagues" :key="l.id" type="button" :class="{ active: league === l.id }"
          @click="go({ league: l.id })"
        >{{ l.name }}</button>
      </nav>

      <div class="datenav">
        <button type="button" class="arrow" aria-label="Previous game day" :disabled="stepping" @click="step(-1)">
          <AppIcon name="chevron" :size="18" class="left" />
        </button>
        <button type="button" class="day" title="Back to today" @click="go({ date: today })">
          {{ dayLabel(selected, today) }}
        </button>
        <button type="button" class="arrow" aria-label="Next game day" :disabled="stepping" @click="step(1)">
          <AppIcon name="chevron" :size="18" class="right" />
        </button>
        <div class="calendar-wrap">
          <button
            type="button" class="arrow" aria-label="Open the calendar" :aria-expanded="calendarOpen"
            data-calendar-toggle @click="calendarOpen = !calendarOpen"
          >
            <AppIcon name="calendar" :size="18" />
          </button>
          <CalendarPopup
            v-if="calendarOpen" :selected="selected" :today="today" :game-days="gameDays"
            :loading="calendarLoading" @select="pick" @month="onCalendarMonth" @close="calendarOpen = false"
          />
        </div>
      </div>
    </div>

    <section v-if="lastError" class="card note error">{{ lastError }}</section>
    <section v-else-if="!monthLoaded" class="card note muted">Loading games…</section>
    <template v-else>
      <section v-if="dayGames.length === 0" class="card note">
        <p>{{ emptyText }}</p>
        <p class="muted">Use ‹ › to jump to the previous or next day with games, or pick a day in the calendar.</p>
      </section>
      <section v-for="group in groups" :key="group.league?.id ?? 'one'" class="group">
        <h2 v-if="group.league">{{ group.league.name }}</h2>
        <div class="games">
          <GameCard v-for="g in group.games" :key="g.competition + g.source_game_id" :game="g" />
        </div>
      </section>
    </template>
    <p v-if="nothingFound" class="muted hint">
      No {{ league === 'all' ? '' : leagueName(league) + ' ' }}games in the
      {{ nothingFound > 0 ? 'next' : 'previous' }} {{ SEARCH_MONTHS }} months.
    </p>
  </div>
</template>

<style scoped>
.scores { display: flex; flex-direction: column; gap: 18px; }
.banner {
  padding: 26px 24px;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.tabs button {
  border: 1px solid var(--border); background: var(--surface); border-radius: 999px;
  padding: 6px 14px; cursor: pointer; font-size: 14px;
}
.tabs button:hover { border-color: var(--accent); }
.tabs button.active { background: var(--accent); border-color: var(--accent); color: var(--surface); font-weight: 600; }
.datenav { display: flex; align-items: center; gap: 4px; }
.arrow, .day {
  display: grid; place-items: center; height: 34px; border: 1px solid var(--border);
  background: var(--surface); border-radius: 10px; cursor: pointer;
}
.arrow { width: 34px; }
.arrow:disabled { opacity: 0.5; cursor: progress; }
.day { padding: 0 14px; min-width: 120px; font-weight: 600; }
.arrow:hover:not(:disabled), .day:hover { border-color: var(--accent); }
.left { transform: rotate(90deg); }
.right { transform: rotate(-90deg); }
.calendar-wrap { position: relative; margin-left: 6px; }
.note { padding: 18px; }
.note p { margin: 0; }
.note p + p { margin-top: 6px; font-size: 14px; }
.error { color: var(--loss); }
.group h2 { font-size: 16px; margin-bottom: 10px; }
.games { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.hint { margin: 0; font-size: 14px; }
@media (max-width: 640px) {
  .games { grid-template-columns: 1fr; }
  .toolbar { flex-direction: column; align-items: stretch; }
  .datenav { justify-content: space-between; }
  .day { flex: 1; }
}
</style>
