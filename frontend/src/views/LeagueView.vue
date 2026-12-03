<!-- One league's page. For now: its example questions. Phase C adds latest games and
     notable performances. -->
<script setup>
import { computed } from 'vue'
import ExampleList from '../components/ExampleList.vue'
import { EXAMPLES } from '../lib/examples.js'
import { leagueName, LEAGUES } from '../lib/stats.js'

const props = defineProps({ id: { type: String, required: true } })
const known = computed(() => LEAGUES.some((l) => l.id === props.id))
</script>

<template>
  <div v-if="known" class="league">
    <header class="banner">
      <h1>{{ leagueName(id) }}</h1>
    </header>
    <section class="card soon">
      <h2>Latest games and notable performances</h2>
      <p class="muted">Coming in a later step: recent results, upcoming games and the best performances of the round.</p>
    </section>
    <ExampleList :title="`Ask about the ${leagueName(id)}`" :questions="EXAMPLES[id]" />
  </div>
  <section v-else class="card soon"><h1>Unknown league</h1></section>
</template>

<style scoped>
.league { display: flex; flex-direction: column; gap: 18px; }
.banner {
  padding: 26px 24px;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.soon { padding: 18px; }
.soon h2 { font-size: 16px; margin-bottom: 6px; }
.soon p { margin: 0; }
</style>
