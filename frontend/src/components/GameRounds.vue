<!-- A league season's games by round, for the Match history and Schedule tabs: a few rounds at a
     time, with a team filter. `latest` puts the last round first. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { byDay, gameRounds, gameTeams } from '../lib/league.js'
import GameCard from './GameCard.vue'

const props = defineProps({
  games: { type: Array, required: true }, // from GET /games
  latest: { type: Boolean, default: false },
})

const ROUNDS = 4 // shown at first, and added by each "Show more"

const team = ref('') // a team id, or '' for every team
const shown = ref(ROUNDS)
const teams = computed(() => gameTeams(props.games))
const picked = computed(() => (team.value === '' ? props.games
  : props.games.filter((g) => g.home.id === team.value || g.away.id === team.value)))
const rounds = computed(() => gameRounds(picked.value, { latest: props.latest }))
// One team has a game or two a round: show its whole season at once.
const visible = computed(() => (team.value === '' ? rounds.value.slice(0, shown.value) : rounds.value))
const left = computed(() => rounds.value.length - visible.value.length)

watch(() => props.games, () => {
  shown.value = ROUNDS
  if (!teams.value.some((t) => t.id === team.value)) team.value = ''
})
</script>

<template>
  <div class="rounds">
    <div class="bar">
      <span class="muted">{{ picked.length }} {{ picked.length === 1 ? 'game' : 'games' }}</span>
      <label class="muted">
        Team
        <select v-model="team">
          <option value="">All teams</option>
          <option v-for="t in teams" :key="t.id" :value="t.id">{{ t.name }}</option>
        </select>
      </label>
    </div>
    <section v-for="r in visible" :key="r.key" class="round">
      <h3>{{ r.title }} <span class="muted">{{ r.days }}</span></h3>
      <div class="games">
        <GameCard v-for="g in r.games" :key="g.source_game_id" :game="g" show-day />
      </div>
    </section>
    <button v-if="left > 0" type="button" class="more" @click="shown += ROUNDS">
      Show {{ latest ? 'earlier' : 'later' }} {{ byDay(games) ? 'days' : 'rounds' }} ({{ left }} more)
    </button>
  </div>
</template>

<style scoped>
.rounds { display: flex; flex-direction: column; gap: 20px; }
.bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-size: 14px; }
.bar label { display: flex; align-items: center; gap: 8px; min-width: 0; }
select {
  border: 1px solid var(--border); border-radius: 10px; background: var(--surface); color: var(--text);
  font: inherit; padding: 6px 10px; min-width: 0; max-width: 220px;
}
.round { display: flex; flex-direction: column; gap: 10px; }
h3 { font-size: 16px; }
h3 .muted { font-size: 13px; font-weight: 400; margin-left: 6px; }
.games { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.more {
  align-self: center; border: 1px solid var(--border); border-radius: 999px; background: var(--surface);
  padding: 8px 18px; cursor: pointer; font-size: 14px;
}
.more:hover { border-color: var(--accent); }
@media (max-width: 640px) { .games { grid-template-columns: 1fr; } }
</style>
