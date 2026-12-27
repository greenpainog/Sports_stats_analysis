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
      <table :class="{ many: table.columns.length > 4, box: table.box }">
        <thead>
          <tr>
            <th class="left" />
            <th class="left name">NAME</th>
            <th class="left">DATE</th>
            <th />
            <th class="left">OPP</th>
            <th class="left">RESULT</th>
            <th v-if="table.showLeague" class="left" title="League">LG</th>
            <th v-for="c in table.columns" :key="c.key" :title="c.title" :class="{ wide: c.wide }">{{ c.label }}</th>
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
            <td class="left opp" :title="row.opponent">{{ row.opponent }}</td>
            <td class="left" :class="row.won ? 'win' : 'loss'">{{ row.result }}</td>
            <td v-if="table.showLeague" class="left"><span class="league" :title="row.leagueName">{{ row.league }}</span></td>
            <td v-for="c in table.columns" :key="c.key" :class="{ wide: c.wide }">{{ row.values[c.key] }}</td>
          </tr>
        </tbody>
        <tfoot>
          <tr v-for="f in table.footer" :key="f.label">
            <td />
            <td class="left" :colspan="table.showLeague ? 5 : 4">{{ f.label }}</td>
            <td class="name" />
            <td v-for="c in table.columns" :key="c.key" :class="{ wide: c.wide }">{{ f.values[c.key] }}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  </div>
</template>

<style scoped>
.table-card { padding: 6px 0; overflow: hidden; container-type: inline-size; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 10px 12px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); }
.left { text-align: left; }
td.name { color: var(--accent); font-weight: 500; }
.name a { color: inherit; }
.name a:hover { text-decoration: underline; }
.win { color: var(--win); }
.loss { color: var(--loss); }
.league { font-size: 11px; font-weight: 600; padding: 2px 6px; border-radius: 6px; background: var(--accent-soft); }
tbody tr { border-top: 1px solid var(--border); }
tfoot tr { border-top: 1px solid var(--border); font-weight: 600; }
/* Many stats, or little room: they matter more than the same name on every row. */
.many .name { display: none; }
.many th, .many td { padding: 9px 8px; }
/* A whole box score line: tighter, and the rebounds' split only where there is room (as on the box score page). */
.box { font-size: 13px; }
.box th, .box td { padding: 9px 6px; }
.box th { font-size: 11px; }
.box .opp { max-width: 120px; overflow: hidden; text-overflow: ellipsis; }
@container (max-width: 860px) {
  .wide { display: none; }
  .box { font-size: 12px; }
  .box th { font-size: 10px; }
  .box th, .box td { padding: 9px 3px; }
  .box th:first-child, .box td:first-child { display: none; } /* the row numbers */
  .box th:nth-child(3), .box td:nth-child(3) { padding-left: 10px; }
  .box .opp { max-width: 84px; }
}
@container (max-width: 760px) {
  .name { display: none; }
  th, td { padding: 9px 7px; }
}
@container (max-width: 480px) {
  table { font-size: 12px; }
  th, td, .many th, .many td { padding: 8px 4px; }
  th:first-child, td:first-child { display: none; } /* the row numbers */
  td, th { padding-left: 5px; }
  .opp { max-width: 84px; overflow: hidden; text-overflow: ellipsis; }
}
</style>
