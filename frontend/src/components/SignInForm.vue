<!-- The site owner's sign-in on the public site: the key, typed once. The API answers with a cookie
     this page's code can't read (lib/session.js), so the key isn't kept in the browser. -->
<script setup>
import { ref } from 'vue'
import { signInWith } from '../lib/session.js'

const emit = defineEmits(['signed-in'])
const key = ref('')
const error = ref(null)
const busy = ref(false)

async function submit() {
  busy.value = true
  error.value = await signInWith(key.value)
  busy.value = false
  if (!error.value) {
    key.value = ''
    emit('signed-in')
  }
}
</script>

<template>
  <form class="sign-in" @submit.prevent="submit">
    <label class="small">Owner's key
      <input v-model="key" type="password" autocomplete="current-password" required />
    </label>
    <button type="submit" :disabled="busy || !key">{{ busy ? 'Signing in…' : 'Sign in' }}</button>
    <p v-if="error" class="error small">{{ error }}</p>
  </form>
</template>

<style scoped>
.sign-in { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 8px; }
label { display: flex; flex-direction: column; gap: 4px; color: var(--muted); }
input {
  width: 200px; padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px;
  background: var(--surface); color: var(--text); font: inherit; font-size: 14px;
}
button {
  padding: 7px 16px; border-radius: 999px; border: 1px solid var(--accent); background: var(--accent);
  color: var(--surface); font-weight: 600; cursor: pointer;
}
button:disabled { opacity: 0.5; cursor: default; }
.error { color: var(--loss); margin: 0; width: 100%; }
.small { font-size: 13px; }
</style>
