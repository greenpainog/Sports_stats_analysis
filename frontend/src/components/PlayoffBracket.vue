<!-- A finished season's playoffs: the champion, the bracket from the first round (left) to the
     final (right), and the play-in and third-place games when there were any. -->
<script setup>
import BracketNode from './BracketNode.vue'
import BracketSeries from './BracketSeries.vue'
import TeamBadge from './TeamBadge.vue'

defineProps({ bracket: { type: Object, required: true } }) // from bracket() in lib/bracket.js
</script>

<template>
  <div class="playoffs">
    <p class="card champion">
      <TeamBadge :team="bracket.champion" :size="40" />
      <span><span class="muted">Champion</span><strong>{{ bracket.champion.name }}</strong></span>
    </p>
    <section v-if="bracket.playIn.length">
      <h3>Play-in</h3>
      <div class="row"><BracketSeries v-for="s in bracket.playIn" :key="s.key" :series="s" /></div>
    </section>
    <div class="scroll" tabindex="0" role="group" aria-label="Playoff bracket">
      <div class="tree">
        <div class="names"><h3 v-for="name in bracket.rounds" :key="name">{{ name }}</h3></div>
        <BracketNode :series="bracket.final" final />
      </div>
    </div>
    <section v-if="bracket.thirdPlace">
      <h3>Third place</h3>
      <div class="row"><BracketSeries :series="bracket.thirdPlace" /></div>
    </section>
  </div>
</template>

<style scoped>
.playoffs { display: flex; flex-direction: column; gap: 18px; min-width: 0; }
.champion { display: flex; align-items: center; gap: 12px; margin: 0; padding: 14px 16px; }
.champion > span { display: flex; flex-direction: column; }
.champion .muted { font-size: 13px; }
.champion strong { font-size: 18px; }
h3 { font-size: 14px; color: var(--muted); }
section h3 { margin-bottom: 8px; }
.row { display: flex; flex-wrap: wrap; gap: 12px; }
.scroll { overflow-x: auto; padding-bottom: 8px; scrollbar-width: thin; scrollbar-color: var(--border) transparent; }
.tree { width: max-content; }
/* The same columns as the bracket below: a series is 190px wide, the lines between two take 24px. */
.names { display: flex; gap: 24px; margin-bottom: 6px; }
.names h3 { width: 190px; }
</style>
