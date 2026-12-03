<!-- The question box. Submitting opens /search?q=... so every answer has its own address. -->
<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'

defineProps({ big: { type: Boolean, default: false } })
const route = useRoute()
const router = useRouter()
const text = ref('')

// Show the current question while on its results page.
watch(() => route.query.q, (q) => { if (route.name === 'search') text.value = q || '' }, { immediate: true })

function submit() {
  const q = text.value.trim()
  if (q.length >= 3) router.push({ name: 'search', query: { q } })
}
</script>

<template>
  <form class="search" :class="{ big }" role="search" @submit.prevent="submit">
    <input v-model="text" type="search" maxlength="500" aria-label="Ask a question"
           placeholder="Ask about players, teams or games…" />
    <button v-if="text" type="button" class="clear" aria-label="Clear" @click="text = ''">
      <AppIcon name="close" :size="18" />
    </button>
    <button type="submit" class="go" aria-label="Search"><AppIcon name="search" /></button>
  </form>
</template>

<style scoped>
.search {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
  max-width: 760px;
  padding: 0 6px 0 18px;
  border: 1.5px solid var(--accent);
  border-radius: 999px;
  background: var(--surface);
}
.search:focus-within { box-shadow: 0 0 0 3px var(--accent-soft); }
input {
  flex: 1;
  min-width: 0;
  height: 42px;
  border: 0;
  outline: 0;
  background: none;
  color: var(--text);
  font: inherit;
}
input::-webkit-search-cancel-button { display: none; }
.big input { height: 56px; font-size: 18px; }
button {
  display: flex;
  background: none;
  border: 0;
  padding: 8px;
  border-radius: 50%;
  cursor: pointer;
  color: var(--muted);
}
.go { color: var(--accent); }
button:hover { background: var(--surface-2); }
</style>
