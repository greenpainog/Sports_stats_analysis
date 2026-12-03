<!-- A list of example questions; each opens its answer. -->
<script setup>
import AppIcon from './AppIcon.vue'

defineProps({ questions: { type: Array, required: true }, title: { type: String, default: '' } })
</script>

<template>
  <section class="card examples">
    <h2 v-if="title">{{ title }}</h2>
    <ul>
      <li v-for="q in questions" :key="q">
        <RouterLink :to="{ name: 'search', query: { q } }"><AppIcon name="search" :size="16" /> {{ q }}</RouterLink>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.examples { padding: 16px 18px; }
h2 { font-size: 16px; margin-bottom: 8px; }
ul { list-style: none; margin: 0; padding: 0; }
li a { display: flex; align-items: center; gap: 10px; padding: 6px 0; }
li a svg { flex: none; }
</style>
