<!-- A team's logo, or its initials on a steady color when there is no logo to show (the
     pictures switch is off, the API knows none, or it fails to load). `pill` is the
     small rounded-rectangle look of the performance lists. -->
<script setup>
import { computed, ref, watch } from 'vue'
import { imageOf } from '../lib/images.js'
import { initials, teamHue } from '../lib/scores.js'

const props = defineProps({
  team: { type: Object, required: true }, // { name, image }
  size: { type: Number, default: 30 },
  pill: { type: Boolean, default: false },
})

const failed = ref(false)
watch(() => props.team.image, () => { failed.value = false })
const src = computed(() => (failed.value ? null : imageOf(props.team)))
const box = computed(() => ({ width: `${props.size}px`, height: `${props.size}px` }))
const plate = computed(() => ({ ...box.value, padding: `${Math.max(1, Math.round(props.size / 9))}px` }))
const fallback = computed(() => ({
  background: `hsl(${teamHue(props.team.name)} 42% 34%)`,
  ...(props.pill ? {} : { ...box.value, fontSize: `${Math.max(8, Math.round(props.size / 3))}px` }),
}))
</script>

<template>
  <img
    v-if="src" class="logo" :src="src" :style="plate" alt="" aria-hidden="true"
    loading="lazy" referrerpolicy="no-referrer" @error="failed = true"
  >
  <span v-else :class="pill ? 'pill' : 'circle'" :style="fallback" aria-hidden="true">{{ initials(team.name) }}</span>
</template>

<style scoped>
/* A light disc behind the logo, so dark crests stay visible on the dark theme. */
.logo { flex: none; box-sizing: border-box; object-fit: contain; border-radius: 50%; background: #fff; border: 1px solid var(--border); }
.circle {
  flex: none; display: inline-grid; place-items: center; border-radius: 50%;
  color: #fff; font-weight: 700; letter-spacing: 0.02em;
}
.pill { flex: none; padding: 1px 5px; border-radius: 5px; color: #fff; font-size: 10px; font-weight: 700; }
</style>
