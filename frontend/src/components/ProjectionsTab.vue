<!-- The game page's Projections tab (/preview/<league>/<id>?tab=projections).
     Suggestions, not predictions: the model's projected score, then a bookmaker's lines with both
     sides of each line, the model's chance next to the bookmaker's, and the side the stats favour
     marked (underdog or not). Next to them, the reasons to weigh that the model doesn't: this week's
     picture for each team (rest, league form, rotation, Greek players' minutes, injuries) and form
     and venue. Odds come from the "Odds to GreenStats" bookmark and stay on this PC (lib/odds.js).
     The Euroleague's and the NBA's market lines (Market lines card) come from The Odds API, whose terms allow showing them.
     Who's missing: the injury report's out, or the Player picks' "what if he's out" (?out=ids, shared with
     that view): a missing top scorer takes points off his team and adds a few to the opponent. -->
<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import TeamBadge from './TeamBadge.vue'
import { getProjection } from '../lib/api.js'
import { reportName } from '../lib/injuries.js'
import { changesText } from '../lib/myinjuries.js'
import { INJURY_STATUS } from '../lib/preview.js'
import { oddsHere } from '../lib/session.js'
import {
  PERIOD_LABELS, absenceRows, leans, marketCard, markets, percent, range80, readAt, signed, trackText, winChance,
} from '../lib/projection.js'

const props = defineProps({
  league: { type: String, required: true },
  id: { type: String, required: true },
  order: { type: Array, required: true }, // ['home', 'away'] in the order shown
  mine: { type: Object, default: () => ({}) }, // the reader's changes to the injury report: { add, remove }
})

const route = useRoute()
const router = useRouter()
// "What if he's out", shared with the Player picks: ?out=ids ('' or a bare ?out for nobody); without it, the report's out.
const out = computed(() => (route.query.out === null ? '' : typeof route.query.out === 'string' ? route.query.out : null))
function setOut(value) {
  router.replace({ query: { ...route.query, out: value } })
}

const nba = computed(() => props.league === 'nba')
const loading = ref(true)
const updating = ref(false) // a what-if is loading: the last numbers stay on screen
const error = ref(null)
const p = ref(null)
const handicap = ref('')
const total = ref('')
const checking = ref(false)

let controller = null
let lastLines = {}
async function load(lines = lastLines) {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  lastLines = lines
  try {
    const result = await getProjection(props.league, props.id, lines, signal, out.value, props.mine)
    if (signal.aborted) return
    error.value = result.error ?? (result.projection === null ? 'No projection for this game.' : null)
    if (result.projection) p.value = result.projection
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) {
      loading.value = false
      updating.value = false
      checking.value = false
    }
  }
}
watch([() => props.league, () => props.id], () => {
  loading.value = true
  p.value = null
  load({})
}, { immediate: true })
watch([out, () => props.mine.add, () => props.mine.remove], () => {
  updating.value = true
  load()
})
onBeforeUnmount(() => controller?.abort())

function check() {
  checking.value = true
  load({ handicap: handicap.value, total: total.value })
}

const names = computed(() => (p.value ? { home: p.value.home.team.name, away: p.value.away.team.name } : {}))
const game = computed(() => p.value?.periods.find((x) => x.period === 'game'))
const chance = computed(() => winChance(game.value))
const sides = computed(() => (p.value ? props.order.map((side) => ({
  side, team: p.value[side].team, rating: p.value[side], points: game.value[side],
  chance: chance.value?.[side], factors: p.value.factors?.[side] ?? [],
})) : []))
const marginText = computed(() => {
  const g = game.value
  if (!g) return ''
  const leader = g.margin >= 0 ? names.value.home : names.value.away
  return `${leader} by ${Math.abs(g.margin).toFixed(1)}`
})
const otherPeriods = computed(() => (p.value ? p.value.periods.filter((x) => x.period !== 'game') : []))
const offers = computed(() => (p.value ? p.value.offers.map((o) => {
  const list = markets(o.lines, names.value)
  return { ...o, markets: list.filter((m) => m.modelled), unpriced: list.filter((m) => !m.modelled), leans: leans(list) }
}) : []))
const market = computed(() => (p.value ? marketCard(p.value.market, names.value) : null))
const track = computed(() => trackText(p.value?.track_record))
const absences = computed(() => absenceRows(p.value, props.order))
const picksLink = computed(() => ({ query: { ...route.query, view: 'players' } }))
</script>

<template>
  <p v-if="loading" class="card note muted">Working out the projection…</p>
  <p v-else-if="error && !p" class="card note error">{{ error }}</p>

  <div v-else-if="p" class="projections">
    <p class="lead muted small">
      Suggestions, not predictions. The model gives each side of a line its chance, with a missing top scorer
      counted; the reasons it can't weigh (rest, rotation, doubtful players) are listed next to it. A side the
      stats favour can be the underdog.
    </p>

    <div class="columns">
      <div class="column">
        <section class="card block">
          <h2>Projected score <span class="muted small">from the games before tip-off</span></h2>
          <div class="score-row" :class="{ wide: nba }">
            <div v-for="(s, i) in sides" :key="s.side" class="score-side" :class="i ? 'second' : 'first'">
              <TeamBadge :team="s.team" :size="40" />
              <span class="score-text">
                <span class="team">{{ s.team.name }}</span>
                <span v-if="s.chance != null" class="muted small">wins {{ percent(s.chance) }}</span>
              </span>
              <span class="points">{{ s.points.toFixed(1) }}</span>
            </div>
          </div>
          <dl class="facts">
            <div><dt>Margin</dt><dd>{{ marginText }} <span v-if="game.margin_sd" class="muted small">80%: {{ signed(game.margin - 1.2816 * game.margin_sd, 0) }} to {{ signed(game.margin + 1.2816 * game.margin_sd, 0) }} for {{ names.home }}</span></dd></div>
            <div><dt>Total</dt><dd>{{ game.total.toFixed(1) }} <span v-if="game.total_sd" class="muted small">80%: {{ range80(game.total, game.total_sd) }}</span></dd></div>
            <div><dt>Possessions</dt><dd>{{ p.possessions.toFixed(1) }}</dd></div>
          </dl>
          <div class="absences small">
            <p class="source">
              <template v-if="p.out_from === 'page'">Missing: your what-if from Player picks.
                <button type="button" class="link-button" @click="setOut(undefined)">Back to the injury report</button></template>
              <template v-else>Missing: whoever the latest injury report (per {{ reportName(league) }}) lists as out{{ changesText(mine) }}.</template>
              <RouterLink :to="picksLink" class="source-link change">Change who's out on Player picks</RouterLink>
              <span v-if="updating" class="muted"> Updating…</span>
            </p>
            <div v-for="t in absences.teams" :key="t.side" class="missing">
              <span class="who"><TeamBadge :team="t.team" :size="16" /> {{ t.team.name }}:</span>
              <span v-if="!t.chips.length" class="muted">nobody missing</span>
              <span v-for="c in t.chips" :key="c.key" class="miss" :title="c.title">
                {{ c.name }}
                <span v-if="c.status" class="status" :class="c.status">{{ INJURY_STATUS[c.status] ?? c.status }}</span>
                <span v-if="c.unpriced" class="muted">no line ·</span>
                <span :class="c.counts ? 'down' : 'muted'">{{ c.text }}</span>
              </span>
            </div>
            <p v-if="absences.without" class="muted">
              Without counting them: {{ names.home }} {{ absences.without.home.toFixed(1) }}, {{ names.away }}
              {{ absences.without.away.toFixed(1) }} (margin {{ signed(absences.without.margin) }} for {{ names.home }},
              total {{ absences.without.total.toFixed(1) }}). Only a top scorer's absence moves the score; hover a
              name for why.
            </p>
          </div>
          <div v-if="otherPeriods.length" class="scroll">
            <table class="periods">
              <thead><tr><th class="left">PERIOD</th><th v-for="s in sides" :key="s.side">{{ s.team.name }}</th><th>TOTAL</th></tr></thead>
              <tbody>
                <tr v-for="x in otherPeriods" :key="x.period">
                  <td class="left">{{ PERIOD_LABELS[x.period] }}</td>
                  <td v-for="s in sides" :key="s.side">{{ x[s.side].toFixed(1) }}</td>
                  <td>{{ x.total.toFixed(1) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="ratings">
            <div v-for="s in sides" :key="s.side" class="rating">
              <p class="team-line"><TeamBadge :team="s.team" :size="18" /> {{ s.team.name }}</p>
              <p class="small">Scores {{ s.rating.offence }}, allows {{ s.rating.defence }} per 100 possessions
                <span class="muted">({{ s.rating.games }} games)</span></p>
              <ul v-if="s.rating.edges.length" class="plain small muted">
                <li v-for="e in s.rating.edges" :key="e">{{ e }}</li>
              </ul>
            </div>
          </div>
        </section>

        <section class="card block">
          <h2>This week's picture <span class="muted small">reasons to weigh, not in the model</span></h2>
          <div class="pair">
            <div v-for="s in sides" :key="s.side" class="pair-col">
              <p class="team-line"><TeamBadge :team="s.team" :size="18" /> {{ s.team.name }}</p>
              <ul v-if="s.factors.length" class="plain small">
                <li v-for="f in s.factors" :key="f">{{ f }}</li>
              </ul>
              <p v-else class="muted small">Nothing to note.</p>
            </div>
          </div>
        </section>

        <section v-if="p.context.length" class="card block">
          <h2>Form and venue <span v-if="!nba" class="muted small">every league</span></h2>
          <ul class="plain small">
            <li v-for="c in p.context" :key="c">{{ c }}</li>
          </ul>
        </section>
      </div>

      <div class="column">
        <section v-if="market" class="card block odds">
          <h2>Market lines <span class="muted small">{{ market.books }} bookmaker{{ market.books === 1 ? '' : 's' }} ·
            read {{ readAt(market.fetchedAt) }}</span></h2>
          <div class="scroll">
            <table>
              <thead><tr><th class="left">THE STATS FAVOUR</th><th>PRICE</th>
                <th title="The model's chance">STATS</th><th title="The bookmakers' chance, their margin taken out">BOOK</th></tr></thead>
              <tbody>
                <tr v-for="l in market.leans" :key="l.key">
                  <td class="left lean">
                    <span class="strong">{{ l.text }} <span v-if="l.underdog" class="tag">underdog</span></span>
                    <span class="muted small">{{ l.title }}<template v-if="l.books"> · {{ l.books }}
                      bookmaker{{ l.books === 1 ? '' : 's' }}</template></span>
                  </td>
                  <td>{{ l.price.toFixed(2) }}</td>
                  <td :class="{ up: l.edge > 0 }">{{ percent(l.probability) }}</td>
                  <td class="muted">{{ percent(l.fair) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="foot muted small">The market line is the handicap and total the most bookmakers offer, at their
            median price (the winner: each team's median price). Green: the stats give that side more than the
            bookmakers do.</p>
          <div v-if="market.record" class="record">
            <h3>How often the favoured side won</h3>
            <div class="scroll">
              <table>
                <thead><tr><th class="left" title="How often the side the stats favoured won">WON</th><th>ALL</th><th title="1 staked on each line at its median price">RETURN</th>
                  <th title="The stats gave it more than the bookmakers did">GREEN</th><th title="1 staked on each green line at its median price">RETURN</th></tr></thead>
                <tbody>
                  <tr v-for="r in market.record.rows" :key="r.key" :class="{ strong: r.key === 'all' }">
                    <td class="left">{{ r.label }}</td>
                    <td>{{ r.favoured?.text ?? '–' }}</td><td class="muted">{{ r.favoured?.returned ?? '–' }}</td>
                    <td>{{ r.green?.text ?? '–' }}</td><td class="muted">{{ r.green?.returned ?? '–' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="foot muted small">{{ market.record.season }}, {{ market.record.games }} finished
              game{{ market.record.games === 1 ? '' : 's' }}, each on its last lines read before tip-off.<template
                v-if="market.record.small"> A small sample: it says little yet.</template><template
                v-if="market.record.replayed"> For {{ market.record.replayed }} of them the stats' chance was worked
              out afterwards, from the games before the reading.</template> Return: 1 staked on every line.</p>
          </div>
          <details class="market">
            <summary>Each bookmaker <span class="muted small">{{ market.bookmakers.length }}</span></summary>
            <ul class="plain small books">
              <li v-for="b in market.bookmakers" :key="b.name">
                <span class="strong">{{ b.name }}:</span> <span class="muted">{{ b.text }}</span>
              </li>
            </ul>
          </details>
          <p class="foot muted small">Lines: {{ market.source }}. 21+ · Gambling can be addictive: play responsibly ·
            ΕΟΠΑΕ helpline 1114.</p>
        </section>

        <section v-for="o in offers" :key="o.source_url + o.fetched_at" class="card block odds">
          <h2>{{ o.bookmaker }} odds <span class="muted small">read {{ readAt(o.fetched_at) }} ·
            <a :href="o.source_url" target="_blank" rel="noopener noreferrer" class="source-link">page ↗</a></span></h2>

          <h3>Main lines: where the stats lean</h3>
          <div class="scroll">
            <table>
              <thead><tr><th class="left">THE STATS FAVOUR</th><th>PRICE</th>
                <th title="The model's chance">STATS</th><th title="The bookmaker's chance, its margin taken out">BOOK</th></tr></thead>
              <tbody>
                <tr v-for="l in o.leans" :key="l.key">
                  <td class="left lean">
                    <span class="strong">{{ l.text }} <span v-if="l.underdog" class="tag">underdog</span></span>
                    <span class="muted small">{{ l.title }}</span>
                  </td>
                  <td>{{ l.price.toFixed(2) }}</td>
                  <td :class="{ up: l.edge > 0 }">{{ percent(l.probability) }}</td>
                  <td class="muted">{{ percent(l.fair) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="foot muted small">The main line is the one the bookmaker prices closest to even. Green: the stats
            give that side more than the bookmaker does.</p>

          <h3>Every line</h3>
          <details v-for="m in o.markets" :key="m.key" class="market">
            <summary>{{ m.title }} <span class="muted small">{{ m.rows.length }} line{{ m.rows.length === 1 ? '' : 's' }}</span></summary>
            <div class="scroll">
              <table class="lines">
                <tbody>
                  <tr v-for="r in m.rows" :key="r.key" :class="{ main: r === m.main }">
                    <template v-for="(s, i) in r.sides" :key="i">
                      <td class="left" :class="{ strong: r.favoured === i }">{{ s.text }}</td>
                      <td :class="{ strong: r.favoured === i }">{{ s.price.toFixed(2) }}</td>
                      <td :class="{ up: r.favoured === i && s.probability > s.fair }">{{ percent(s.probability) }}</td>
                    </template>
                  </tr>
                </tbody>
              </table>
            </div>
          </details>
          <details v-if="o.unpriced.length" class="market">
            <summary class="muted">{{ o.unpriced.length }} market{{ o.unpriced.length === 1 ? '' : 's' }} with no model chance
              <span class="small">(the model doesn't project these periods in this league)</span></summary>
            <p class="small muted">{{ o.unpriced.map((m) => m.title).join(' · ') }}</p>
          </details>
        </section>

        <section v-if="!offers.length && oddsHere" class="card block">
          <h2>Bookmaker odds</h2>
          <p class="small muted">No odds for this game yet. On the bookmaker's page for this game, click the
            <strong>Odds to GreenStats</strong> bookmark; its lines then show here, both sides each with the model's chance.
            Odds stay on this PC. <RouterLink :to="{ name: 'odds-import' }" class="source-link">Set up the bookmark</RouterLink></p>
        </section>

        <section class="card block">
          <h2>Check a line <span class="muted small">any bookmaker's</span></h2>
          <form class="check" @submit.prevent="check">
            <label>Handicap for {{ names.home }}
              <input v-model="handicap" type="number" step="0.5" min="-60" max="60" placeholder="e.g. -5.5" />
            </label>
            <label>Total points
              <input v-model="total" type="number" step="0.5" min="50" max="300" :placeholder="nba ? 'e.g. 228.5' : 'e.g. 162.5'" />
            </label>
            <button type="submit" :disabled="checking || (handicap === '' && total === '')">{{ checking ? 'Checking…' : 'Check' }}</button>
          </form>
          <p v-if="error" class="error small">{{ error }}</p>
          <div v-for="c in p.line_checks" :key="c.kind + c.line" class="checked">
            <p class="strong">{{ c.favoured }}</p>
            <p class="small muted">{{ c.sides.map((s) => `${s.text}: ${percent(s.probability)}`).join(' · ') }}</p>
          </div>
        </section>

        <details class="card block how">
          <summary class="small">How the projection is made</summary>
          <p v-if="track" class="small">{{ track }}</p>
          <ul class="plain small muted">
            <li v-for="m in p.method" :key="m">{{ m }}</li>
          </ul>
        </details>
      </div>
    </div>
  </div>
</template>

<style scoped>
.books li { margin: 4px 0; }
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.small { font-size: 13px; font-weight: 400; }
.strong { font-weight: 700; }
h2 { margin: 0 0 8px; font-size: 15px; font-weight: 700; display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
h3 { margin: 12px 0 4px; font-size: 13px; font-weight: 600; color: var(--muted); }
.projections { display: flex; flex-direction: column; gap: 12px; }
.lead { margin: 0; }
.columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; }
.column { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.block { padding: 14px 16px; }
.plain { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.plain li { line-height: 1.4; }
.foot { margin: 6px 0 0; }
.source-link { color: inherit; }
.source-link:hover { color: var(--accent); }

.score-row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 4px 0 10px; }
.score-side { display: flex; align-items: center; gap: 10px; min-width: 0; }
.score-side.second { flex-direction: row-reverse; text-align: right; }
.score-row.wide .score-side { flex-wrap: wrap; row-gap: 4px; }
.score-row.wide .score-text { flex: 1; }
.score-row.wide .points { flex-basis: 100%; margin: 0; }
.score-row.wide .team { white-space: normal; }
.score-text { display: flex; flex-direction: column; min-width: 0; }
.team { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.points { font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; margin-left: auto; }
.score-side.second .points { margin-left: 0; margin-right: auto; }
.facts { margin: 0; display: flex; flex-direction: column; }
.facts div { display: flex; justify-content: space-between; gap: 16px; padding: 7px 0; border-top: 1px solid var(--border); }
.facts dt { color: var(--muted); font-size: 14px; }
.facts dd { margin: 0; font-weight: 600; text-align: right; display: flex; flex-direction: column; align-items: flex-end; }
.ratings, .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 10px; }
.rating p, .pair-col p { margin: 0 0 4px; }
.team-line { display: flex; align-items: center; gap: 6px; font-weight: 600; font-size: 14px; }
.pair-col, .rating { min-width: 0; }

.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 6px 8px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); }
.left { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
.periods { margin-top: 8px; }
.absences { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px; }
.absences p { margin: 0; }
.change { margin-left: 6px; text-decoration: underline; }
.missing { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.who { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; }
.miss { display: inline-flex; align-items: center; gap: 5px; padding: 1px 8px; border: 1px solid var(--border); border-radius: 999px; }
.down { color: var(--loss); font-weight: 700; }
.status { font-size: 11px; font-weight: 700; padding: 0 6px; border-radius: 999px; border: 1px solid currentColor; }
.status.out, .status.doubtful { color: var(--loss); }
.status.questionable, .status.probable { color: var(--warn); }
.status.available, .status.listed { color: var(--muted); }
.link-button { border: none; background: none; padding: 0; color: var(--accent); cursor: pointer; font: inherit; }
.link-button:hover { text-decoration: underline; }
.up { color: var(--win); font-weight: 700; }
.lean { display: flex; flex-direction: column; white-space: normal; }
.tag {
  font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 999px; border: 1px solid var(--accent);
  color: var(--accent); text-transform: uppercase; letter-spacing: 0.03em; margin-left: 4px;
}
.record th, .record td { padding-left: 4px; padding-right: 4px; }
.market { border-top: 1px solid var(--border); padding: 6px 0; }
.market summary { cursor: pointer; font-size: 14px; }
.market .plain { margin: 6px 0 4px; }
.lines tr.main td { background: var(--accent-soft); }
.lines td:nth-child(3) { border-right: 1px solid var(--border); }

.check { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px; }
.check label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--muted); }
.check input {
  width: 130px; padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
  color: var(--text); font: inherit; font-size: 14px;
}
.check button {
  padding: 7px 16px; border-radius: 999px; border: 1px solid var(--accent); background: var(--accent);
  color: var(--surface); font-weight: 600; cursor: pointer;
}
.check button:disabled { opacity: 0.5; cursor: default; }
.checked { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border); }
.checked p { margin: 0 0 2px; }
.how summary { cursor: pointer; }
.how p { margin: 8px 0; }

@media (max-width: 980px) {
  .columns { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  .ratings, .pair { grid-template-columns: 1fr; }
}
</style>
