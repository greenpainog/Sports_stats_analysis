from eval.compare_methods import season_so_far, whiteboard_points


def test_whiteboard_points_match_the_worked_example():
    # Boston: offence 1.159, 98.5 possessions a game; Detroit: defence 1.054, offence 1.124, 103.1 a game; Boston defence 1.085.
    boston = whiteboard_points(1.159, 98.5, 1.054)
    detroit = whiteboard_points(1.124, 103.1, 1.085)
    assert round(1.159 * 98.5, 2) == 114.16 and round(1.054 * 98.5, 2) == 103.82
    assert round(boston, 2) == 108.99
    assert round(detroit, 2) == 113.87
    assert round(boston + detroit, 1) == 222.9


def test_season_so_far_uses_this_season_only():
    history = [("2025-26", 80, 100, 70)] + [("2026-27", 70, 84, 77)] * 3
    offence, defence, pace = season_so_far(history, "2026-27")
    assert (round(offence, 3), round(defence, 3), pace) == (1.2, 1.1, 70)
    assert season_so_far(history[:3], "2026-27") is None  # only 2 games this season
