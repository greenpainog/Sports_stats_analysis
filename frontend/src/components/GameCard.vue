<!-- One game on the Scores page or a league page's strip (showDay adds the date). A played
     game opens its box score; any other game opens its preview. -->
<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { stripDay } from '../lib/league.js'
import { matchupText, scoreText, sideOrder } from '../lib/matchup.js'
import { hasPreviews } from '../lib/stats.js'
import { cardFooter, statusLabel, winner } from '../lib/scores.js'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({ game: { type: Object, required: true }, showDay: { type: Boolean, default: false } })

const won = computed(() => winner(props.game))
// Home team first in European leagues (lib/matchup.js).
const sides = computed(() => sideOrder(props.game.competition).map((side) => (
  { side, team: props.game[side], score: props.game[`${side}_score`] })))
const footer = computed(() => cardFooter(props.game))
const linked = computed(() => Boolean(props.game.game_id) || hasPreviews(props.game.competition))
const target = computed(() => (props.game.game_id
  ? { name: 'game', params: { id: props.game.game_id } }
  : { name: 'preview', params: { league: props.game.competition, id: props.game.source_game_id } }))
const label = computed(() => (props.game.game_id
  ? `Box score: ${scoreText(props.game.competition, props.game.home.name, props.game.home_score, props.game.away.name, props.game.away_score)}`
  : `Preview: ${matchupText(props.game.competition, props.game.home.name, props.game.away.name)}`))
</script>

<template>
  <component :is="linked ? RouterLink : 'div'" :to="linked ? target : undefined" class="game card" :class="[game.status, { link: linked }]"
             :aria-label="linked ? label : undefined">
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
