<!-- The month calendar that opens from the Scores page's calendar button. Days with games
     get a dot; today is circled; the chosen day is filled. Picking a day closes it. -->
<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { addMonths, monthGrid, monthKey, monthLabel } from '../lib/dates.js'

const props = defineProps({
  selected: { type: String, required: true },   // day key
  today: { type: String, required: true },
  gameDays: { type: Set, required: true },      // day keys with games (for the loaded months)
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['select', 'month', 'close'])

const month = ref(monthKey(props.selected))
const grid = computed(() => monthGrid(month.value))
const WEEKDAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']

watch(month, (m) => emit('month', m), { immediate: true })

const root = ref(null)
function onPointer(event) {
  // The button that opens the calendar also closes it, so leave its clicks to it.
  if (event.target.closest?.('[data-calendar-toggle]')) return
  if (root.value && !root.value.contains(event.target)) emit('close')
}
function onKey(event) {
  if (event.key === 'Escape') emit('close')
}
onMounted(() => {
  document.addEventListener('pointerdown', onPointer)
  document.addEventListener('keydown', onKey)
  root.value?.querySelector('.day.selected')?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onPointer)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div ref="root" class="calendar card" role="dialog" aria-label="Pick a day">
    <div class="head">
      <strong>{{ monthLabel(month) }}</strong>
      <span class="arrows">
        <button type="button" class="icon" aria-label="Previous month" @click="month = addMonths(month, -1)">
          <AppIcon name="chevron" :size="18" class="left" />
        </button>
        <button type="button" class="icon" aria-label="Next month" @click="month = addMonths(month, 1)">
          <AppIcon name="chevron" :size="18" class="right" />
        </button>
      </span>
    </div>
    <div class="grid" :class="{ loading }">
      <span v-for="w in WEEKDAYS" :key="w" class="weekday">{{ w }}</span>
      <button
        v-for="d in grid" :key="d.key" type="button" class="day"
        :class="{ other: !d.inMonth, today: d.key === today, selected: d.key === selected }"
        :aria-label="d.key + (gameDays.has(d.key) ? ', games' : '')"
        :aria-pressed="d.key === selected"
        @click="emit('select', d.key)"
      >
        {{ d.day }}
        <span v-if="gameDays.has(d.key)" class="dot" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.calendar {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 20;
  width: 300px;
  padding: 14px;
  border: 1px solid var(--border);
  box-shadow: 0 10px 30px rgb(0 0 0 / 0.18);
}
.head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.head strong { font-size: 16px; }
.arrows { display: flex; gap: 4px; }
.icon {
  display: grid; place-items: center; width: 30px; height: 30px;
  border: 0; border-radius: 8px; background: transparent; cursor: pointer;
}
.icon:hover { background: var(--surface-2); }
.left { transform: rotate(90deg); }
.right { transform: rotate(-90deg); }
.grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 2px; text-align: center; }
.grid.loading { opacity: 0.7; }
.weekday { font-size: 12px; color: var(--muted); padding: 4px 0; }
.day {
  position: relative;
  height: 36px;
  border: 0;
  border-radius: 50%;
  background: transparent;
  cursor: pointer;
  font-size: 14px;
}
.day:hover { background: var(--surface-2); }
.day.other { color: var(--disabled); }
.day.today { box-shadow: inset 0 0 0 1.5px var(--accent); font-weight: 600; }
.day.selected { background: var(--accent); color: var(--surface); font-weight: 600; }
.dot {
  position: absolute; left: 50%; bottom: 4px; width: 4px; height: 4px;
  margin-left: -2px; border-radius: 50%; background: var(--accent);
}
.day.selected .dot { background: var(--surface); }
@media (max-width: 420px) {
  .calendar { right: -8px; width: min(300px, calc(100vw - 24px)); }
}
</style>
