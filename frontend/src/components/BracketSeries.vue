<!-- One playoff series: both teams with games won (or points, for a single game or two legs), and
     every game's score, each opening its box score. -->
<script setup>
import { computed } from 'vue'
import { seriesResult } from '../lib/bracket.js'
import { gameDay } from '../lib/league.js'
import { hasPages } from '../lib/stats.js'
import AppIcon from './AppIcon.vue'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({
  series: { type: Object, required: true }, // from bracket() in lib/bracket.js
  final: { type: Boolean, default: false },
})
const result = computed(() => seriesResult(props.series))
</script>

<template>
  <div class="card series" :class="{ final }">
    <div v-for="(t, side) in series.teams" :key="t.id" class="team" :class="{ won: series.winner === side }">
      <TeamBadge :team="t" :size="22" />
      <span class="name" :title="t.name">{{ t.name }}</span>
      <AppIcon v-if="final && series.winner === side" name="trophy" :size="16" class="cup" />
      <span class="result">{{ result[side] }}</span>
    </div>
    <p class="games muted">
      <template v-for="g in series.games" :key="g.id">
        <RouterLink v-if="hasPages(series.competition)" :to="{ name: 'game', params: { id: g.id } }"
                    :title="`${gameDay(g)}: box score`">{{ series.games.length === 1 ? gameDay(g) : g.score.join('-') }}</RouterLink>
        <span v-else :title="gameDay(g)">{{ series.games.length === 1 ? gameDay(g) : g.score.join('-') }}</span>
      </template>
      <span v-if="series.aggregate">on aggregate</span>
      <span v-if="series.missing" title="The league's site has no result for it">{{ series.missing }} not on record</span>
    </p>
  </div>
</template>

<style scoped>
.series { width: 190px; flex: none; padding: 8px 10px; border: 1px solid var(--border); }
.final { border-color: var(--accent); }
.team { display: flex; align-items: center; gap: 8px; padding: 2px 0; color: var(--muted); font-size: 14px; }
.team.won { color: var(--text); font-weight: 700; }
.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cup { flex: none; color: var(--accent); }
.result { font-variant-numeric: tabular-nums; }
.games { display: flex; flex-wrap: wrap; gap: 0 8px; margin: 4px 0 0; font-size: 11px; font-variant-numeric: tabular-nums; }
.games a { color: inherit; }
.games a:hover { color: var(--accent); text-decoration: underline; }
</style>
