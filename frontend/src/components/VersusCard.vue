<!-- Two sides' numbers in one card, row by row: value and rank on each side, the stat in the
     middle, the better number marked. Used by the game preview (Team stats, Compare tab) and
     under the agent's answers. Rows are keyed by `keys` (['home', 'away'] on the preview):
     { stat, label, [key]: { value, rank, tone, where? }, better: one of the keys or null }; `where` says
     which games the rank is among ("at home"), when the two sides' ranks aren't from one list.
     `groups` are [{ title?, rows }]; a group's title shows as a small heading inside the card.
     `named` shows each side's name (and `captions`, e.g. "Home · 5 games") under its badge. -->
<script setup>
import TeamBadge from './TeamBadge.vue'

defineProps({
  title: { type: String, required: true },
  teams: { type: Array, required: true }, // two { name, image } for the badges
  keys: { type: Array, required: true }, // two row keys, left then right
  groups: { type: Array, required: true },
  named: { type: Boolean, default: false },
  captions: { type: Array, default: () => [] },
})
</script>

<template>
  <section class="card versus">
    <div class="versus-head" :class="{ named }">
      <span class="team-cell">
        <TeamBadge :team="teams[0]" :size="named ? 30 : 22" />
        <span v-if="named" class="side-name">
          <b>{{ teams[0].name }}</b>
          <span v-if="captions[0]" class="muted small">{{ captions[0] }}</span>
        </span>
      </span>
      <h2>{{ title }}</h2>
      <span class="team-cell right">
        <span v-if="named" class="side-name">
          <b>{{ teams[1].name }}</b>
          <span v-if="captions[1]" class="muted small">{{ captions[1] }}</span>
        </span>
        <TeamBadge :team="teams[1]" :size="named ? 30 : 22" />
      </span>
    </div>
    <template v-for="(g, gi) in groups" :key="g.title ?? gi">
      <h3 v-if="g.title" class="group-title">{{ g.title }}</h3>
      <div v-for="r in g.rows" :key="r.stat" class="stat-row">
        <span class="cell first">
          <span class="value" :class="{ best: r.better === keys[0] }">{{ r[keys[0]].value }}</span>
          <span class="rank small" :class="r[keys[0]].tone">{{ r[keys[0]].rank }}<span v-if="r[keys[0]].where" class="where"> {{ r[keys[0]].where }}</span></span>
        </span>
        <span class="stat-label">{{ r.label }}</span>
        <span class="cell second">
          <span class="rank small" :class="r[keys[1]].tone">{{ r[keys[1]].rank }}<span v-if="r[keys[1]].where" class="where"> {{ r[keys[1]].where }}</span></span>
          <span class="value" :class="{ best: r.better === keys[1] }">{{ r[keys[1]].value }}</span>
        </span>
      </div>
    </template>
    <slot />
  </section>
</template>

<style scoped>
.versus { padding: 12px 0 8px; }
.versus-head { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 8px; padding: 0 16px 8px; }
.versus-head h2 { text-align: center; }
.versus-head.named h2 { font-size: 14px; color: var(--muted); font-weight: 600; }
.team-cell { display: flex; align-items: center; gap: 8px; min-width: 0; }
.team-cell.right { justify-self: end; text-align: right; }
.side-name { display: flex; flex-direction: column; min-width: 0; line-height: 1.25; }
.side-name b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.group-title {
  margin: 0; padding: 10px 16px 4px; border-top: 1px solid var(--border);
  font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted);
}
.group-title + .stat-row { border-top: none; }
.stat-row {
  display: grid; grid-template-columns: 1fr minmax(0, 150px) 1fr; align-items: center; padding: 7px 16px; border-top: 1px solid var(--border);
}
.stat-label { text-align: center; font-size: 13px; color: var(--muted); }
.value { font-weight: 700; font-variant-numeric: tabular-nums; padding: 1px 8px; border-radius: 999px; }
.value.best { background: var(--accent); color: var(--surface); }
.cell { display: flex; align-items: center; gap: 8px; font-size: 15px; }
.cell.second { justify-content: flex-end; }
.rank { color: var(--muted); min-width: 3ch; }
.cell.second .rank { text-align: right; }
.where { display: block; color: var(--muted); font-weight: 400; font-size: 11px; line-height: 1.1; white-space: nowrap; }
.top { color: var(--win); font-weight: 600; }
.bottom { color: var(--loss); }
:slotted(.foot) { margin: 8px 16px 0; }
</style>
