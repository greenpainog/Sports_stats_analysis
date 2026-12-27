<script setup>
import ExampleList from '../components/ExampleList.vue'
import { EXAMPLES } from '../lib/examples.js'
import { shownLeagues } from '../lib/session.js'
</script>

<template>
  <div class="examples">
    <h1>Examples</h1>
    <ExampleList v-for="league in shownLeagues" :key="league.id" :title="league.name" :questions="EXAMPLES[league.id]" />
  </div>
</template>

<style scoped>
.examples { display: flex; flex-direction: column; gap: 16px; }
</style>
