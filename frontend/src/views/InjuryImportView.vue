<!-- /injuries/import: where the "Send to GreenStats" bookmark lands (lib/injuries.js). It reads the
     Basketnews article's text from the address's #fragment (then removes it from the address),
     sends it to POST /injuries for the league the preview's Update button was clicked for, and
     leaves the result for the preview tab, which reloads. Then it closes itself if it can. -->
<script setup>
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { sendInjuryReport } from '../lib/api.js'
import { CONTEXT_KEY, RESULT_KEY, readImport } from '../lib/injuries.js'
import { reportSummary } from '../lib/preview.js'
import { leagueName } from '../lib/stats.js'

const state = ref('working') // 'working', 'empty', 'done' or 'error'
const message = ref('')
const result = ref(null)
const back = ref(null)
const league = ref('euroleague')

function context() {
  try {
    return JSON.parse(localStorage.getItem(CONTEXT_KEY) || 'null') ?? {}
  } catch {
    return {}
  }
}

onMounted(async () => {
  document.title = 'Injury report · GreenStats'
  const sent = readImport(window.location.hash)
  // The report's text doesn't stay in the address (or the history).
  window.history.replaceState(window.history.state, '', window.location.pathname)
  const ctx = context()
  league.value = ctx.competition ?? 'euroleague'
  back.value = ctx.back ?? null
  if (!sent) {
    state.value = 'empty'
    return
  }
  try {
    const { result: stored, error } = await sendInjuryReport(league.value, ctx.season ?? null, sent.text, sent.url)
    if (error) {
      state.value = 'error'
      message.value = error
      return
    }
    result.value = stored
    message.value = reportSummary(stored)
    state.value = 'done'
    localStorage.setItem(RESULT_KEY, JSON.stringify({
      at: Date.now(), summary: message.value, ambiguous: stored.ambiguous, unmatched: stored.unmatched,
    }))
    // Opened by the bookmark: go back to the game (the preview tab has reloaded by now).
    if (window.opener) setTimeout(() => window.close(), 1500)
  } catch (err) {
    state.value = 'error'
    message.value = String(err)
  }
})
</script>

<template>
  <div class="import-page">
    <section class="card box">
      <h1>Injury report</h1>
      <p v-if="state === 'working'" class="muted">Reading the Basketnews report…</p>
      <template v-else-if="state === 'empty'">
        <p>Nothing was received.</p>
        <p class="muted small">Open a Basketnews injury report, then click the <strong>Send to GreenStats</strong>
          bookmark. Set the bookmark up from a game preview: Injury report, then "How to update".</p>
      </template>
      <p v-else-if="state === 'error'" class="error">{{ message }}</p>
      <template v-else>
        <p class="done">{{ message }}</p>
        <p class="muted small">{{ leagueName(league) }} · per Basketnews. This tab closes by itself.</p>
        <p v-for="a in result.ambiguous" :key="a.line" class="muted small">
          Not stored: "{{ a.line }}" could be {{ a.names.join(' or ') }}.
        </p>
      </template>
      <RouterLink v-if="back" :to="back" class="back-link small">Back to the game</RouterLink>
    </section>
  </div>
</template>

<style scoped>
.import-page { display: flex; justify-content: center; padding-top: 24px; }
.box { padding: 20px 24px; max-width: 560px; width: 100%; display: flex; flex-direction: column; gap: 8px; }
h1 { margin: 0; font-size: 20px; }
p { margin: 0; }
.small { font-size: 13px; }
.done { font-weight: 600; }
.error { color: var(--loss); }
.back-link { color: var(--accent); align-self: flex-start; }
</style>
