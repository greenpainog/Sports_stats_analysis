<!-- A series with the ones its teams came from on its left, joined by lines. It draws itself again
     for each of those, back to the first round. -->
<script setup>
import { computed } from 'vue'
import BracketSeries from './BracketSeries.vue'

const props = defineProps({
  series: { type: Object, required: true },
  final: { type: Boolean, default: false },
})
const fed = computed(() => props.series.from.some(Boolean))
</script>

<template>
  <div class="node" :class="{ fed }">
    <div v-if="fed" class="before">
      <div v-for="(from, side) in series.from" :key="side" class="half">
        <BracketNode v-if="from" :series="from" />
        <p v-else class="bye muted" :title="`${series.teams[side].name} started in the next round`">
          <span>{{ series.teams[side].name }}</span> · bye
        </p>
      </div>
    </div>
    <BracketSeries :series="series" :final="final" class="own" />
  </div>
</template>

<style scoped>
.node { display: flex; align-items: center; justify-content: flex-end; }
/* Two halves of the same height, so their middle line meets the middle of the next series. */
.before { display: grid; grid-template-rows: 1fr 1fr; }
.half { position: relative; display: flex; align-items: center; justify-content: flex-end; padding: 6px 24px 6px 0; }
.half::before, .half::after { content: ''; position: absolute; border: 0 solid var(--border); }
.half::after { right: 12px; width: 12px; top: 50%; border-top-width: 2px; }  /* out of the series */
.half::before { right: 11px; border-right-width: 2px; }                      /* down or up to the middle */
.half:first-child::before { top: 50%; bottom: 0; }
.half:last-child::before { top: 0; bottom: 50%; }
.fed > .own { position: relative; }
.fed > .own::before {
  content: ''; position: absolute; left: -13px; width: 12px; top: 50%; border-top: 2px solid var(--border);
}
.bye {
  display: flex; gap: 4px; width: 190px; margin: 0; padding: 7px 10px; font-size: 12px;
  border: 1px dashed var(--border); border-radius: 14px; white-space: nowrap;
}
.bye span { overflow: hidden; text-overflow: ellipsis; }
</style>
