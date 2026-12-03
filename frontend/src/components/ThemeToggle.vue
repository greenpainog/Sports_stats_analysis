<!-- Dark mode switch. The choice is kept in localStorage (read in index.html). -->
<script setup>
import { ref } from 'vue'
import AppIcon from './AppIcon.vue'

const dark = ref(document.documentElement.dataset.theme === 'dark')

function toggle() {
  dark.value = !dark.value
  const theme = dark.value ? 'dark' : 'light'
  document.documentElement.dataset.theme = theme
  localStorage.setItem('theme', theme)
}
</script>

<template>
  <button class="toggle" role="switch" :aria-checked="dark" :title="dark ? 'Dark mode on' : 'Dark mode off'"
          @click="toggle">
    <span class="knob"><AppIcon :name="dark ? 'moon' : 'sun'" :size="14" /></span>
    <span class="text">Dark mode</span>
  </button>
</template>

<style scoped>
.toggle {
  display: flex;
  align-items: center;
  gap: 10px;
  background: none;
  border: 0;
  cursor: pointer;
  padding: 4px;
  color: var(--muted);
}
.knob {
  position: relative;
  width: 44px;
  height: 24px;
  border-radius: 12px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.knob svg {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 18px;
  height: 18px;
  padding: 2px;
  border-radius: 50%;
  background: var(--surface);
  color: var(--text);
  transition: transform 0.15s;
}
[aria-checked='true'] .knob { background: var(--brand-2); }
[aria-checked='true'] .knob svg { transform: translateX(20px); }
</style>
