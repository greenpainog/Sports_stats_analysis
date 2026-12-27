<!-- The Projections tab's Player picks (/preview/<league>/<id>?tab=projections&view=players).
     Suggestions, not predictions: where the stats lean against each player's season average (near where a
     bookmaker usually sets his line), with the reasons; both teams' projected lines; and one player's every
     market with a box for the bookmaker's own line, giving both sides' chances (worked out here from the
     projection and its spread: lib/playerpicks.js). Player projections live on this tab only.
     Who's missing: the injury report's out, or "what if he's out" (?out=ids, '' for nobody): their minutes and
     output go to the teammates who play, and each number keeps what it would be if everyone played.
     Bookmakers' lines: asked for when this tab is opened (getPlayerOdds; on the user's PC only), then shown next
     to the picks and in the player's table, with the model's chance at each line.
     Blowout risk: when the team model expects a lopsided game, a share of each starter's minutes comes off. -->
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import PlayerPhoto from './PlayerPhoto.vue'
import TeamBadge from './TeamBadge.vue'
import { getPlayerOdds, getPlayerPicks } from '../lib/api.js'
import { reportName } from '../lib/injuries.js'
import { changesText } from '../lib/myinjuries.js'
import { INJURY_STATUS } from '../lib/preview.js'
import { percent } from '../lib/projection.js'
import {
  TABLE_MARKETS, allowsChips, blowoutText, counts, lineChances, marketRows, oddsByMarket, one, pickOffers,
  picksTrackText, priceText, tableRows, toggleOut,
} from '../lib/playerpicks.js'
import { leagueName } from '../lib/stats.js'

const props = defineProps({
  league: { type: String, required: true },
  id: { type: String, required: true },
  order: { type: Array, required: true }, // ['home', 'away'] in the order shown
  mine: { type: Object, default: () => ({}) }, // the reader's changes to the injury report: { add, remove }
})

const route = useRoute()
const router = useRouter()
// "What if he's out": ?out=ids ('' or a bare ?out for nobody); without it, the injury report's out.
const out = computed(() => (route.query.out === null ? '' : typeof route.query.out === 'string' ? route.query.out : null))
function setOut(value) {
  router.replace({ query: { ...route.query, out: value } })
}

const nba = computed(() => props.league === 'nba')
const loading = ref(true)
const updating = ref(false) // a what-if is loading: the last numbers stay on screen
const error = ref(null)
const data = ref(null)
let controller = null
let shownGame = null
watch([() => props.league, () => props.id, out, () => props.mine.add, () => props.mine.remove], async ([league, id, outIds]) => {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  const game = `${league}/${id}`
  if (game === shownGame && data.value) {
    updating.value = true
  } else {
    loading.value = true
    data.value = null
  }
  error.value = null
  try {
    const result = await getPlayerPicks(league, id, signal, outIds, props.mine)
    if (signal.aborted) return
    error.value = result.error ?? (result.picks === null ? 'No game with this id.' : null)
    data.value = result.picks ?? null
    shownGame = data.value ? game : null
  } catch (err) {
    if (!signal.aborted) error.value = String(err)
  } finally {
    if (!signal.aborted) {
      loading.value = false
      updating.value = false
    }
  }
}, { immediate: true })
onBeforeUnmount(() => controller?.abort())

// The bookmakers' lines, once per game opened (a what-if doesn't ask again).
const odds = ref(null)
const oddsLoading = ref(false)
let oddsController = null
watch([() => props.league, () => props.id], async ([league, id]) => {
  oddsController?.abort()
  oddsController = new AbortController()
  const { signal } = oddsController
  odds.value = null
  oddsLoading.value = true
  try {
    const found = await getPlayerOdds(league, id, signal)
    if (!signal.aborted) odds.value = found
  } catch {
    // The page works without them.
  } finally {
    if (!signal.aborted) oddsLoading.value = false
  }
}, { immediate: true })
onBeforeUnmount(() => oddsController?.abort())
const offers = computed(() => oddsByMarket(odds.value))
const READ_AT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const oddsText = computed(() => {
  if (!odds.value) return null
  if (!odds.value.lines.length) {
    return { failed: "Bookmakers' lines: the odds service didn't answer. Open the page again in a few minutes.",
      closed: "Bookmakers' lines: none were saved before this game." }[odds.value.status]
      ?? "Bookmakers' lines: none for this game's players yet."
  }
  const books = [...new Set(odds.value.lines.map((l) => l.bookmaker))].join(' and ')
  return `Bookmakers' lines: ${books}, read ${READ_AT.format(new Date(odds.value.fetched_at))}`
    + `${odds.value.status === 'failed' ? " (the odds service didn't answer just now)" : ''}. They change until tip-off.`
})

const other = (side) => (side === 'home' ? 'away' : 'home')
const teams = computed(() => (data.value ? props.order.map((side) => ({
  side, team: data.value[side].team, rows: tableRows(data.value[side]), missing: data.value[side].missing ?? [],
  opponent: data.value[other(side)].team, allows: data.value[side].opponent_allows ?? null,
  allowsChips: allowsChips(data.value[side].opponent_allows),
  blowout: blowoutText(data.value[side].blowout, data.value[side].team.name),
})) : []))
const BLOWOUT_TITLE = 'The margin is the team model\'s, from the two teams\' ratings (before who\'s missing). The more '
  + 'lopsided, the bigger the share; reserves stay as they are. On the backtest, starters in games expected to go '
  + '12+ either way had been projected over 2 minutes too many. Every projection below includes it.'
function allowsTitle(t) {
  const games = t.allows?.games ?? 0
  return `What players of each position got against ${t.opponent.name} in its ${games} game${games === 1 ? '' : 's'} `
    + 'this season (its other league counting half), next to what they usually get. A few games say little: the '
    + 'model keeps it close to "as usual" until they add up. Every projection below includes it.'
}
const missingIds = computed(() => teams.value.flatMap((t) => t.missing.map((m) => m.player.id)))
function markOut(event) {
  const id = Number(event.target.value)
  event.target.value = ''
  if (id) setOut(toggleOut(missingIds.value, id, false))
}
function missTitle(m) {
  return m.note ?? `${one(m.minutes)} projected minutes when he plays; the model hands ${one(m.handed_out)} to his `
    + 'teammates. Only a share: whoever comes in for him usually has minutes of his own, and fewer still when he '
    + 'has missed games lately (their recent games already show it).'
}
const picks = computed(() => (data.value?.picks ?? []).map((p) => ({ ...p, offers: pickOffers(
  p, data.value[p.side_key].players.find((r) => r.player.id === p.player.id),
  offers.value.get(`${p.player.id}/${p.market}`)) })))
const track = computed(() => picksTrackText(data.value?.track_record, leagueName(props.league)))

// The player whose every line is shown: the first pick's, else the first listed (kept through a what-if if he plays).
const selectedId = ref(null)
watch(data, (d) => {
  if (!d) {
    selectedId.value = null
    return
  }
  const still = props.order.some((side) => d[side].players.some((p) => p.player.id === selectedId.value))
  if (!still) selectedId.value = d.picks[0]?.player.id ?? d[props.order[0]].players[0]?.player.id ?? null
})
const selected = computed(() => {
  if (!data.value || selectedId.value == null) return null
  for (const side of props.order) {
    const row = data.value[side].players.find((p) => p.player.id === selectedId.value)
    if (row) return { side, row, team: data.value[side].team, opponent: data.value[other(side)].team }
  }
  return null
})
const lines = ref({}) // market -> the bookmaker's line typed in
watch(selectedId, () => { lines.value = {} })
const rows = computed(() => (selected.value ? marketRows(selected.value.row).map((m) => {
  const typed = lines.value[m.market]
  const priced = offers.value.get(`${selected.value.row.player.id}/${m.market}`) ?? []
  const wrote = typed !== undefined && typed !== null && typed !== ''
  const start = priced[0]?.line ?? m.averageLine // a bookmaker's line, else the one next to his season average
  const own = wrote || priced.length > 0
  const chances = lineChances(m, wrote ? typed : start)
  const favoured = chances && Math.abs(chances.over - chances.under) > 1e-9 ? (chances.over > chances.under ? 'over' : 'under') : null
  return { ...m, own, chances, favoured, start, priced }
}) : []))

const card = ref(null)
async function choose(playerId, market = null) {
  selectedId.value = playerId
  await nextTick()
  card.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  if (market) document.getElementById(`line-${market}`)?.focus({ preventScroll: true })
}
</script>

<template>
  <p v-if="loading" class="card note muted">Working out every player's projection… (the first one after an update can take half a minute)</p>
  <p v-else-if="error" class="card note error">{{ error }}</p>

  <div v-else-if="data" class="picks">
    <p class="lead muted small">
      Suggestions, not predictions. Each player's projected line, from his minutes and his output per possession,
      at this game's pace, with the missing players' minutes shared among the rest, scaled by what the opponent
      allows players of his position, and with starters' minutes trimmed when the game looks lopsided. A projection
      assumes he plays.
    </p>
    <p class="small source">
      <template v-if="data.out_from === 'page'">Your what-if: the players marked out below.
        <button type="button" class="link-button" @click="setOut(undefined)">Back to the injury report</button></template>
      <template v-else>Missing: whoever the latest injury report (per {{ reportName(league) }}) lists as out{{ changesText(mine) }}. Mark another player out,
        or put one back in, to see what changes.</template>
      <span v-if="updating" class="muted"> Updating…</span>
    </p>

    <section class="card block">
      <h2>Where the stats lean <span class="muted small">against each player's season average</span></h2>
      <p class="small muted intro">A bookmaker's line usually sits near a player's season average. These are the sides
        where his projection moved well away from it, the model's chance next to each.
        {{ offers.size ? "In grey, its chance at a bookmaker's real line: with players missing, that line has often moved too."
          : "Check them against the bookmaker's own line." }}</p>
      <p v-if="!picks.length" class="small muted">No player's projection moves far enough from his season average for a pick.</p>
      <details v-for="p in picks" :key="p.text" class="pick">
        <summary>
          <TeamBadge :team="data[p.side_key].team" :size="18" />
          <span class="strong">{{ p.text }}</span>
          <span v-if="p.offers[0]?.chance != null" class="muted small at-line">{{ percent(p.offers[0].chance) }} at {{ p.offers[0].bookmaker }}'s {{ p.offers[0].line }}</span>
          <span class="chance">{{ percent(p.probability) }}</span>
        </summary>
        <p v-for="o in p.offers" :key="o.bookmaker" class="small offer-line">
          {{ o.bookmaker }}: {{ p.side }} {{ o.line }} at {{ o.price.toFixed(2) }}<template v-if="o.chance != null">;
            the model gives that {{ percent(o.chance) }}</template></p>
        <ul class="plain small">
          <li v-for="r in p.reasons" :key="r">{{ r }}</li>
        </ul>
        <button type="button" class="link-button small" @click="choose(p.player.id, p.market)">Check the bookmaker's line</button>
      </details>
      <p v-if="oddsLoading" class="small muted foot">Asking for the bookmakers' lines…</p>
      <p v-else-if="oddsText" class="small muted foot">{{ oddsText }}</p>
      <p v-if="track" class="small muted foot">{{ track }}</p>
    </section>

    <div class="columns">
      <section v-for="t in teams" :key="t.side" class="card table-card">
        <h2><TeamBadge :team="t.team" :size="22" /> {{ t.team.name }} <span class="muted small">projected</span></h2>
        <div class="missing small">
          <span class="muted">Missing:</span>
          <span v-if="!t.missing.length" class="muted">nobody</span>
          <span v-for="m in t.missing" :key="m.player.id" class="miss" :title="missTitle(m)">
            {{ m.player.name }}
            <span v-if="m.status" class="status" :class="m.status">{{ INJURY_STATUS[m.status] ?? m.status }}</span>
            <span class="muted">{{ m.handed_out != null ? `${one(m.handed_out)} min handed out` : 'nothing moves' }}</span>
            <button type="button" class="x" :aria-label="`What if ${m.player.name} plays`" title="What if he plays"
                    @click="setOut(toggleOut(missingIds, m.player.id, true))">×</button>
          </span>
          <select class="what-if" :aria-label="`What if a ${t.team.name} player is out`" :disabled="updating" @change="markOut">
            <option value="">What if… is out?</option>
            <option v-for="r in t.rows" :key="r.player.id" :value="r.player.id">{{ r.player.name }}</option>
          </select>
        </div>
        <div v-if="t.allows" class="allows small" :title="allowsTitle(t)">
          <span class="muted">Against {{ t.opponent.name }}'s defence:</span>
          <span v-for="c in t.allowsChips" :key="c.text" class="allow" :class="c.dir">{{ c.text }}</span>
          <span v-if="!t.allowsChips.length" class="muted">about as usual</span>
          <span class="muted">({{ t.allows.games }} game{{ t.allows.games === 1 ? '' : 's' }} this season<template
            v-if="t.allows.games < 5">: a small sample</template>)</span>
        </div>
        <p v-if="t.blowout" class="blowout small" :title="BLOWOUT_TITLE">
          <span class="muted">Blowout risk:</span> {{ t.blowout }}</p>
        <div class="scroll">
          <table>
            <thead><tr>
              <th class="left">PLAYER</th><th title="Projected minutes">MIN</th>
              <th v-for="c in TABLE_MARKETS" :key="c.key">{{ c.label }}</th>
            </tr></thead>
            <tbody>
              <tr v-for="r in t.rows" :key="r.player.id" class="clickable"
                  :class="{ chosen: r.player.id === selectedId, rough: r.note || r.injury === 'out' }" @click="choose(r.player.id)">
                <td class="left">
                  <span class="who-cell"><PlayerPhoto :player="r.player" :size="24" /> {{ r.player.name }}
                    <span v-if="r.injury" class="status" :class="r.injury" :title="`On the latest injury report (per ${reportName(league)})`">{{ INJURY_STATUS[r.injury] ?? r.injury }}</span>
                    <span v-if="r.note" class="rough-mark" :title="r.note">few games</span></span>
                </td>
                <td :title="r.minutesTitle">{{ r.minutes }}<span v-if="r.moved" class="moved" :title="r.movedTitle">{{ r.moved }}</span></td>
                <td v-for="c in TABLE_MARKETS" :key="c.key" :title="r.cells[c.key].title" :class="r.cells[c.key].dir">
                  {{ r.cells[c.key].text }}<span v-if="r.cells[c.key].dir" class="arrow">{{ r.cells[c.key].dir === 'up' ? '▲' : '▼' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="foot muted small">▲ ▼ the projection is well above or below his season average{{ nba ? '' : ' (every league)' }}.
          +/− after the minutes: what the missing players change. Hover a number for its season average and what
          the opponent's defence and blowout risk change. Every projection assumes he plays. Click a player for every line.</p>
      </section>
    </div>

    <section v-if="selected" ref="card" class="card block player-card">
      <h2 class="player-head">
        <PlayerPhoto :player="selected.row.player" :size="40" />
        <RouterLink :to="{ name: 'player', params: { id: selected.row.player.id } }" class="plink">{{ selected.row.player.name }}</RouterLink>
        <span class="muted small">{{ selected.team.name }}<template v-if="selected.row.position"> · {{ selected.row.position }}</template>
          · {{ one(selected.row.minutes) }} projected minutes<template v-if="selected.row.everyone_minutes != null">
            ({{ one(selected.row.everyone_minutes) }} if everyone played)</template><template
            v-if="selected.row.blowout_minutes != null"> ({{ one(selected.row.blowout_minutes) }} off for blowout risk)</template>
          · {{ one(selected.row.season_minutes) }} a game this season
          · {{ selected.row.games }} game{{ selected.row.games === 1 ? '' : 's' }} this season</span>
      </h2>
      <p v-if="selected.row.injury" class="small warn">On the latest injury report as {{ (INJURY_STATUS[selected.row.injury] ?? selected.row.injury).toLowerCase() }}
        (per {{ reportName(league) }}). The projection assumes he plays: a bookmaker voids his lines if he doesn't.</p>
      <p v-if="selected.row.note" class="small warn">{{ selected.row.note }}</p>
      <div class="scroll">
        <table class="lines">
          <thead><tr>
            <th class="left">MARKET</th><th title="The projection">PROJ</th><th title="80% of his games land in this range">80%</th>
            <th :title="nba ? 'This season' : 'This season, every league'">SEASON</th><th class="left wide">LAST 5</th>
            <th class="left wide">VS {{ selected.opponent.name.toUpperCase() }}</th>
            <th title="The bookmaker's line">LINE</th><th>OVER</th><th>UNDER</th>
            <th v-if="offers.size" class="left">BOOKMAKERS</th>
          </tr></thead>
          <tbody>
            <tr v-for="m in rows" :key="m.market">
              <td class="left">{{ m.label }}</td>
              <td class="strong" :title="m.without_opponent != null ? `${one(m.without_opponent)} without ${selected.opponent.name}'s defence` : ''">{{ one(m.mean) }}<span
                  v-if="m.everyone_mean != null" class="was" title="If everyone played">{{ one(m.everyone_mean) }}</span></td>
              <td class="muted">{{ m.low != null ? `${m.low}–${m.high}` : '–' }}</td>
              <td>{{ one(m.season_average) }}</td>
              <td class="left wide muted">{{ counts(m.last_games) }}</td>
              <td class="left wide muted">{{ counts(m.versus) }}</td>
              <td><input :id="`line-${m.market}`" v-model="lines[m.market]" type="number" step="0.5" min="0"
                         :placeholder="m.start ?? ''" :aria-label="`Bookmaker's line: ${m.label}`" /></td>
              <td :class="{ strong: m.favoured === 'over', muted: !m.own }">{{ m.chances ? percent(m.chances.over) : '–' }}</td>
              <td :class="{ strong: m.favoured === 'under', muted: !m.own }">{{ m.chances ? percent(m.chances.under) : '–' }}</td>
              <td v-if="offers.size" class="left muted">
                <span v-for="o in m.priced" :key="o.bookmaker" class="offer">{{ o.bookmaker }} {{ priceText(o) }}</span>
                <template v-if="!m.priced.length">–</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="foot muted small">Type the bookmaker's line in a market's box: both sides' chances are the model's.
        Until you do, they're for the grey number: {{ offers.size ? "the first bookmaker's line, or without one " : '' }}the half point next to his season average. A whole-number line
        can also land exactly (a push). A small number after a projection: what it would be if everyone played.
        Hover a projection for what it would be without the opponent's defence.</p>
    </section>

    <details class="card block how">
      <summary class="small">How the player projections are made</summary>
      <ul class="plain small muted">
        <li v-for="m in data.method" :key="m">{{ m }}</li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.note { padding: 18px; margin: 0; }
.error { color: var(--loss); }
.warn { color: var(--warn); margin: 0 0 8px; }
.small { font-size: 13px; font-weight: 400; }
.strong { font-weight: 700; }
h2 { margin: 0 0 8px; font-size: 15px; font-weight: 700; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
.picks { display: flex; flex-direction: column; gap: 16px; margin-top: 12px; }
.lead, .intro { margin: 0; }
.intro { margin-bottom: 8px; }
.columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; }
.block { padding: 14px 16px; }
.plain { list-style: none; margin: 6px 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.plain li { line-height: 1.4; }
.foot { margin: 8px 0 0; }
.table-card { padding: 14px 0 8px; overflow: hidden; }
.table-card h2 { margin: 0 16px 8px; }
.table-card .foot { margin: 6px 16px 0; }

.pick { border-top: 1px solid var(--border); padding: 6px 0; }
.pick summary { cursor: pointer; font-size: 14px; display: flex; align-items: center; gap: 8px; }
.pick .at-line { margin-left: auto; text-align: right; }
.pick .at-line + .chance { margin-left: 0; }
.pick .chance { margin-left: auto; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--win); }

.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 6px 10px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); }
.left { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
tr.clickable { cursor: pointer; }
tr.clickable:hover td, tr.chosen td { background: var(--accent-soft); }
tr.rough td { color: var(--muted); }
.who-cell { display: inline-flex; align-items: center; gap: 8px; }
.status { font-size: 11px; font-weight: 700; padding: 0 6px; border-radius: 999px; border: 1px solid currentColor; }
.status.out, .status.doubtful { color: var(--loss); }
.status.questionable, .status.probable { color: var(--warn); }
.status.available, .status.listed { color: var(--muted); }
.rough-mark {
  font-size: 11px; padding: 0 6px; border-radius: 999px; background: var(--warn-soft); color: var(--warn); cursor: help;
}
.offer { display: block; }
.offer-line { margin: 6px 0 0; }
.source { margin: 0; }
.missing { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 0 16px 8px; }
.miss {
  display: inline-flex; align-items: center; gap: 6px; padding: 2px 4px 2px 10px; border-radius: 999px;
  border: 1px solid var(--border); background: var(--surface); cursor: help;
}
.x {
  border: none; background: none; color: var(--muted); cursor: pointer; font-size: 15px; line-height: 1; padding: 0 4px;
}
.x:hover, .x:focus-visible { color: var(--loss); }
.what-if {
  padding: 3px 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text);
  font: inherit; font-size: 13px;
}
.moved { font-size: 11px; color: var(--accent); margin-left: 4px; cursor: help; }
.blowout { margin: 0 16px 8px; cursor: help; }
.allows { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; margin: 0 16px 8px; cursor: help; }
.allow { padding: 1px 8px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); }
.allow.up { color: var(--win); }
.allow.down { color: var(--loss); }
.was { font-size: 11px; font-weight: 400; color: var(--muted); margin-left: 4px; }
td.up { color: var(--win); font-weight: 600; }
td.down { color: var(--loss); font-weight: 600; }
.arrow { font-size: 9px; margin-left: 3px; vertical-align: 1px; }

.player-head { font-size: 16px; }
.plink { color: inherit; text-decoration: none; }
.plink:hover, .plink:focus-visible { color: var(--accent); text-decoration: underline; }
.lines input {
  width: 72px; padding: 4px 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
  color: var(--text); font: inherit; font-size: 14px; text-align: right;
}
.lines input::placeholder { color: var(--muted); opacity: 0.7; }
.player-card { scroll-margin-top: 16px; }
.how summary { cursor: pointer; }
.link-button { border: none; background: none; padding: 0; color: var(--accent); cursor: pointer; font: inherit; }
.link-button:hover { text-decoration: underline; }

@media (max-width: 980px) {
  .columns { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  .wide { display: none; }
}
</style>
