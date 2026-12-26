<!-- One league table (or one EuroCup group). Rows in a playoff or play-in place get a
     colored edge; the legend under the table says what each color means. A team's name
     opens its page in this league; `highlight` (a team id, or a list of them) marks rows. -->
<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { record, signed, zone, ZONE_LABELS, zonesOf } from '../lib/league.js'
import { formatAverage, hasPages } from '../lib/stats.js'
import TeamBadge from './TeamBadge.vue'

const props = defineProps({
  competition: { type: String, required: true },
  teams: { type: Array, required: true }, // StandingRow from GET /standings
  title: { type: String, default: '' },
  highlight: { type: [Number, Array], default: null },
  season: { type: String, default: null }, // an older season: its playoff places, and links to its team pages
})

const marked = (id) => (Array.isArray(props.highlight) ? props.highlight.includes(id) : id === props.highlight)

const leaguePoints = computed(() => props.teams.some((t) => t.league_points != null))
const conference = computed(() => props.teams.some((t) => t.games_behind != null)) // the NBA
const zones = computed(() => zonesOf(props.competition, props.season))
</script>

<template>
  <section class="card standings">
    <h3 v-if="title">{{ title }}</h3>
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th class="rank" title="Rank">#</th>
            <th class="team">TEAM</th>
            <th title="Games played">GP</th>
            <th title="Wins">W</th>
            <th title="Losses">L</th>
            <th v-if="leaguePoints" title="League points: 2 per win, 1 per loss">PTS</th>
            <th class="wide" title="Win percentage">WIN%</th>
            <th v-if="conference" title="Games behind the conference's first">GB</th>
            <th :title="conference ? 'Point difference' : 'Point difference (overtime points left out, as in the official tables)'">+/-</th>
            <th class="wide" title="Home record">HOME</th>
            <th class="wide" title="Away record">AWAY</th>
            <th v-if="conference" class="wide" title="Record against its own conference">CONF</th>
            <th class="text" title="Last 5 games, oldest first">LAST 5</th>
            <th title="Current streak">STRK</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in teams" :key="t.team.id" :class="[zone(competition, t.rank, season), { mine: marked(t.team.id) }]">
            <td class="rank">{{ t.rank }}</td>
            <td class="team">
              <div class="team-cell">
                <TeamBadge :team="t.team" :size="24" />
                <RouterLink v-if="hasPages(competition)" class="name" :title="t.team.name"
                            :to="{ name: 'team', params: { id: t.team.id }, query: { league: competition, season: season ?? undefined } }">{{ t.team.name }}</RouterLink>
                <span v-else class="name" :title="t.team.name">{{ t.team.name }}</span>
              </div>
            </td>
            <td>{{ t.played }}</td>
            <td class="strong">{{ t.wins }}</td>
            <td>{{ t.losses }}</td>
            <td v-if="leaguePoints" class="strong">{{ t.league_points }}</td>
            <td class="wide">{{ formatAverage(t.win_pct) }}</td>
            <td v-if="conference">{{ t.games_behind || '–' }}</td>
            <td :class="t.point_diff > 0 ? 'pos' : t.point_diff < 0 ? 'neg' : ''">{{ signed(t.point_diff) }}</td>
            <td class="wide">{{ record(t.home_wins, t.home_losses) }}</td>
            <td class="wide">{{ record(t.away_wins, t.away_losses) }}</td>
            <td v-if="conference" class="wide">{{ record(t.conference_wins, t.conference_losses) }}</td>
            <td class="text">
              <span class="form" :aria-label="t.last_games.join(' ')">
                <span v-for="(r, i) in t.last_games" :key="i" class="dot" :class="r === 'W' ? 'w' : 'l'">{{ r }}</span>
              </span>
            </td>
            <td :class="t.streak.startsWith('W') ? 'pos' : 'neg'">{{ t.streak }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="zones.length" class="legend muted">
      <span v-for="z in zones" :key="z"><span class="swatch" :class="z" />{{ ZONE_LABELS[z] }}</span>
    </p>
  </section>
</template>

<style scoped>
.standings { padding: 12px 0 6px; overflow: hidden; }
h3 { font-size: 15px; margin: 0 16px 6px; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
th, td { padding: 8px 10px; text-align: right; white-space: nowrap; }
th { font-size: 12px; font-weight: 600; color: var(--muted); cursor: default; }
tbody tr { border-top: 1px solid var(--border); }
.rank { width: 1%; text-align: center; color: var(--muted); box-shadow: inset 3px 0 0 transparent; }
tr.playoffs .rank { box-shadow: inset 3px 0 0 var(--accent); }
tr.play-in .rank { box-shadow: inset 3px 0 0 var(--warn); }
.team { text-align: left; }
.team-cell { display: flex; align-items: center; gap: 8px; min-width: 180px; max-width: 280px; }
.name { overflow: hidden; text-overflow: ellipsis; font-weight: 500; color: inherit; text-decoration: none; }
a.name:hover, a.name:focus-visible { color: var(--accent); text-decoration: underline; }
tr.mine td { background: var(--accent-soft); }
tr.mine .name { font-weight: 700; }
.text { text-align: left; }
.strong { font-weight: 700; }
.pos { color: var(--win); }
.neg { color: var(--loss); }
.form { display: inline-flex; gap: 3px; }
.dot {
  display: grid; place-items: center; width: 18px; height: 18px; border-radius: 4px;
  font-size: 10px; font-weight: 700; color: #fff;
}
.dot.w { background: var(--win); }
.dot.l { background: var(--loss); }
.legend { display: flex; gap: 16px; margin: 8px 16px 4px; font-size: 12px; }
.legend > span { display: inline-flex; align-items: center; gap: 6px; }
.swatch { width: 10px; height: 10px; border-radius: 2px; }
.swatch.playoffs { background: var(--accent); }
.swatch.play-in { background: var(--warn); }
@media (max-width: 640px) {
  .wide { display: none; }
}
</style>
