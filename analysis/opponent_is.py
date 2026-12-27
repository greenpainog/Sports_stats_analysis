"""Opponents picked by their own numbers: "against teams with pace lower than 74".

A condition is {"stat", "side", "op", "value"}: side "team" is the opponent's own number, "opponent" what it
allows; op is "<", "<=", ">" or ">=". Every condition must hold. The numbers are the ones the team pages show
(one decimal, season to date), each opponent's in the league and season of that game: Panathinaikos's
Euroleague opponents are judged on the Euroleague, its Greek ones on the Greek league.
"""
import operator

from analysis.stat_query import LEAGUE_NAMES, QueryError, own_stats

OPS = {"<": (operator.lt, "under"), "<=": (operator.le, "at most"),
       ">": (operator.gt, "over"), ">=": (operator.ge, "at least")}
MAX_CONDITIONS = 4
MAX_NAMED = 12  # opponents named in the note


def check(conditions):
    """The conditions as (stat, side, op, value); a QueryError for one that makes no sense."""
    from analysis.rankings import RANKABLE_TEAM_STATS

    if not 1 <= len(conditions) <= MAX_CONDITIONS:
        raise QueryError(f"Name 1 to {MAX_CONDITIONS} conditions for the opponents.")
    checked = []
    for c in conditions:
        stat, side, op, value = c["stat"], c.get("side") or "team", c["op"], c["value"]
        if stat not in RANKABLE_TEAM_STATS and stat != "efficiency":
            raise QueryError(f"Can't pick opponents by {stat}.")
        if side not in ("team", "opponent") or op not in OPS:
            raise QueryError("An opponent condition needs side 'team' or 'opponent' and op <, <=, > or >=.")
        checked.append((stat, side, op, value))
    return checked


def words(conditions):
    """'pace under 74, points allowed at least 85'"""
    return ", ".join(f"{stat}{' allowed' if side == 'opponent' else ''} {OPS[op][1]} {value:g}"
                     for stat, side, op, value in check(conditions))


def matching_teams(conditions, competition, season):
    """{team_id: its values, in the conditions' order} of the league's teams that meet every condition that season."""
    from analysis.rankings import team_rankings
    from analysis.stat_query import question_phase

    checked = [(own_stats([stat], competition)[0], side, op, value) for stat, side, op, value in check(conditions)]
    found = {}
    for side in ("team", "opponent"):
        asked = list(dict.fromkeys(stat for stat, s, _, _ in checked if s == side))
        if not asked:
            continue
        try:
            ranked = team_rankings(asked, season=season, side=side, competition=competition,
                                   phase=question_phase(competition, None))
        except QueryError as exc:
            raise QueryError(f"Can't pick opponents by {', '.join(asked)} in the {LEAGUE_NAMES[competition]} "
                             f"{season}: {exc}") from exc
        for row in ranked.teams:
            found.setdefault(row.team_id, {}).update({(stat, side): row.values.get(stat) for stat in asked})
    return {team_id: [values.get((stat, side)) for stat, side, _, _ in checked] for team_id, values in found.items()
            if all(values.get((stat, side)) is not None and OPS[op][0](values[(stat, side)], value)
                   for stat, side, op, value in checked)}


def note(conditions, faced):
    """The opponents that counted, with their numbers. faced: {(season, league, team): values}, latest first."""
    if not faced:
        return f"No games against opponents with {words(conditions)}."
    seasons, leagues = ({key[i] for key in faced} for i in (0, 1))
    named = []
    for (season, league, team), values in faced.items():
        where = " ".join([LEAGUE_NAMES.get(league, league)] * (len(leagues) > 1) + [season] * (len(seasons) > 1))
        named.append(f"{team} {', '.join(f'{v:g}' for v in values)}" + (f" ({where})" if where else ""))
    more = f" and {len(named) - MAX_NAMED} more" if len(named) > MAX_NAMED else ""
    return f"Opponents with {words(conditions)}, season to date: {'; '.join(named[:MAX_NAMED])}{more}."
