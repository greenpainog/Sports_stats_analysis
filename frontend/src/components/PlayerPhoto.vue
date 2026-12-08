<!-- A player's photo in a small circle. Only when the pictures switch is on (else nothing,
     so the lists look as before); a player without a photo gets their initials, so rows
     stay lined up. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { imageOf, SHOW_IMAGES } from '../lib/images.js'
import { initials } from '../lib/scores.js'

const props = defineProps({
  player: { type: Object, required: true }, // { name, image }
  size: { type: Number, default: 28 },
})

const failed = ref(false)
watch(() => props.player.image, () => { failed.value = false })
const src = computed(() => (failed.value ? null : imageOf(props.player)))
const box = computed(() => ({
  width: `${props.size}px`, height: `${props.size}px`, fontSize: `${Math.max(8, Math.round(props.size / 3))}px`,
}))
</script>

<template>
  <span v-if="SHOW_IMAGES" class="photo" :style="box" aria-hidden="true">
    <img v-if="src" :src="src" alt="" loading="lazy" referrerpolicy="no-referrer" @error="failed = true">
    <template v-else>{{ initials(player.name).slice(0, 2) }}</template>
  </span>
</template>

<style scoped>
.photo {
  flex: none; display: inline-grid; place-items: center; overflow: hidden; border-radius: 50%;
  background: var(--surface-2); color: var(--muted); font-weight: 700; vertical-align: middle;
}
img { width: 100%; height: 100%; object-fit: cover; object-position: top; }
</style>
