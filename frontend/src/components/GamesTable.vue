<!-- The game-by-game table of a single-subject answer (like StatMuse's game log). -->
<script setup>
import { computed } from 'vue'
import { gamesTable } from '../lib/results.js'

const props = defineProps({ result: { type: Object, required: true } })
const table = computed(() => gamesTable(props.result))
// A player's answer links his name to his page (teams get theirs later).
const playerId = computed(() => (props.result.subject_type === 'player' ? props.result.subject_id : null))
</script>

<template>
  <div class="card table-card">
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th class="left" />
            <th class="left">NAME</th>
            <th class="left">DATE</th>
            <th />
            <th class="left">OPP</th>
            <th class="left">RESULT</th>
            <th v-if="table.showLeague" class="left" title="League">LG</th>
            <th v-for="c in table.columns" :key="c.key" :title="c.title">{{ c.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in table.rows" :key="row.id">
            <td class="left muted">{{ i + 1 }}</td>
            <td class="left name">
              <RouterLink v-if="playerId" :to="{ name: 'player', params: { id: playerId } }">{{ result.subject }}</RouterLink>
              <template v-else>{{ result.subject }}</template>
            </td>
            <td class="left">{{ row.date }}</td>
            <td class="muted">{{ row.at }}</td>
            <td class="left">{{ row.opponent }}</td>
            <td class="left" :class="row.won ? 'win' : 'loss'">{{ row.result }}</td>
            <td v-if="table.showLeague" class="left"><span class="league" :title="row.leagueName">{{ row.league }}</span></td>
            <td v-for="c in table.columns" :key="c.key">{{ row.values[c.key] }}</td>
          </tr>
        </tbody>
        <tfoot>
          <tr v-for="f in table.footer" :key="f.label">
            <td />
            <td class="left" :colspan="table.showLeague ? 6 : 5">{{ f.label }}</td>
            <td v-for="c in table.columns" :key="c.key">{{ f.values[c.key] }}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  </div>
</template>

<style scoped>
.table-card { padding: 6px 0; overflow: hidden; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 10px 12px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); }
.left { text-align: left; }
.name { color: var(--accent); font-weight: 500; }
.name a { color: inherit; }
.name a:hover { text-decoration: underline; }
.win { color: var(--win); }
.loss { color: var(--loss); }
.league { font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 6px; background: var(--accent-soft); }
tbody tr { border-top: 1px solid var(--border); }
tfoot tr { border-top: 1px solid var(--border); font-weight: 600; }
</style>
