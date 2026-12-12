<!-- A league's recent results and next games in one sideways-scrolling row. It opens
     scrolled to where the results end, so the latest result and the next game show first.
     Besides the scrollbar, the row can be dragged left and right with the mouse (lib/dragscroll.js). -->
<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { dragScroll } from '../lib/dragscroll.js'
import GameCard from './GameCard.vue'

const props = defineProps({
  played: { type: Array, required: true },
  coming: { type: Array, required: true },
})

const row = ref(null)
const dragging = ref(false)
let stopDrag = null
onMounted(() => { stopDrag = dragScroll(row.value, (on) => { dragging.value = on }) })
onBeforeUnmount(() => stopDrag?.())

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
  <div ref="row" class="strip" :class="{ dragging }" role="list">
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
.strip { cursor: grab; }
/* While dragging: no snapping (it would fight the mouse), no text selection, no hover links. */
.strip.dragging { cursor: grabbing; scroll-snap-type: none; user-select: none; }
.strip.dragging > * { pointer-events: none; }
</style>
