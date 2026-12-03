<!-- Home: the big question box. Latest games and notable performances come in phase C. -->
<script setup>
import ExampleList from '../components/ExampleList.vue'
import SearchBar from '../components/SearchBar.vue'
import { EXAMPLES } from '../lib/examples.js'
</script>

<template>
  <div class="home">
    <section class="hero">
      <h1>Ask anything about European basketball</h1>
      <p class="muted">Euroleague, EuroCup and Greek League stats, game by game.</p>
      <SearchBar big />
    </section>
    <ExampleList title="Try asking" :questions="EXAMPLES.euroleague.slice(0, 6)" />
  </div>
</template>

<style scoped>
.home { display: flex; flex-direction: column; gap: 22px; }
.hero {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 48px 20px 40px;
  text-align: center;
  border-radius: 18px;
  background: linear-gradient(135deg, var(--brand), var(--brand-2));
  color: var(--on-brand);
}
.hero h1 { font-size: clamp(24px, 4vw, 34px); }
.hero .muted { color: var(--on-brand); opacity: 0.8; margin: 0 0 10px; }
</style>
