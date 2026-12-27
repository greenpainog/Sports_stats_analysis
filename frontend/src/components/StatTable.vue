<!-- A stats table: optional rank and name columns, one column per stat, optional
     Average/Total rows at the bottom. Scrolls sideways on small screens. -->
<script setup>
defineProps({
  columns: { type: Array, required: true },      // [{ key, label, title? }]
  rows: { type: Array, required: true },         // [{ rank?, name?, values: { key: text } }]
  footer: { type: Array, default: () => [] },    // [{ label, values }]
  nameLabel: { type: String, default: 'NAME' },
  showRank: { type: Boolean, default: true },
})
</script>

<template>
  <div class="card table-card">
    <div class="scroll">
      <table :class="{ box: columns.length > 10 }">
        <thead>
          <tr>
            <th v-if="showRank" class="rank" />
            <th class="name">{{ nameLabel }}</th>
            <th v-for="c in columns" :key="c.key" :title="c.title" :class="{ text: c.text, wide: c.wide }">{{ c.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in rows" :key="i">
            <td v-if="showRank" class="rank">{{ row.rank ?? '' }}</td>
            <td class="name">{{ row.name }}<span v-if="row.flag" class="flag">{{ row.flag }}</span></td>
            <td v-for="c in columns" :key="c.key" :class="{ text: c.text, wide: c.wide }">{{ row.values[c.key] }}</td>
          </tr>
        </tbody>
        <tfoot v-if="footer.length">
          <tr v-for="f in footer" :key="f.label">
            <td v-if="showRank" class="rank" />
            <td class="name">{{ f.label }}</td>
            <td v-for="c in columns" :key="c.key">{{ f.values[c.key] }}</td>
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
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
th.name, td.name, .text { text-align: left; }
td.name { color: var(--accent); font-weight: 500; }
.rank { width: 1%; color: var(--muted); text-align: left; }
.flag {
  margin-left: 10px;
  padding: 1px 7px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--warn);
  background: var(--warn-soft);
}
tbody tr { border-top: 1px solid var(--border); }
tfoot tr { border-top: 1px solid var(--border); font-weight: 600; }
tfoot td.name { color: var(--text); }
/* A whole box score line per row: tighter, and the rebounds' split only where there is room. */
.box { font-size: 13px; }
.box th { font-size: 11px; }
.box th, .box td { padding: 9px 6px; }
.box .name { padding-left: 12px; }
@container (max-width: 860px) {
  .wide { display: none; }
  .box { font-size: 12px; }
  .box th { font-size: 10px; }
  .box th, .box td { padding: 9px 4px; }
  .box .name { padding-left: 12px; }
}
</style>
