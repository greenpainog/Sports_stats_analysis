<!-- One stat's best single games of the season: e.g. the top 5 scorers, each with the game. -->
<script setup>
import { computed } from 'vue'
import { gameDay, performanceLine } from '../lib/league.js'
import { formatNumber, hasPages } from '../lib/stats.js'
import PlayerPhoto from './PlayerPhoto.vue'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({
  title: { type: String, required: true },
  stat: { type: String, required: true },
  lines: { type: Array, required: true },
  competition: { type: String, required: true },
  season: { type: String, default: null }, // an older season: the names open the player's page on it
})

const rows = computed(() => props.lines.map((line) => ({ line, ...performanceLine(line, props.stat, props.competition) })))
const linked = computed(() => hasPages(props.competition))
</script>

<template>
  <section class="card perf">
    <h3>{{ title }}</h3>
    <p v-if="rows.length === 0" class="muted empty">No games yet.</p>
    <ol>
      <li v-for="(r, i) in rows" :key="`${r.line.game_id}-${r.line.player.id}`">
        <span class="rank">{{ i + 1 }}</span>
        <PlayerPhoto :player="r.line.player" :size="34" />
        <div class="who">
          <span class="player">
            <TeamBadge :team="r.line.team" :size="18" pill :title="r.line.team.name" />
            <RouterLink v-if="linked" class="pname" :to="{ name: 'player', params: { id: r.line.player.id }, query: { season: season ?? undefined } }">{{ r.line.player.name }}</RouterLink>
            <span v-else class="pname">{{ r.line.player.name }}</span>
          </span>
          <span class="game muted" :title="`${r.line.team.name} ${r.matchup}, ${r.result}`">
            <RouterLink v-if="linked" class="day" title="Box score" :to="{ name: 'game', params: { id: r.line.game_id } }">{{ gameDay(r.line) }}</RouterLink><template v-else>{{ gameDay(r.line) }}</template> ·
            <span v-if="r.result" :class="r.result[0] === 'W' ? 'w' : 'l'">{{ r.result }}</span> {{ r.matchup }}
          </span>
          <span v-if="r.also" class="also muted">{{ r.also }}</span>
        </div>
        <span class="value">{{ formatNumber(r.line.stats[stat]) }}</span>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.perf { padding: 14px 16px; min-width: 0; }
h3 { font-size: 15px; margin: 0 0 8px; }
.empty { margin: 0; font-size: 14px; }
ol { list-style: none; margin: 0; padding: 0; }
li { display: flex; align-items: center; gap: 10px; padding: 7px 0; }
li + li { border-top: 1px solid var(--border); }
.rank { width: 1.2em; color: var(--muted); font-size: 13px; font-variant-numeric: tabular-nums; }
.who { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.player { display: flex; align-items: center; gap: 6px; min-width: 0; font-weight: 600; }
.pname { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
a.pname { color: inherit; }
a.pname:hover { color: var(--accent); text-decoration: underline; }
.game, .also { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.w { color: var(--win); font-weight: 600; }
.l { color: var(--loss); font-weight: 600; }
.value { font-size: 20px; font-weight: 700; font-variant-numeric: tabular-nums; min-width: 2.5ch; text-align: right; }
li:first-child .value { color: var(--accent); }
</style>
