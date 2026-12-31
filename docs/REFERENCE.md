# Reference

The details behind the [README](../README.md): every endpoint and filter, the stats, the
database, and how each source is loaded and kept up to date.

## Commands

```powershell
python ask.py "Olympiacos turnovers vs Panathinaikos last 5"
python ask.py "Olympiacos assists vs Panathinaikos" --source db
python analysis_runner.py "Total rebounds" --team-a Olympiacos --team-b Panathinaikos --last-n 5
python analysis_runner.py --list-stats

# Load one Euroleague game (season = start year). Responses are cached in data/raw/.
python -m ingestion.euroleague --season 2024 --game 1
python -m ingestion.euroleague --season 2024    # whole season (~11 min the first time)

# Play-by-play: fetch it for loaded games that lack it, then store events and stints
python -m ingestion.euroleague --play-by-play
python -m ingestion.euroleague --play-by-play --cached-only --rebuild-stints   # rebuild from data/raw/

# Run the tests
python -m pytest

# Start the API, then open http://127.0.0.1:8000/docs
uvicorn api.main:app --reload
```

Example API request (`POST /query`):

```json
{"stats": ["fg3_pct"], "player": "Jerian Grant", "opponent": "Real Madrid", "venue": "away"}
```

Plain-language questions (`POST /ask`) need an OpenAI key in `.env`:

```json
{"question": "Jerian Grant's 3P% against Real Madrid away"}
```

The LLM only fills in a `QuerySpec` (OpenAI Structured Outputs). The spec is validated by
Pydantic, with one retry that sends the errors back to the model, and then runs exactly like
`POST /query`. The LLM never writes SQL. The response `status` is `answered`, `unanswerable`,
`needs_clarification` (unknown or ambiguous name, with candidates), `invalid`, or `error` (503).

**The agent (`POST /agent`)** answers questions that need several lookups, and follow-ups:

```json
{"question": "Is Panathinaikos rebounding better in its last 6 games than over the season?"}
{"question": "And Zalgiris?", "conversation_id": "<from the first response>"}
```

The response has `answer`, `conversation_id`, `check` and `steps` (each tool call with its
arguments and result, nulls left out). `status` is `answered`, or `error` (503) when the OpenAI
call fails.
- **Tools** (`agent/tools.py`): `query_stats` (a `QuerySpec`, compare included, plus `opponent_stats`: what a team's opponents did in the same games, and `show_games`: every game on its own line for the LLM too; the page always lists the games of one player or team, and of each side of a "last N games" comparison), `team_rankings`,
  `matchup`, `player_rankings`, `player_profile`, `lineup_rankings`, `resolve_name` and `team_roster`. Each reuses
  the matching endpoint's Pydantic model, so a tool call is validated like a request. Problems come
  back to the LLM as text starting with `Error:`, so it can fix its call.
- **Graph** (`agent/graph.py`): agent → tools → agent while the LLM asks for tools, at most 6 tool
  calls per question. Past that, the LLM answers without tools from what it has.
- **Number check** (`agent/verify.py`):
  - Every number in the answer must be in a tool result or the question.
  - Seasons and dates are skipped. A difference counts only when both of its numbers are in the
    answer.
  - `check` is `passed`, `fixed` (passed after one retry) or `fallback` (the raw tool results are
    returned instead).
  - It doesn't check numbers written as words, or a real number attached to the wrong player.
- **Conversations:**
  - Kept by `conversation_id` (made for you when left out) in `agent/conversations.py`: on Azure,
    one JSON file per conversation in the private `conversations` blob container
    (`SPORTS_CONVERSATIONS_URL`), so follow-ups survive restarts and deleted after 30 days; on a
    PC, in memory (lost on restart).
  - Only the last 5 questions are kept, and the LLM sees those.
  - If storage can't be reached, the question is still answered, just without the earlier ones.
- **Compare sides must ask for different games** once the top-level filters are added. A `last_n`
  at the top level applies to every side, so a "season vs last 6" compare puts `last_n` only in
  its own side. This rule also applies to `POST /query` and `/ask`.

Evaluate the agent (real model, about 0.5M tokens per full run):

```powershell
python -m eval.run_agent_eval --check-gold   # no LLM: every reference query runs
python -m eval.run_agent_eval                # pass/fail per question, number check, tool calls, time
python -m eval.run_agent_eval --only a04,a12
```

Evaluate the parser on the question set with hand-written gold specs:

```powershell
python -m eval.run_eval --check-gold   # no LLM: every gold spec is valid and runs
python -m eval.run_eval                # accuracy overall and per category, plus failures
python -m eval.run_eval --file eval/heldout_questions.jsonl   # questions written separately from the prompt
```

To compare conditions for the same subject, add `compare` with 2-4 sides. Shared filters stay
at the top level, and each side lists only what differs:

```json
{"stats": ["turnovers"], "team": "Panathinaikos", "season": "2026-27",
 "compare": [{"label": "without Nunn", "without_player": "Nunn"},
             {"label": "with Nunn", "with_player": "Nunn"}]}
```

The response has the result for the shared filters plus `comparison`, one result per side.

`player_threshold` keeps only games where a player's own number in that game was in a range
(`min`/`max`, both inclusive). Games that player missed never count. It works for any per-game
stat and inside compare sides:

```json
{"stats": ["total_rebounds"], "team": "Panathinaikos",
 "player_threshold": {"player": "Lessort", "stat": "minutes", "min": 30}}
```
`against_player` keeps only games where that player played for the other team (`with_player`
counts either team, so teammates too). `seasons` takes several seasons at once, instead of `season`:

```json
{"stats": ["points"], "player": "Mitoglou", "against_player": "Milutinov",
 "seasons": ["2025-26", "2026-27"]}
```
`"stats": ["box_score"]` is a box score's whole line (minutes, points, shooting, rebounds, assists, steals, turnovers,
blocks, fouls, plus-minus, PIR), what "his stats" and "full stats" mean. What a league doesn't record is left out.

`opponent_is` keeps only games against teams whose own number is above or below a value ("against teams with pace
lower than 74"), each opponent judged in that game's league and season, season to date
([`analysis/opponent_is.py`](../analysis/opponent_is.py)). The notes name those opponents with their numbers and
give the same query against everyone:

```json
{"stats": ["fg3_made", "ft_made"], "team": "PAOK", "competition": "all", "season": "2026-27",
 "opponent_is": [{"stat": "pace", "op": "<", "value": 74}]}
```

`similar_to` keeps only games against a team and the teams most like it on 1-4 team stats
(`side: "opponent"` for what a team allows). Code picks them, not the LLM
([`analysis/similar.py`](../analysis/similar.py)):

```json
{"stats": ["fg3_attempted"], "player": "Carlik Jones", "season": "2026-27",
 "similar_to": {"team": "Virtus", "stats": [{"stat": "pace"},
                                            {"stat": "fg3_attempted", "side": "opponent"}]}}
```

- **How "like" is measured:** every team gets its value for each stat (the query's season to
  date; with no season, the latest loaded one). Each gap to the named team is divided by that
  stat's standard deviation across the league, so a stat with a wide spread doesn't decide alone,
  and the gaps are combined into one distance. The `count` closest teams (default 5, 2-10) count,
  plus the named team itself.
- **Never picked:** a team subject itself, and a player's own teams that season.
- **The notes say:** the teams with their numbers, closest first; when the subject hasn't played
  the named team in these games; SMALL SAMPLE under 5 games; and the same query without
  `similar_to`, for comparison.

`/ask` builds these from questions like "Panathinaikos turnovers when Nunn is out vs playing".

**This season by default.** `/rankings`, `/matchup`, `/player-rankings`, `/player-profile` and
`/lineups` use this season (the competition's latest loaded one) when the request sets no
`season`, `seasons` or `last_n`, the same as questions sent to `/ask`. Add `?all_seasons=true`
to the URL to rank over every loaded season.

**Team rankings.** `POST /rankings` ranks every team on each stat (every team stat when `stats`
is left out). `POST /matchup` puts two teams side by side with their league rank for every stat:

```json
{"team_a": "Panathinaikos", "team_b": "Virtus", "season": "2026-27"}
```
Filters: `season`, `phase`, `venue`, `result` (`won`/`lost`), `max_margin` (5 = games decided by
5 or fewer), `last_n` (each team's own last N), `per` (`game`/`total`), and `side: "opponent"` for
what teams allowed. Rank 1 is always the highest value, also for turnovers, fouls and points
allowed; teams with the same shown value share a rank.

Advanced team stats (`analysis/advanced.py`), computed from summed box-score totals:
`possessions`, `pace` (per 40 minutes, so overtime doesn't inflate it), `off_rating`,
`def_rating`, `net_rating` (per 100 possessions), `efg_pct`, `ts_pct`, `tov_pct`, `oreb_pct`,
`dreb_pct`, `ft_rate` (FTA/FGA), `fg3a_rate`, `ast_pct` (assisted share of made shots), `ast_to`,
`stl_pct` and `blk_pct`. Possessions = FGA − OREB + TOV + 0.44 × FTA, averaged over both teams.
`forced_turnovers` and `forced_tov_pct` are the opponents' turnovers (per game) and turnover %,
so "forced turnovers and steals" can be ranked together with side `team`.
Other sites use slightly different possession formulas, so their numbers can differ a little.

**Shot-list stats** (teams and players, per game): `paint_points`, `paint_fg_made`,
`paint_fg_attempted`, `paint_fg_pct`, `fastbreak_points`, `second_chance_points`,
`points_off_turnovers`, and `pts_from_paint_pct`. They come from each game's shot list (the
Euroleague "Points" endpoint). The paint is worked out from the shot coordinates (the FIBA paint,
4.9 m × 5.8 m), not from the source's zone letters, which don't line up with it. A game's shot list
must have the box score's made shots and free throws. 3 of 842 games don't, and they have no
shot-list stats. 10 more are missing one missed attempt, which only affects `paint_fg_attempted`.

**Quarter points, coaches and referees** (Euroleague and EuroCup, from each game's header):
- **Quarter and half points:** `points_q1` … `points_q4`, `points_first_half` and
  `points_second_half`, for teams in `/query` and team rankings (`side: "opponent"` for points
  allowed).
  - The header's quarter scores are running totals, so each quarter's own points are stored as
    `points` rows with period `q1`–`q4`; overtime is period `ot`, which the halves leave out.
  - Averages count only games with recorded quarter scores.
  - A player's quarter and half points are counted from his scoring events in the play-by-play
    (every game with play-by-play counts, with 0 for a quarter he didn't score in).
- **`coach`** keeps games where the subject's own team (a player's team in that game) was coached
  by that person.
- **`referee`** keeps games that person refereed.
- **Name lookup:** both take a full name, a surname, a close spelling or a first name alone
  ("Zeljko"). A shared surname ("Obradovic") returns candidates.
  - Four one-off spellings of a coach are merged in `STAFF_NAME_FIXES` (`ingestion/euroleague.py`).
- **The agent's `team_roster` tool** names each season's head coach.
- **Reloading from the cache:** `python -m ingestion.euroleague --season 2026 --cached-only`
  reloads a season from `data/raw/` without any request (e.g. after a loader change).

**On-floor filters** (Euroleague and EuroCup, from the stints described under Database):
- **`on_floor_with`** lists teammates who must be on the floor at the same time as the subject;
  **`on_floor_without`** teammates who must be off it (on the bench or not playing). Up to 4 names.
  `with_player` / `without_player` stay whole games.
- **Stats:** `minutes`, `plus_minus`, `points_for` and `points_against` (the team's points scored
  and allowed in that time), `possessions` (its per-40 value is the pace) and `off_rating`,
  `def_rating`, `net_rating` (points per 100 possessions, from summed points over summed
  possessions) come from the stints; ratings aren't available in clutch time; the subject's own box-score stats in that time
  (points, shots and percentages, rebounds, assists, steals, turnovers, blocks, fouls) are counted
  from the events. Each summary has the total, the average over games with on-floor time, and
  `value` = per 40 minutes. `points_for` / `points_against` without on-floor filters are the
  subject's own time on the floor.
- **Which games:** the other filters (`last_n` too) choose the games first; then only games where
  the condition held for some time count. Games with no play-by-play yet, or whose substitutions
  don't add up to five players (`pbp_checks.problems`), are left out and listed in `notes`.
- A named player who never played for the subject's team in those games is an error, so "without
  him" can't silently mean every minute.
- A compare covers "with X vs without X but with Y" in one spec:

```json
{"stats": ["minutes", "plus_minus"], "player": "Tavares", "season": "2026-27",
 "compare": [{"label": "with Campazzo", "on_floor_with": ["Campazzo"]},
             {"label": "Campazzo on the bench", "on_floor_without": ["Campazzo"]}]}
```

**Clutch** (`"clutch": true`, Euroleague and EuroCup): the last 5 minutes of the 4th quarter and of
every overtime, while the score is within 5 points (before each event). Stats are counted from the
events in that time, plus `plus_minus`, `points_for` and `points_against`; clutch minutes aren't
available. Only games with clutch time count (for a player, clutch time on the floor), so
`win_pct` is the record in clutch games. It combines with every other filter, on-floor ones too.

**Lineups** (`POST /lineups`, Euroleague and EuroCup): a team's duos (`size` 2), trios (3), 4-man
groups or 5-man lineups, ranked by how they did on the floor together (`analysis/lineups.py`).
- A group is on the floor together in every stint that holds all its players, so its minutes,
  points scored and allowed are sums over those stints.
- `sort`: `net_rating` (default: points scored minus allowed per 100 possessions together),
  `off_rating`, `def_rating` (with `order: "lowest"` for the best defense), `net_per_40`
  (plus-minus per 40 minutes), `plus_minus`, `minutes` ("most used"), `points_for_per_40` or
  `points_against_per_40`. `with_players` keeps only groups that include those players ("best duo with X").
- **No minimum-minutes cutoff.** Every group that shared the floor is listed. Groups under 40
  minutes together are flagged `small_sample` (`[SMALL SAMPLE ...]` in the text): a +4 in 3
  minutes is +53 per 40 and says little.
- **Real minutes first.** Groups with at least 40 (duos), 25 (trios), 15 (4-man) or 10 (5-man)
  minutes together are ranked first and the shorter ones follow, each part in the asked order, so
  "best lineup" isn't a 1-minute fluke. A note says so when it changes the order. Sorting by
  `minutes` has no such split.
- **Possessions** per stint are estimated from its events with the team formula
  (FGA - OREB + TOV + 0.44 * FTA, both teams averaged; `stints.own_possessions` and
  `opponent_possessions`). Summed over a game they equal the box-score estimate in all 2,390
  team-games, so a team's event-based ratings match `/rankings`. Net per 40 favours fast-paced
  groups (more possessions per minute); net rating doesn't.
- Filters: `season` or `seasons`, `phase`, `last_n` (the team's last N games). Games with broken
  substitutions are left out and listed in `notes`.

```json
{"team": "Panathinaikos", "size": 2, "season": "2026-27", "limit": 5}
```

**Box-score stats from events.** Each event maps to a stat (`EVENT_STATS` in
`ingestion/play_by_play.py`: `2FGM` = 2 points and a made 2, `FV` = block, `RV` = foul drawn, ...).
Summed per game they match the box score in every player-game for 14 of the 17 stats; blocks,
fouls and fouls drawn differ in 2-10 of 25,831 player-games, in games the source corrected later.
Each event also stores the points each team scored on it, its clutch flag and the two stints on the
floor at that moment (`home_stint_id`, `away_stint_id`).

**Player rankings.** `POST /player-rankings` ranks players on 47 stats; `POST /player-profile`
shows one player's value and rank in all of them (`{"player": "Nunn", "season": "2026-27"}`).
- Traditional: every box-score stat plus fg2/fg3/ft/fg %, win_pct; `per` is `game`, `total` or `per40`.
- Advanced: `ts_pct`, `efg_pct`, `usage_pct`, `ast_pct`, `oreb_pct`, `dreb_pct`, `reb_pct`, `tov_pct`,
  `stl_pct`, `blk_pct`, `ast_to`. Shares of team plays count only the time he was on the floor.
- Scoring: `pts_from_2pt_pct`, `pts_from_3pt_pct`, `pts_from_ft_pct`, `points_per_fga`, `fg3a_rate`,
  `ft_rate`, `team_pts_share`.
- Misc: `double_doubles`, `triple_doubles`, `starts`, `games_20_points`, `plus_minus` (for a team: its point margin, from the score), `fouls_received`, `pir`.

Only players with enough games are ranked: by default half the games of the most active player,
rounded up (`min_games` overrides it). Use `min_minutes` for shooting stats, or low-volume players
top them. Filters as for teams, plus `team`; `limit` (default 50) trims rows, not ranks.
`order: "lowest"` (teams and players) makes rank 1 the lowest value, e.g. fewest turnovers.

**Ranking questions in `/ask`.** "Where does Panathinaikos rank in FT made per game?", "who has the
best defense?", "top 5 scorers", "Panathinaikos vs Virtus full stats" and "where does Vezenkov rank
in every stat?" are turned into one of the four ranking requests above (`ranking_kind`,
`ranking_spec` and `ranking_result` in the response). "The most assists" means season totals;
"leads in"/"top scorers" means per game. "Panathinaikos' best duo", "Real's most used lineup" and
"best trio with Campazzo" become a lineups request (`ranking_kind: "lineups"`).

**This season with few or no games** (`/ask` and `/agent`). A question with no season or time span
means this season. When this season has fewer than 5 matching games (`FEW_GAMES` in
`api/service.py`), last season comes in:
- **0 games** (e.g. a matchup not played yet): the answer is last season's, and says so.
  `season_fallback: "previous_season"`, `fallback_season` names it, `result` is last season's.
- **1-4 games:** the answer is this season's, marked `SMALL SAMPLE`, with last season after it.
  `season_fallback: "with_previous_season"`, last season in `previous_season_result`.
- Not when the question names the season ("this season", "2026-27", "so far", "this year"): then it
  gets exactly that season. Nor for `last_n`, several seasons or a compare across seasons. Counts:
  games behind the answer (for rankings, the focus team's or player's games, or the most any team
  or player played). `POST /query` and the ranking endpoints never fall back.

The database path defaults to `data/sports_analytics.db` in the project folder;
set the `SPORTS_DB_PATH` environment variable to use another file.

**On Azure** the container has no `data/` folder. Set `SPORTS_DB_BLOB_URL` to the database's
Blob Storage URL and the API downloads it when it starts (`database/remote.py`), signed in with
the Container App's managed identity (`az login` on a PC). The copy goes to a `.partial` file and
replaces the database only once it is complete and has games in it; if the download fails the
app doesn't start. Without the setting nothing is downloaded.

`GET /health` returns `{"status": "ok", "latest_games": {"EuroLeague": "2026-11-25", ...}}`:
the date of each competition's newest game, to see at a glance whether the data is current.

**Scores calendar.** `GET /games?start=...&end=...&competition=...` lists every game starting in
`[start, end)`, played or not, sorted by start time (`analysis/schedule.py`). `start` and `end`
are ISO date-times (UTC unless they carry an offset, so a browser can ask for its own local day);
at most 62 days at a time. `competition` is `euroleague`, `eurocup` or `greek_league`, or left out
for all three. Each game has its teams (`home`/`away`: id and name), `round_number`, `phase`,
`venue` (fixtures only), and a `status`:
- `final`: in `games`, with `home_score`/`away_score` and `game_id` (for a box score later);
- `scheduled`: not started yet;
- `in_progress`: started under 3 hours ago (there are no live scores, only the final one);
- `awaiting_result`: should be over, and loads with the next daily update.

`time_confirmed: false` means the schedule gives only the day (later Greek rounds, or a Euroleague
time not confirmed yet): `start_time` is then a placeholder (noon in Athens for Greek games), so
show the date with "time TBA". A bad range gets a 400 with the reason.

`GET /games?competition=euroleague&season=2011-12` (or `season=latest`) gives one league's whole season
instead, in the same form, for the league pages. `GET /seasons?competition=euroleague` lists the league's
seasons, newest first, and `latest`: the newest one with a played game (before a season starts its
schedule is already listed, but `latest` is still the season before).

**Box scores.** `GET /games/{game_id}/boxscore` (`analysis/boxscore.py`) is one played game: the
league, season, round and tip-off, both teams with their score, coach, team totals and every
player's line (`stats`: the stats the source gives, minutes in decimal minutes), and `periods`,
the points per quarter (`ot` = all overtimes together). Players are listed starters first, then by
minutes; a player listed for the game who didn't get on the floor has empty `stats`. `game_id` is
the one `/games` gives for final games. Greek league games have no quarter scores, starters
(`started` is null), coaches or referees in esake's pages, so those parts are empty. An unknown
id gets a 404.

**Notable performances.** `GET /performances?competition=euroleague&limit=5` gives the best
single-game player lines of the league's latest round (`analysis/performances.py`), for the league
pages: one list each for `points`, `pir`, `total_rebounds` and `assists`, best first (ties: higher
PIR, then name). Each line has the player, team, opponent, `home`, both scores and the game's
points, PIR, rebounds, assists and minutes. The latest round is the round of the newest loaded
game, so during a round it is partly played: `games_played` of `games_in_round` (played games plus
the round's fixtures not loaded yet). Games without a round number (the Greek playoffs) are grouped
by phase over the last 7 days, with `round_number` and `games_in_round` null. `limit` is 1-10; a
league with no games gets a 404.

`scope=season` gives the best single games of a whole season instead, every phase together (`season=2011-12`,
or the newest one if left out): `phase`, `round_number` and `games_in_round` are then null. The league pages
use this one.

**Standings.** `GET /standings?competition=euroleague&season=2025-26` is the regular-season table
(`analysis/standings.py`), this season when `season` is left out; the EuroCup has one table per
group (`groups[].name` `A`, `B`, ...; `null` for a single table). Each row has the rank, team,
games, wins, losses, win %, points for/against and difference, home and away records, the last 5
results and the streak; Greek rows also have `league_points`. Euroleague and EuroCup teams are
ranked by wins (then fewer losses), the Greek league by league points (2 per win, 1 per loss).
Ties: head-to-head wins among the tied teams, then the point difference in those games, then the
overall point difference, then points scored, restarting inside any smaller tie a step leaves.
Two rules copy the official Euroleague table: points leave out overtime (the Greek games have no
quarter scores here, so they keep full scores), and head-to-head counts only once the tied teams
have all met home and away (before that, the overall difference decides). Checked against the
official Euroleague (round 15) and EuroCup (round 8) 2026-27 tables: all 52 teams matched. The
Greek order of tied teams isn't checked against esake's table.

**A player's game (box score popup).** `GET /games/{game_id}/players/{player_id}`
(`analysis/player_game.py`) is one player's game: his box score line, a line per quarter (and
overtime) counted from his play-by-play events with minutes from the stints, and his field-goal
attempts with their spot (`shots`). A Greek league game has the line only (no play-by-play or
shot list). A player who didn't play in the game is a 404.

**Shots** (`shots`, `ingestion/shots.py`) are every Euroleague/EuroCup field-goal attempt from the
saved shot lists (`points_E2026_17.json`, fetched with each game): shooter, team, 2 or 3, made,
x/y in cm (basket at 0,0, y towards half court, baseline at about -157), period (from the shot
list's minute: 1-10 is Q1, ..., 41-45 the first overtime) and clock. Free throws have no spot
and aren't kept. `shot_checks` records which games were read. `python -m ingestion.shots` stores
games not read yet (`--rebuild`: all again); the daily update does it after the play-by-play.
No new requests. In December 2026: 154,363 shots from 1,205 games; made 2s and 3s match the box
score in 26,052 of 26,057 player-games (a few missed attempts are missing from the source).

**Player page.** `GET /players/{player_id}?season=2025-26` (`analysis/players.py`) is one player:
- `player` (with photo) and `team`, the team of his latest game;
- `bio`: position, shirt number, height, weight, birth date and age, birth country, nationality,
  from the Euroleague people lists (`ingestion/bios.py`, filled by the daily update after the
  pictures). Greek-league-only players aren't in those lists: their position, number, height, birth
  date and nationality come from their esake player page (`ingestion/esake_bios.py`), with no weight
  or birth country;
- `seasons`: one row per league and season, newest first (Euroleague before Greek league), with the
  teams he played for, games, wins and losses, per-game averages and shooting percentages (from
  summed makes and attempts). A stat no game recorded is null, not 0 (Greek plus-minus);
- `career`: the same per league over the loaded seasons only (2024-25 on);
- `games`: the game log of `season` (his latest season by default), every league, newest first;
- `next_game`: his team's next fixture in any league, with his averages in all loaded games against
  that opponent (`versus`, null if he never played them) and its `source_game_id` (for the preview).
An unknown id is a 404.

**Team page.** `GET /teams/{team_id}?competition=greek_league&season=2025-26` (`analysis/teams.py`)
is one team in one league and season. A club in two leagues has a page per league. Without
`competition`, the Euroleague is used when it plays there, else the league where it played most.
Without `season`, its latest season in that league is used. The page has:
- `leagues`: the leagues it played in that season, with game counts (for a league switch);
- `seasons`: the seasons it has games in, in that league, newest first;
- `record`: wins and losses in every phase, plus home and away;
- `standing` and `standings`: its row and its regular-season table (its group in the EuroCup),
  from `analysis/standings.py`;
- `games`: played games, oldest first, with the running record and the team's line;
- `upcoming`: its next fixtures in that league, each with its `source_game_id` (for the preview);
- `stats`: per-game team stats with `rank` among the league's teams. Rank 1 is always the best:
  most points but fewest turnovers, fouls and points allowed, the lowest defensive rating.
  Box-score stats also have `opponent` (what opponents did against it) and `opponent_rank`
  (1 = allowed the least, or forced the most turnovers and fouls). These come from
  `analysis/rankings.py` over the season's played games, all phases;
- `players`: everyone who played for it in that league and season, with bio and averages for
  this team, most points per game first;
- `history`: each loaded season in that league: overall and regular-season record, its place,
  how far it went (`regular_season`, `play_in`, `playoffs` or `final_four`), and points scored,
  allowed and the margin per game (the margin from the exact averages).
An unknown id is a 404. A league it never played in gives `season` null and empty lists.

**Game preview.** `GET /previews/{competition}/{source_game_id}` (`analysis/game_preview.py`)
puts the two teams of one game side by side. The game is found by its league and the league's
own id (`source_game_id` in `GET /games`), first among played games, else among fixtures, so
`status` is `final` or `scheduled`. The numbers are as of now: for a played game they include it.
It has the game's time, round, phase and arena, and for each team (`home`, `away`), in this
league and season:
- `record`, `last_10_wins`/`last_10_losses`, `streak` (every phase) and its `standing` row;
- `last_games`: its last 5 games, newest first;
- `stats`: the team page's per-game stats with ranks (1 = best) and what opponents did;
- `leaders`: the best per-game points, rebounds, assists and PIR among players with at least
  half of the team's games (so one big game doesn't make a leader);
- `players`: everyone who played for it, with averages for this team and `versus`: his loaded
  games against the other team, for any club and in every league (null if none).
Plus `standings` (the table, or each team's EuroCup group) and `head_to_head`: every loaded
meeting, every league, newest first. An unknown id is a 404. Each team also has `injuries`,
from the pasted reports below.

**Injury reports.** `POST /injuries` with `{competition, season?, text, source_url}`
(`analysis/injuries.py`) stores the injuries in a Basketnews report. The app never fetches
Basketnews (its Cloudflare check blocks scripts): the user's browser opens the article and the
"Send to GreenStats" bookmark (`frontend/src/lib/injuries.js`) opens the frontend's
`/injuries/import` page with the article's text and address in the #fragment, and that page posts
them here. `source_url` must be an https basketnews.com address; `season` defaults to the league's
newest loaded season. The text is read line by line: a line starting with a team's name sets the
team for the lines below it; a player is found by his full name, or by his surname when only one
player of that team has it (this league's players this season and last, at the team of their
latest game). The status is the first match in this order: specific "out" phrases ("ruled out",
"not available", "will miss"), `doubtful`, `questionable` ("game-time decision", "day-to-day"),
`probable`, `available`, then a bare "out"/"miss". A short line that is only a status ("Out:")
sets it for the lines below. With no status the player is `listed`. One row per player in the
`injuries` table (every league he plays in, with `source` and `source_url`); a report replaces the
rows of every team it mentions. The answer lists what was stored, the teams replaced, `ambiguous`
lines (a surname of several players, not stored) and `unmatched` lines. Each injury in GET
/previews has `source` ("Basketnews", shown as "per Basketnews") and `source_url`.
`DELETE /injuries/teams/{team_id}` forgets one team's list. On Azure the database is a downloaded
copy, so sent reports last only until the app restarts.
A reader's own changes are never stored here: `/projection` and `/players` take `add=` (ids to count as out) and
`remove=` (ids to take off the report), which the page keeps in the browser (`frontend/src/lib/myinjuries.js`).

## Layout

| Path | What it holds |
| --- | --- |
| `database/` | SQLite connection, schema (`schema.py`), writes (`repositories.py`), reads (`queries.py`) |
| `analysis/` | Stat analysis over CSV and DB, plus the keyword question parser |
| `api/` | FastAPI app (`main.py`) and Pydantic models including `QuerySpec` (`models.py`) |
| `llm/` | Question → `QuerySpec` with an LLM (`question_parser.py`) |
| `agent/` | The `/agent` LangGraph agent: tools (`tools.py`), graph (`graph.py`), number check (`verify.py`) |
| `eval/` | Evaluation sets and scorers: `/ask` (`questions.jsonl`, `run_eval.py`) and the agent (`agent_questions.jsonl`, `run_agent_eval.py`) |
| `ingestion/` | Loads source data into the database (`euroleague.py`) |
| `tests/` | pytest suite |
| `ask.py`, `analysis_runner.py` | Older command-line entry points |
| `legacy/` | The original Flashscore scraper, no longer used |
| `Dockerfile`, `docker-compose.yml` | The API as a container (see the README's Quick start) |
| `data/` | Local database and CSV exports (git-ignored); raw API/HTML responses go in `data/raw/` |

## Database

The competition-aware tables (`competitions`, `seasons`, `teams`, `players`, `games`,
`game_appearances`, `game_stats`, `game_staff`) are the source of truth going forward.
`game_stats.period` is `match` for whole-game stats; quarter scores use `q1`–`q4` and `ot`, so
every query that wants game totals filters on `period = 'match'`. `game_staff` holds each game's
coaches (with their team) and referees.
`database.repositories.save_game_bundle()` saves one game with all of its stats in a single
transaction, and re-saving the same game updates rows instead of duplicating them.
The older `matches` / `team_match_stats` tables remain so the current CLI keeps working.

**Fixtures** (`fixtures`, `ingestion/fixtures.py`) are games the schedules list that aren't in
`games` yet: upcoming ones, and finished ones still waiting to load. They live in their own table
because every stat query assumes a row in `games` was played. `source_game_id` is the id the game
gets in `games` once loaded (`E2026-137` for the Euroleague, the esake `idgame` for the Greek
league), so `/games` never lists a game twice. Each run replaces a season's fixtures per source;
`python -m ingestion.fixtures` does it by hand.

**Logos and photos** (`teams.logo_url`, `players.photo_url`, `ingestion/images.py`) are only the
addresses of the pictures on their own servers; no picture is downloaded, because the robots.txt of
both Euroleague image servers (`media-cdn.incrowdsports.com`, `media-cdn.cortextech.io`) disallows
all scripted access. The browser loads them, and the web app shows them only when
`VITE_SHOW_IMAGES` is on. They are for local use and come out before any public release. Club
crests come from the saved season game lists; player headshots from each season's people list
(`/v2/competitions/E/seasons/E2026/people`, 500 a page, saved as `people_E2026*.json`); Greek club
logos and player photos from the saved esake game pages (only players who were once in a game's
"best players" box have one). The newest season wins, and a Greek club or player linked to a
Euroleague row keeps its Euroleague picture. `python -m ingestion.images` fills them from the saved
files (`--download` fetches missing people lists); the daily update does it too, fetching the
current season's people lists again once they are a week old. In December 2026 all 67 teams and
1,332 of 1,410 players had one. `/games`, `/standings`, `/performances` and the box score give
them as `image` (null when unknown) next to each team or player.

**Standings groups.** `games.group_name` is a regular-season game's group, from the Euroleague
API's season list: `A`, `B`, ... in the EuroCup (2 groups of 10 in 2025-26, 4 of 8 in 2026-27),
`Regular Season` in the Euroleague, and NULL for the Greek league and for playoff games. Games
loaded before the column existed get it from the cached season list
(`euroleague.fill_group_names`, which the daily update also runs for the current season).

**Play-by-play and stints** (Euroleague and EuroCup). `pbp_events` has every event of a game in
the source's order, with seconds since tip-off (`elapsed`) and the running score. A *stint* is a
stretch in which one team had the same five players on the floor: `stints` has its start, end
and points for and against, and `stint_players` its five players. The source has no lineups, only
substitutions, so `ingestion/play_by_play.py` starts from the box-score starters and applies each
substitution in order. Things learned from the data:
- the file's order is the truth: sorting by `NUMBEROFPLAY` gives more mismatches, not fewer;
- a stint ends at the substitution's clock time, not at the next event's;
- all overtimes share one list, and the subs for the next overtime come before its begin marker;
- the clock sometimes steps back a second, so a stint is never allowed to end before it starts;
- early in a game the source may give only the scoring side's score.

`pbp_checks` compares each game's stints with its box score. Over all 1,195 games (2026-11-26):
team points from stints = final score in every game, and team time = game length in every game;
player plus-minus matches the box score exactly in 1,138 games (25,669 of 25,831 player-games);
minutes match to the second in 1,013 games and within 30 s in 1,135. The rest are source errors
(a substitution logged for the wrong player, a 63-minute player, 4 listed starters); 14 games have
a lineup that isn't five players for a while. Answers built on stints should use `pbp_checks` to
leave such games out or say so.

**One player, two leagues.** `source_links` sends another source's ID to an existing row, so
Kendrick Nunn is one player with both his Euroleague and Greek league games. The Greek loader
links a player automatically only on an exact name match; spelling differences (Kostas /
Konstantinos Mitoglou) are listed for review and linked by hand in `ingestion/esake.py`
(`MANUAL_PLAYER_LINKS`). Panathinaikos and Olympiacos are linked by hand in `TEAMS`.

**Greek-letter names.** The 2024-25 and 2025-26 pages write most players only in Greek letters
("ΓΚΡΙΓΚΟΝΙΣ ΜΑΡΙΟΥΣ"). These are transliterated with ELOT 743, the Greek passport standard that
the Euroleague also uses for Greek players (`to_latin()`), so Greek players come out right. Foreign
players linked to the Euroleague (25 reviewed by club and dates) show their Euroleague name; 87
more have their real spelling in `MANUAL_NAMES`, worked out by hand. About 40 foreign players I
couldn't identify keep a phonetic spelling ("Tzoouns"). The phonetic spelling stays an alias, so
"Gaountlok" still finds Andrew Goudelock. A transliterated name never replaces a saved Latin spelling.

**Playoffs.** `--playoffs` also loads the second phase ("Β Φάση"), one page per series code
(QF1 = 201 … F5 = 405). Only quarterfinals, semifinals, the third-place game and the finals are
loaded, with `phase: "playoffs"`; the 2024-25 play-out (relegation round) and placement games are
left out.

**Which league.** Every query, ranking and `/ask` question has `competition`: `"euroleague"`
(the default), `"eurocup"` or `"greek_league"`, so Euroleague answers never include other games.
A `/ask` question about a player or team that names no league is about the league(s) they play in
(`api/service.with_own_league`; the answer's `spec` says which):
- one league: that one, so "Arsenopoulos at home vs away" is about the Greek league;
- several (Nunn, Vezenkov, Panathinaikos): all of them, `competition: "all"`. The totals cover every
  game, `by_league` has the same stats for each league alone, and each game has its `competition`.
  The search page shows a LEAGUE table and a league tag per game;
- a league that records none of the asked stats doesn't count ("Vezenkov plus minus" is Euroleague
  only). When some of them are missing there, those stats count only the other leagues' games and a
  note says so;
- clutch, on-floor, quarter and "teams like X" questions need one league: the Euroleague when they
  have games there, else the league with the most games.
Leagues are counted in the asked season(s), or in all seasons when there are none.
The Greek league has no plus-minus or shot-list stats, and asking for them is an error, not a 0.
Rest days count games in every league (a Sunday Greek game makes Tuesday's Euroleague game short
rest).

**EuroCup** (2025-26 with playoffs, and 2026-27): same API and same club and player codes as the
Euroleague, so Besiktas, or a player who moves up, is one row across both. Its knockout rounds
(8F, 4F, 2F, Final) are `phase: "playoffs"`. Aris, Panionios and PAOK also play in the Greek
league and are linked to their EuroCup rows like Panathinaikos and Olympiacos; loading the EuroCup
meant rebuilding the Greek rows from the saved pages so their players link too. The source gave
two players a second code mid-season; `PLAYER_CODE_FIXES` in `ingestion/euroleague.py` maps them
back.

## Data sources

- **Euroleague / EuroCup:** the [`euroleague-api`](https://github.com/giasemidis/euroleague_api) package.
- **Greek-only players' bios:** each one's esake player page (`EsakeplayerView?idplayer=...&mode=1`,
  the link his name has in his latest saved box score, which names his team and season). A page is
  saved per player, team and season (`data/raw/esake/players/player_<idplayer>_<idteam>_<idchampionship>.html`),
  downloaded once (at least 1 s after the previous esake request) and read from there. So a new
  player, a player who moved club and every returning player in a new season cost one request, on
  the day of their first game for that team; anyone else costs none. The newest page's values
  (number, position, height, birth date, nationality, photo) replace older ones; a value it leaves
  out is kept. `python -m ingestion.esake_bios` fetches the missing pages (`--no-download`: saved
  ones only); the daily update runs it. Positions become Guard/Forward/Center and the Greek country
  names English (`COUNTRIES`; an unknown one is logged and left empty). A birth date that would make
  a player under 14 is a slip on the page (some say 2025 or 2026) and is skipped. Same terms as
  below: personal use only. December 2026: bios for all 311 Greek-only players (no weight on esake).
- **Greek league (Stoiximan GBL):** esake.gr game pages, parsed with the standard library's
  `html.parser` (`python -m ingestion.esake --season 2026-27`). esake.gr has no robots.txt; its
  terms (read 2026-11-15) allow copies **strictly for personal use** with the source cited, and
  need ESAKE's written permission for any reproduction or transmission. So the Greek data stays
  local; a public demo needs permission or Euroleague data only. A round page is downloaded again
  only while it lists a game that should have finished but has no score; a game counts as
  finished 3 hours after its start.

- **NBA:** SportsDataverse's files on GitHub (`python -m ingestion.nba`; rebuilt about daily, saved under
  `data/raw/nba/`). A season's schedule, team and player box scores and player bios are one file each; this
  season's are downloaded again when they are 20 hours old, a finished season's once. Their DATA-USE.md
  (read 2026-12-26) licenses their own work as CC BY 4.0, with credit, and says the providers' terms (ESPN,
  the NBA) apply separately to the data. The user decided on 2026-12-31 to show the NBA publicly, with the credit
  on its page.
  - It goes into **a database of its own, `data/nba.db`**, with the same tables:
    NBA players mustn't appear in European rankings or name searches. The loader refuses
    the main file. The daily update loads its new games where the file exists (`update_nba`), and its
    compact copy (about 180 MB, play-by-play included) goes to the public site next to the main one, after a first
    upload by hand (`python -m ingestion.azure_upload`). The bookmakers' lines and player picks stay on the PC.
  - The league page and the calendar read it: `GET /games`, `/seasons`, `/standings` and `/performances` take
    `competition=nba` (`LEAGUE_PAGES` in `analysis/stat_query.py`; `get_connection("nba")` opens the file, at
    `NBA_DB_PATH` if set). Its games, teams and players are numbered from 1,000,000 (`db.NBA_FIRST_ID`), so an id
    tells which file it is in. Without the file, `/session` says `nba: false` and the menu
    keeps "Soon".
  - **Previews and projections** (`/previews/nba/{id}`, `/projection`, `/players`) use the same models as Europe,
    replayed on the NBA's games alone, with settings of its own, picked on 2024-26 and checked on 2026-27 (410
    games). Team model (`LEAGUE_SETTINGS["nba"]`): only the second game of a back-to-back is short rest (2 points),
    the Four Factors are half of the total, and a missing scorer counts a quarter of what he does in Europe. Player
    model (`NBA_SETTINGS`): 48-minute games, faster-moving minutes. Backtests: `python -m eval.backtest_projections
    --nba` and `python -m eval.backtest_player_projections --nba` (into `data/projections/*_nba.json`).
    On 2026-27 the projected score misses the margin by 11.23 points and the total by 14.69, hardly better than
    plain season averages (11.25 and 14.66); the winner was right in 64.6%. The chances hold: lines given 75% or
    more came in 77.3%. Player sides next to the season average came in 65.0%, where the model said 66.5% (the page picks only at real lines).
    With everyone healthy the projected minutes of a roster add up to well over 240.
  - **Round projections** (`/rounds/nba/projections`): one night's games, by the American date (`round_key` in
    `analysis/round_projections.py`). The team stats have settings of their own (`NBA_SETTINGS` in
    `analysis/team_stat_model.py`; `python -m eval.backtest_team_stats --nba`).
  - **Play-by-play** (`python -m ingestion.nba_play_by_play`, and the daily update): clutch time, lineups, on-floor
    questions, a player's quarters and "Who steps up", as in Europe. Two files per season: ESPN's plays (over half a
    gigabyte for a season, kept as `.csv.gz`, about 65 MB) and the NBA's rotations, which say when each player came
    on and off to a tenth of a second. The plays only place a change among the events; a change between free throws
    counts after them, as the NBA counts plus-minus. Missed heaves at the end of a quarter are nobody's attempt
    since 2025-26, and team rebounds aren't counted, as in our NBA box scores.
    Checked on 2026-27 (458 games): lineups are sound in 441, every player's plus-minus equals the box score's in
    326 of those and 94% of player-games match (the source's own two figures agree in 99%); points, shots and the
    rest match in over 99%. Where the rotation is missing or doesn't add up, the game is left out of lineup
    answers; a missing one is tried again on every run.
    The plays also give each shot's spot, for the box score pop-up's shot chart, drawn on the NBA's own court:
    549,904 shots, equal to the box score's attempts and makes in 99.5% of player-games. Spots are in whole feet.
  - **Injury report** (`ingestion/nba_injuries.py`): PropLine's feed of the NBA's official report and ESPN's list,
    into `data/nba.db`. Asked for when a coming game is opened (at most once in 30 minutes) and by the daily
    update. The official status counts until its game starts, then ESPN's ("Day-To-Day" = questionable).
  - **Bookmakers' player lines** (NBA and Euroleague, on the PC only): opening Player picks asks PropLine
    (`GET /previews/{league}/{id}/player-odds`), at most once in 15 minutes per league: one request brings every
    coming game, of the free plan's 1,000 a day. The public site neither asks nor shows them.
  - Its game lines come from The Odds API, twice a day with the Euroleague's (`ingestion/odds_api.py`), into the
    NBA's file. A game must start within 8 hours of the bookmaker's time: two teams can meet again the next day.
  - Questions (`/ask`, `/agent`, `/query`, the rankings): `competition: "nba"` reads the NBA's file
    (`league_connection`). When none is named, `is_nba_name` in `api/service.py` decides: a name with games in
    Europe in the asked season is Europe's, else the NBA's. No phase means the regular season, except for
    `last_n`; `pir` means the NBA's `efficiency`. No coach or referee questions. `competition: "all"` is still the three European leagues. The prompts mention the NBA only
    where its file is loaded.
  - `GET /teams/{id}`, `/players/{id}`, `/games/{id}/boxscore` and `/games/{id}/players/{id}` find the file by
    the id (`db.league_file`). What the NBA does differently there: averages, ranks and records are the regular
    season's, with the playoffs apart (play-in games and the Cup final are only in the game lists); pace is per
    48 minutes; `efficiency` stands where Europe has PIR; a team's history says how far it got in the playoffs.
  - In the table, overtime points count and a neutral floor is neither a home nor an away game. Quarter scores
    come from the schedule file (`quarter_points`), kept only when they add up to the final score.
  - `analysis/nba.py` ranks each conference by win percentage and the NBA's tiebreakers. The order and conference
    records of 2024-25 and 2025-26 equal the official tables for all 30 teams.
  - The default is this season and the two before. A run saves the new games, and again those of the last
    3 days, whose box scores may have been corrected; `--reload` saves all of them again.
  - Stats have our names. A team's minutes are 240 (+25 per overtime) and player minutes come rounded to whole
    ones. There is no PIR, fouls received or blocks against; `efficiency` is the NBA's own sum. Turnovers of a
    team include its team turnovers, as in Europe.
  - Phases: `regular_season`, `play_in`, `playoffs` and `cup_final` (the NBA Cup final, which counts for no
    team's record). All-Star games are left out.
  - Checked on 2026-12-26 against the NBA's own totals (SportsDataverse's `nba_stats_*` files) for 2024-25 and
    2025-26: all 60 team records match, and so do the season totals of over 1,100 players but five.
  - Known gap: Lachlan Olbrich (Chicago) has no name or stats in the source for 22 games of 2025-26 (28 points),
    so his totals are too low. The loader lists the games; Kelly Olynyk and Tony Bradley lack one game each.

**Daily update.** `python -m ingestion.daily_update` loads the current season's new games from all three
leagues (Euroleague, EuroCup, Greek league) in one run: it takes a lock (`data/update.lock`, so two runs never overlap), backs up the
database to `data/backups/` (last 7 kept), downloads the Euroleague game list again if the saved
copy is over 20 hours old, and loads only games that are finished and not saved yet. A game counts
as finished 3 hours after its start; a Euroleague game whose header still says live is not cached
and is tried the next day. A quiet day costs 2-3 requests. Each run logs to
`data/logs/update-<date>.log`, including new Greek players that look like a Euroleague player
(`REVIEW` lines: link them in `MANUAL_PLAYER_LINKS` if they are the same person). Last, it saves the
fixtures for the scores calendar: the Euroleague and EuroCup ones come from the game list it
already downloaded (no extra requests); the Greek ones from esake's round pages, each downloaded
once and again at most once a day while its round starts within 7 days (to catch moved games). The
Azure upload's fingerprint includes the fixtures, so a moved game is uploaded too. When the data changed and
the PC's `.env` has the Azure settings, it then uploads the database to Azure and restarts the app
(see [AZURE.md](AZURE.md#keeping-the-data-current)). Before that it refreshes the logo and photo links (see
**Logos and photos**). Exit code 1 means some games failed, 2 that
another run was in progress, 3 that the local update worked but Azure wasn't updated. To run it every day at 16:45 (no updates run
between 07:00 and 16:30, and a run missed while the PC was off is not caught up), run `.\scripts\register_daily_update.ps1` once in PowerShell. The Greek playoffs and
a new season's esake championship id still need adding by hand.

Raw responses are saved under `data/raw/`, each page is fetched once, and requests are at
least one second apart. A response is only cached if it is valid JSON, and it is written to a
temporary file first. Tests load only cached files (`download=False`) and never make requests.
Data files, API keys and `.env` are never committed.
