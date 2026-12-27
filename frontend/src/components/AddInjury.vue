<!-- The + next to a team's injury report button: opens a small list of its players, with a box to type a name
     in, and marks the chosen one out (lib/myinjuries.js). Arrows and Enter work; Escape or a click elsewhere closes it. -->
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import PlayerPhoto from './PlayerPhoto.vue'
import { INJURY_STATUS } from '../lib/preview.js'
import { KEEP_DAYS, candidates } from '../lib/myinjuries.js'
import { formatAverage } from '../lib/stats.js'

const props = defineProps({ team: { type: Object, required: true } }) // a preview's team, the reader's changes in it
const emit = defineEmits(['add'])

const id = useId()
const open = ref(false)
const text = ref('')
const at = ref(0)
const root = ref(null)
const input = ref(null)
const button = ref(null)
const found = computed(() => candidates(props.team, text.value))
watch(text, () => { at.value = 0 })

function onPointer(event) {
  if (!root.value?.contains(event.target)) close()
}
async function toggle() {
  if (open.value) return close()
  open.value = true
  text.value = ''
  at.value = 0
  document.addEventListener('pointerdown', onPointer)
  await nextTick()
  input.value?.focus()
}
function close() {
  open.value = false
  document.removeEventListener('pointerdown', onPointer)
}
onBeforeUnmount(close)
function closeToButton() {
  close()
  button.value?.focus()
}
function pick(row) {
  if (!row) return
  emit('add', row.player)
  closeToButton()
}
async function move(step) {
  const n = found.value.length
  if (!n) return
  at.value = (at.value + step + n) % n
  await nextTick()
  document.getElementById(`${id}-${at.value}`)?.scrollIntoView({ block: 'nearest' })
}
</script>

<template>
  <span ref="root" class="add">
    <button ref="button" type="button" class="plus" :aria-expanded="open" :aria-label="`Mark a ${team.team.name} player out`"
            title="Mark a player out" @click="toggle"><AppIcon name="plus" :size="18" /></button>
    <div v-if="open" class="box" role="dialog" :aria-label="`Mark a ${team.team.name} player out`" @keydown.esc.stop="closeToButton">
      <input ref="input" v-model="text" type="text" placeholder="Type a player's name" autocomplete="off" spellcheck="false"
             role="combobox" aria-expanded="true" aria-autocomplete="list" :aria-controls="`${id}-list`"
             :aria-activedescendant="found.length ? `${id}-${at}` : undefined" aria-label="Player's name"
             @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.enter.prevent="pick(found[at])">
      <ul :id="`${id}-list`" role="listbox" :aria-label="`${team.team.name} players`">
        <li v-for="(r, i) in found" :id="`${id}-${i}`" :key="r.player.id" role="option" :aria-selected="i === at"
            :class="{ on: i === at }" @pointermove="at = i" @click="pick(r)">
          <PlayerPhoto :player="r.player" :size="24" />
          <span class="name">{{ r.player.name }}</span>
          <span class="muted">{{ r.status ? INJURY_STATUS[r.status] : r.minutes != null ? `${formatAverage(r.minutes)} min` : '' }}</span>
        </li>
        <li v-if="!found.length" class="none muted">No player by that name on this team.</li>
      </ul>
      <p class="muted">Counts as out in the projections. Only you see it, on this browser, for {{ KEEP_DAYS }} days.</p>
    </div>
  </span>
</template>

<style scoped>
/* The list hangs from the row of buttons (the page's .report-buttons), so it starts at the column's left edge. */
.add { display: inline-flex; }
.plus {
  display: grid; place-items: center; flex: none; width: 32px; height: 32px; padding: 0; border-radius: 50%; cursor: pointer;
  border: 1px solid var(--accent); background: transparent; color: var(--accent);
}
.plus:hover, .plus:focus-visible, .plus[aria-expanded="true"] { background: var(--accent); color: var(--surface); }
.box {
  position: absolute; top: calc(100% + 6px); left: 0; z-index: 20; width: 270px; padding: 10px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 14px; box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
}
input {
  width: 100%; box-sizing: border-box; padding: 8px 12px; border-radius: 10px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text); font: inherit; font-size: 14px;
}
input:focus { outline: none; border-color: var(--accent); }
ul { list-style: none; margin: 8px 0 0; padding: 0; max-height: 240px; overflow-y: auto; }
li { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border-radius: 8px; font-size: 14px; cursor: pointer; }
li.on { background: var(--surface-2); }
li.none { cursor: default; }
.name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
li .muted { font-size: 12px; white-space: nowrap; }
li.none.muted { white-space: normal; font-size: 13px; }
p { margin: 8px 2px 0; font-size: 12px; }
</style>
