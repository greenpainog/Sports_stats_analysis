<!-- A three-position slider: a pill with a knob at the left, middle or right, the choice's
     name under it. Click a third of the pill (or its name) to move the knob there; arrow keys
     move it one step. `options` are three [value, label] pairs, left to right. Used by the
     game preview's Compare and Advanced tabs: All · Home · Away. -->
<script setup>
import { computed } from 'vue'

const props = defineProps({
  modelValue: { type: String, required: true },
  options: { type: Array, required: true }, // [[value, label] × 3], left to right
  label: { type: String, default: '' }, // for screen readers, e.g. "Olympiacos: which games"
})
const emit = defineEmits(['update:modelValue'])

const index = computed(() => Math.max(0, props.options.findIndex(([value]) => value === props.modelValue)))
const current = computed(() => props.options[index.value]?.[1] ?? '')

function pick(i) {
  const option = props.options[Math.min(props.options.length - 1, Math.max(0, i))]
  if (option && option[0] !== props.modelValue) emit('update:modelValue', option[0])
}
function onKey(event) {
  if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') pick(index.value - 1)
  else if (event.key === 'ArrowRight' || event.key === 'ArrowUp') pick(index.value + 1)
  else return
  event.preventDefault()
}
</script>

<template>
  <div class="tri" role="radiogroup" :aria-label="label">
    <div class="track" :data-pos="index" tabindex="0" @keydown="onKey">
      <span class="knob" aria-hidden="true" />
      <button v-for="([value, text], i) in options" :key="value" type="button" class="zone" role="radio"
              :aria-checked="i === index" :aria-label="text" tabindex="-1" @click="pick(i)" />
    </div>
    <div class="names">
      <button v-for="([value, text], i) in options" :key="value" type="button" tabindex="-1"
              :class="{ on: i === index }" @click="pick(i)">{{ text }}</button>
    </div>
    <span class="sr-only" aria-live="polite">{{ current }}</span>
  </div>
</template>

<style scoped>
.tri { display: inline-flex; flex-direction: column; align-items: center; gap: 4px; }
.track {
  position: relative; display: flex; width: 96px; height: 30px; border-radius: 999px;
  background: var(--border); cursor: pointer; outline: none;
}
.track:focus-visible { box-shadow: 0 0 0 2px var(--accent); }
.knob {
  position: absolute; top: 3px; left: 3px; width: 24px; height: 24px; border-radius: 50%;
  background: var(--accent); transition: transform 0.18s ease;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
}
.track[data-pos="1"] .knob { transform: translateX(33px); }
.track[data-pos="2"] .knob { transform: translateX(66px); }
.zone { flex: 1; border: 0; background: none; padding: 0; cursor: pointer; position: relative; z-index: 1; }
.names { display: flex; width: 120px; justify-content: space-between; }
.names button {
  flex: 1; border: 0; background: none; padding: 0; font: inherit; font-size: 12px; color: var(--muted);
  cursor: pointer;
}
.names button.on { color: var(--text); font-weight: 700; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
</style>
