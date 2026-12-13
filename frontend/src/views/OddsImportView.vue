<!-- /odds/import: where the "Odds to GreenStats" bookmark lands (lib/odds.js), and where it is set up.
     The bookmaker's window posts the page's text to this one (or, as a fallback, puts it in the
     address's #fragment, which is removed at once). It is sent to POST /odds/page, which saves it
     and, once that bookmaker has a reader, keeps its odds for the game on this PC only. -->
<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { sendOddsPage } from '../lib/api.js'
import { session } from '../lib/session.js'
import { READY, bookmarklet, readHash, readMessage } from '../lib/odds.js'

const state = ref('setup') // 'setup', 'waiting', 'working', 'done' or 'error'
const message = ref('')
const result = ref(null)
const bookmark = bookmarklet(window.location.origin)
let handled = false

async function send(sent) {
  if (handled || !sent) return
  handled = true
  state.value = 'working'
  try {
    const { result: stored, error } = await sendOddsPage(sent.url, sent.text)
    if (error) {
      state.value = 'error'
      message.value = error
      return
    }
    result.value = stored
    message.value = stored.message
    state.value = 'done'
  } catch (err) {
    state.value = 'error'
    message.value = String(err)
  }
}

function onMessage(event) {
  send(readMessage(event, window.opener))
}

function onHash() {
  const sent = readHash(window.location.hash)
  if (window.location.hash) window.history.replaceState(window.history.state, '', window.location.pathname)
  send(sent)
}

onMounted(() => {
  document.title = 'Odds · GreenStats'
  window.addEventListener('message', onMessage)
  window.addEventListener('hashchange', onHash)
  if (window.location.hash) {
    onHash()
  } else if (window.opener) {
    // Opened by the bookmark: tell the bookmaker's window we're ready (no data goes with this).
    state.value = 'waiting'
    window.opener.postMessage(READY, '*')
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('message', onMessage)
  window.removeEventListener('hashchange', onHash)
})
</script>

<template>
  <div class="import-page">
    <section v-if="session.public" class="card box">
      <h1>Odds</h1>
      <p class="muted">Odds are kept on the site owner's PC only, so they can't be sent here.</p>
    </section>
    <section v-else class="card box">
      <h1>Odds</h1>
      <p v-if="state === 'waiting'" class="muted">Waiting for the bookmaker's page…</p>
      <p v-else-if="state === 'working'" class="muted">Reading the odds…</p>
      <p v-else-if="state === 'error'" class="error">{{ message }}</p>
      <template v-else-if="state === 'done'">
        <p class="done">{{ message }}</p>
        <RouterLink v-if="result.status === 'stored'" class="back-link small"
                    :to="{ name: 'preview', params: { league: result.competition, id: result.source_game_id } }">
          Open the game
        </RouterLink>
      </template>
      <template v-if="state === 'setup' || state === 'error'">
        <p class="muted small">Bring a game's odds from Stoiximan, Superbet or bet365 next to the stats. GreenStats
          never visits the bookmaker: you open the page, the bookmark hands it over. Odds stay on this PC.</p>
        <ol class="steps small">
          <li>Once: drag this button to your bookmarks bar:
            <a :href="bookmark" class="bookmark" title="Drag me to your bookmarks bar" @click.prevent>Odds to GreenStats</a>
          </li>
          <li>Open one game's page on the bookmaker (with the markets you want opened), then click the
            <strong>Odds to GreenStats</strong> bookmark.</li>
        </ol>
      </template>
    </section>
  </div>
</template>

<style scoped>
.import-page { display: flex; justify-content: center; padding-top: 24px; }
.box { padding: 20px 24px; max-width: 560px; width: 100%; display: flex; flex-direction: column; gap: 8px; }
h1 { margin: 0; font-size: 20px; }
p { margin: 0; }
.small { font-size: 13px; }
.steps { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; }
.done { font-weight: 600; }
.error { color: var(--loss); }
.back-link { color: var(--accent); align-self: flex-start; }
.bookmark {
  display: inline-block; margin-left: 4px; padding: 2px 10px; border-radius: 999px; background: var(--accent);
  color: var(--surface); font-weight: 600; text-decoration: none; cursor: grab;
}
</style>
