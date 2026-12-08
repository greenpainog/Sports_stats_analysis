<!-- One game on the Scores page or a league page's strip (showDay adds the date). A played
     game opens its box score; upcoming games are plain cards. -->
<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { stripDay } from '../lib/league.js'
import { cardFooter, statusLabel, winner } from '../lib/scores.js'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({ game: { type: Object, required: true }, showDay: { type: Boolean, default: false } })

const won = computed(() => winner(props.game))
const sides = computed(() => [
  { side: 'away', team: props.game.away, score: props.game.away_score },
  { side: 'home', team: props.game.home, score: props.game.home_score },
])
const footer = computed(() => cardFooter(props.game))
</script>

<template>
  <component
    :is="game.game_id ? RouterLink : 'article'" :to="game.game_id ? { name: 'game', params: { id: game.game_id } } : undefined"
    class="game card" :class="[game.status, { link: game.game_id }]"
    :aria-label="game.game_id ? `Box score: ${game.away.name} ${game.away_score}, ${game.home.name} ${game.home_score}` : undefined"
  >
    <div class="status">
      <span v-if="game.status === 'in_progress'" class="live-dot" />
      <span v-if="showDay" class="day">{{ stripDay(game) }} ·</span>
      {{ statusLabel(game) }}
    </div>
    <div v-for="s in sides" :key="s.side" class="team" :class="{ lost: won && won !== s.side, won: won === s.side }">
      <TeamBadge :team="s.team" :size="30" />
      <span class="name" :title="s.team.name">{{ s.team.name }}</span>
      <span v-if="s.side === 'home'" class="where">home</span>
      <span class="score">{{ s.score ?? '' }}</span>
    </div>
    <div v-if="footer" class="footer muted">{{ footer }}</div>
  </component>
</template>

<style scoped>
.game { padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; min-width: 0; color: inherit; text-decoration: none; }
.link { cursor: pointer; transition: border-color 0.15s; }
.link:hover { border-color: var(--accent); }
.status { font-size: 13px; font-weight: 600; color: var(--muted); display: flex; align-items: center; gap: 6px; }
.final .status { color: var(--text); }
.in_progress .status { color: var(--accent); }
.live-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }
.team { display: flex; align-items: center; gap: 10px; min-width: 0; }
.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.where { font-size: 11px; color: var(--muted); }
.score { min-width: 2.5ch; text-align: right; font-size: 18px; font-weight: 600; font-variant-numeric: tabular-nums; }
.won .name, .won .score { font-weight: 700; }
.lost .name, .lost .score { color: var(--muted); font-weight: 500; }
.footer { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; border-top: 1px solid var(--border); padding-top: 6px; margin-top: 2px; }
</style>
