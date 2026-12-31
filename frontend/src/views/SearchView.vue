<!-- The results page for /search?q=...: the answer box, the tables, related searches.
     An agent answer gets cards drawn from its lookups' data (lib/agentcards.js). -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AnswerBox from '../components/AnswerBox.vue'
import ExampleList from '../components/ExampleList.vue'
import GamesTable from '../components/GamesTable.vue'
import SignInForm from '../components/SignInForm.vue'
import { openAccount } from '../lib/account.js'
import { loadSession, session } from '../lib/session.js'
import StatTable from '../components/StatTable.vue'
import VersusCard from '../components/VersusCard.vue'
import { agentCards } from '../lib/agentcards.js'
import { search } from '../lib/api.js'
import { relatedSearches } from '../lib/related.js'
import { comparisonTable, plainNote, firstLine, headline, leagueTable, matchupGames, rankingHeadline, rankingTable } from '../lib/results.js'
import { agentHtml } from '../lib/text.js'

const route = useRoute()
const loading = ref(false)
const outcome = ref(null)   // what lib/api.js search() returned
let controller = null

async function run(question) {
  controller?.abort()       // a newer question replaces one still loading
  if (!question) return
  controller = new AbortController()
  loading.value = true
  outcome.value = null
  try {
    outcome.value = await search(question, controller.signal)
  } catch (error) {
    if (error.name === 'AbortError') return
    outcome.value = { error: 'The stats API is not reachable. Is it running (uvicorn api.main:app)?' }
  }
  loading.value = false
  if (session.account?.plan) loadSession()  // the tokens left after this search
}

watch(() => route.query.q, (q) => run(q), { immediate: true })
onBeforeUnmount(() => controller?.abort())

const ask = computed(() => (outcome.value?.source === 'ask' ? outcome.value.ask : null))
const agent = computed(() => (outcome.value?.source === 'agent' ? outcome.value.agent : null))
const result = computed(() => ask.value?.result ?? null)

const box = computed(() => {
  if (outcome.value?.error) return { text: outcome.value.error, notes: [] }
  if (agent.value) {
    return { text: agentHtml(agent.value.answer), html: true, notes: [], source: 'Answered by the agent' }
  }
  const a = ask.value
  if (!a) return null
  if (a.status === 'needs_clarification') return { text: a.message, notes: [] }
  const notes = [...(result.value?.notes ?? [])]
  if (a.season_fallback === 'previous_season') notes.unshift(`No games this season, so these are from ${a.fallback_season}.`)
  if (a.season_fallback === 'with_previous_season') notes.unshift(`Small sample this season: ${a.fallback_season} is shown below too.`)
  if (result.value) {
    const text = a.headline ?? (result.value.comparison ? firstLine(result.value.answer) : headline(result.value, a.spec, a.question))
    return { text, notes: notes.map(plainNote) }
  }
  // The ranking's own answer, not the message: with last season added, the message opens with that note.
  const text = rankingHeadline(a.ranking_kind, a.ranking_result, a.ranking_result?.answer ?? a.message)
  return { text, notes: [...notes, ...(a.ranking_result?.notes ?? [])] }
})

const ranking = computed(() => (ask.value?.ranking_result ? rankingTable(ask.value.ranking_kind, ask.value.ranking_result) : null))
// Last season, added for context: a ranking table for a ranking question, else the games.
const previousRanking = computed(() => (ask.value?.ranking_kind && ask.value.previous_season_result
  ? rankingTable(ask.value.ranking_kind, ask.value.previous_season_result) : null))
const comparison = computed(() => (result.value?.comparison ? comparisonTable(result.value) : null))
const byLeague = computed(() => (result.value && !result.value.comparison ? leagueTable(result.value) : null))
// "Last 5 games" of two teams: each one's games under the table.
const teamGames = computed(() => (ask.value?.ranking_kind === 'matchup' ? matchupGames(ask.value.ranking_result) : []))
const related = computed(() => relatedSearches(ask.value))
const cards = computed(() => (agent.value ? agentCards(agent.value.steps) : []))
const rankingName = computed(() => ({ player_rankings: 'PLAYER', team_rankings: 'TEAM', matchup: 'TEAM',
  player_profile: 'STAT', lineups: 'LINEUP' })[ask.value?.ranking_kind] ?? 'NAME')
</script>

<template>
  <div class="results">
    <div v-if="loading" class="loading card" aria-live="polite">
      <span class="dot" /><span class="dot" /><span class="dot" />
      <span class="muted">Looking that up…</span>
    </div>

    <template v-else-if="box">
      <AnswerBox :text="box.text" :notes="box.notes" :html="box.html" :source="box.source" />
      <section v-if="outcome?.signIn" class="card owner">
        <button v-if="session.accounts" type="button" class="sign-in-button"
                @click="openAccount('sign-in', () => run(route.query.q))">Sign in to search</button>
        <SignInForm v-else @signed-in="run(route.query.q)" />
      </section>

      <section v-if="ask?.status === 'needs_clarification' && ask.candidates.length" class="card picks">
        <h2>Did you mean</h2>
        <RouterLink v-for="c in ask.candidates" :key="c.id" class="pick"
                    :to="{ name: 'search', query: { q: `${ask.question} (I mean ${c.name})` } }">{{ c.name }}</RouterLink>
      </section>

      <StatTable v-if="comparison" :columns="comparison.columns" :rows="comparison.rows" name-label="SPLIT"
                 :show-rank="false" />
      <StatTable v-if="byLeague" :columns="byLeague.columns" :rows="byLeague.rows" name-label="LEAGUE"
                 :show-rank="false" />
      <GamesTable v-if="!comparison && result && result.games.length" :result="result" />

      <StatTable v-if="ranking" :columns="ranking.columns" :rows="ranking.rows" :name-label="rankingName"
                 :show-rank="ask.ranking_kind !== 'matchup' && ask.ranking_kind !== 'player_profile'" />
      <div v-for="g in teamGames" :key="g.title" class="table-block">
        <h2 class="sub">{{ g.title }}</h2>
        <GamesTable :result="g.result" />
      </div>

      <template v-if="ask?.previous_season_result">
        <h2 class="sub">{{ ask.fallback_season }}</h2>
        <StatTable v-if="previousRanking" :columns="previousRanking.columns" :rows="previousRanking.rows"
                   :name-label="rankingName" :show-rank="ask.ranking_kind !== 'matchup' && ask.ranking_kind !== 'player_profile'" />
        <GamesTable v-else :result="ask.previous_season_result" />
      </template>

      <template v-for="(c, i) in cards" :key="i">
        <VersusCard v-if="c.type === 'versus'" :title="c.title" :teams="c.teams" :keys="['a', 'b']" :groups="c.groups"
                    :captions="c.captions" named>
          <p v-if="c.note" class="foot muted small">{{ c.note }}</p>
        </VersusCard>
        <div v-else class="table-block">
          <h2 v-if="c.title" class="sub">{{ c.title }}</h2>
          <p v-if="c.note" class="muted small">{{ c.note }}</p>
          <GamesTable v-if="c.type === 'games'" :result="c.result" />
          <StatTable v-else :columns="c.columns" :rows="c.rows" :name-label="c.nameLabel" :show-rank="c.showRank" />
        </div>
      </template>

      <details v-if="agent?.steps?.length" class="card steps">
        <summary>How the agent found this ({{ agent.steps.length }} lookups)</summary>
        <pre v-for="(step, i) in agent.steps" :key="i"><b>{{ step.tool }}</b> {{ JSON.stringify(step.args) }}
{{ step.result }}</pre>
      </details>

      <ExampleList v-if="related.length" title="Related searches" :questions="related" />
    </template>
  </div>
</template>

<style scoped>
.results { display: flex; flex-direction: column; gap: 18px; }
.sign-in-button {
  padding: 8px 20px; border: 0; border-radius: 999px; background: var(--accent); color: var(--surface);
  font: inherit; font-weight: 600; cursor: pointer;
}
.loading { display: flex; align-items: center; gap: 6px; padding: 28px; }
.loading .muted { margin-left: 10px; }
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  animation: pulse 1s infinite ease-in-out;
}
.dot:nth-child(2) { animation-delay: 0.15s; }
.dot:nth-child(3) { animation-delay: 0.3s; }
@keyframes pulse { 0%, 100% { opacity: 0.25; } 50% { opacity: 1; } }
.owner { padding: 14px 18px; }
.picks { padding: 16px 18px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.picks h2 { font-size: 16px; width: 100%; }
.pick { padding: 6px 12px; border-radius: 999px; background: var(--accent-soft); }
.sub { font-size: 16px; }
.table-block { display: flex; flex-direction: column; gap: 8px; }
.steps { padding: 14px 18px; }
.steps summary { cursor: pointer; color: var(--muted); }
.steps pre { white-space: pre-wrap; font-size: 12px; margin: 12px 0 0; color: var(--muted); }
</style>
