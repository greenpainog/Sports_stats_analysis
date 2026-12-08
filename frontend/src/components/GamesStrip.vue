<!-- A league's recent results and next games in one sideways-scrolling row. It opens
     scrolled to where the results end, so the latest result and the next game show first. -->
<script setup>
import { nextTick, ref, watch } from 'vue'
import GameCard from './GameCard.vue'

const props = defineProps({
  played: { type: Array, required: true },
  coming: { type: Array, required: true },
})

const row = ref(null)

watch(() => [props.played, props.coming], async () => {
  await nextTick()
  const el = row.value
  if (!el) return
  const card = el.children[props.played.length] // the first game not finished yet
  // Show the last result and the first upcoming game side by side when there is room.
  el.scrollLeft = card ? Math.max(0, card.offsetLeft - el.clientWidth / 2) : el.scrollWidth
}, { immediate: true })
</script>

<template>
  <div ref="row" class="strip" role="list">
    <GameCard v-for="g in played" :key="g.source_game_id" :game="g" show-day role="listitem" />
    <GameCard v-for="g in coming" :key="g.source_game_id" :game="g" show-day role="listitem" />
  </div>
</template>

<style scoped>
.strip {
  position: relative; display: flex; gap: 12px; overflow-x: auto; padding: 2px 2px 10px;
  scroll-snap-type: x proximity;
  scrollbar-width: thin;
  scrollbar-color: var(--border) transparent;
}
.strip > * { flex: 0 0 250px; scroll-snap-align: start; }
</style>
