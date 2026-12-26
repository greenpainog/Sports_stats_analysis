"""What only the NBA has: its two conferences, and its own way to separate teams that are level.

A conference is ranked by win percentage (teams have played different numbers of games during a season).
Level teams, by the NBA's rules since 2015-16:
- two teams: the games between them; a division leader over another team; the division record (same division
  only); the conference record; the record against the conference's playoff teams, then the other
  conference's; the point difference.
- three or more: a division leader; the games among them; the division record (all in one division); the
  conference record; the record against the conference's playoff teams; the point difference.
Whenever a step splits them, the smaller ties start again from the first step.
"""
# The source's team id (SportsDataverse/ESPN) -> (conference, division).
TEAMS = {
    "1": ("East", "Southeast"), "2": ("East", "Atlantic"), "3": ("West", "Southwest"), "4": ("East", "Central"),
    "5": ("East", "Central"), "6": ("West", "Southwest"), "7": ("West", "Northwest"), "8": ("East", "Central"),
    "9": ("West", "Pacific"), "10": ("West", "Southwest"), "11": ("East", "Central"), "12": ("West", "Pacific"),
    "13": ("West", "Pacific"), "14": ("East", "Southeast"), "15": ("East", "Central"), "16": ("West", "Northwest"),
    "17": ("East", "Atlantic"), "18": ("East", "Atlantic"), "19": ("East", "Southeast"), "20": ("East", "Atlantic"),
    "21": ("West", "Pacific"), "22": ("West", "Northwest"), "23": ("West", "Pacific"), "24": ("West", "Southwest"),
    "25": ("West", "Northwest"), "26": ("West", "Northwest"), "27": ("East", "Southeast"), "28": ("East", "Atlantic"),
    "29": ("West", "Southwest"), "30": ("East", "Southeast"),
}
PLAYOFF_PLACES = 10  # a conference's teams that play on, the play-in included


def _percentage(wins, games):
    return wins / games if games else 0.5  # no such games: neither ahead nor behind


class Conferences:
    """rows: {team id: TeamRow}; results: (home id, away id, home won, home points, away points) of every
    regular-season game; places: {team id: (conference, division)}."""

    def __init__(self, rows, results, places):
        self.rows, self.places = rows, places
        self.met = {}  # (team, opponent) -> [wins, games]
        for home, away, home_won, *_ in results:
            for team, opponent, won in ((home, away, home_won), (away, home, not home_won)):
                record = self.met.setdefault((team, opponent), [0, 0])
                record[0] += won
                record[1] += 1
        self.playoff_teams = {conference: self._playoff_teams(conference) for conference in ("East", "West")}
        self.leaders = set()
        for division in set(places.values()):
            teams = [t for t in rows if places[t] == division]
            if teams:
                self.leaders.add(self._ranked(teams)[0])

    def _win_pct(self, team):
        return _percentage(self.rows[team].wins, self.rows[team].played)

    def _playoff_teams(self, conference):
        teams = sorted((t for t in self.rows if self.places[t][0] == conference), key=self._win_pct, reverse=True)
        last = self._win_pct(teams[min(PLAYOFF_PLACES, len(teams)) - 1]) if teams else 0
        return {t for t in teams if self._win_pct(t) >= last}  # with everyone level with the last place

    def _against(self, team, opponents):
        records = [self.met.get((team, o), (0, 0)) for o in opponents if o != team]
        return _percentage(sum(w for w, _ in records), sum(g for _, g in records))

    def _in_conference(self, team):
        return [t for t in self.rows if self.places[t][0] == self.places[team][0]]

    def _steps(self, tied):
        conference = self.places[tied[0]][0]
        other = "West" if conference == "East" else "East"
        same_division = len({self.places[t] for t in tied}) == 1
        head_to_head = lambda t: self._against(t, tied)  # noqa: E731
        leader = lambda t: t in self.leaders  # noqa: E731
        yield from (head_to_head, leader) if len(tied) == 2 else (leader, head_to_head)
        if same_division:
            yield lambda t: self._against(t, [o for o in self.rows if self.places[o] == self.places[t]])
        yield lambda t: self._against(t, self._in_conference(t))
        yield lambda t: self._against(t, self.playoff_teams[conference])
        if len(tied) == 2:
            yield lambda t: self._against(t, self.playoff_teams[other])
        yield lambda t: self.rows[t].point_diff

    def _split(self, tied):
        if len(tied) == 1:
            return list(tied)
        for step in self._steps(tied):
            values = {t: step(t) for t in tied}
            if len(set(values.values())) > 1:
                return [t for value in sorted(set(values.values()), reverse=True)
                        for t in self._split([t for t in tied if values[t] == value])]
        return sorted(tied, key=lambda t: self.rows[t].team)

    def _ranked(self, teams):
        return [t for pct in sorted({self._win_pct(t) for t in teams}, reverse=True)
                for t in self._split([t for t in teams if self._win_pct(t) == pct])]

    def table(self, conference):
        """The conference's TeamRows in order, with rank, games behind the first and conference record."""
        table = [self.rows[t] for t in self._ranked([t for t in self.rows if self.places[t][0] == conference])]
        for rank, row in enumerate(table, start=1):
            row.rank = rank
            row.games_behind = (table[0].wins - row.wins + row.losses - table[0].losses) / 2
            records = [self.met.get((row.team_id, o), (0, 0)) for o in self._in_conference(row.team_id)]
            row.conference_wins = sum(w for w, _ in records)
            row.conference_losses = sum(g - w for w, g in records)
        return table
