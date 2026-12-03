<script setup>
import ExampleList from '../components/ExampleList.vue'
import { EXAMPLES } from '../lib/examples.js'
import { leagueName } from '../lib/stats.js'
</script>

<template>
  <div class="examples">
    <h1>Examples</h1>
    <ExampleList v-for="(questions, id) in EXAMPLES" :key="id" :title="leagueName(id)" :questions="questions" />
  </div>
</template>

<style scoped>
.examples { display: flex; flex-direction: column; gap: 16px; }
</style>
