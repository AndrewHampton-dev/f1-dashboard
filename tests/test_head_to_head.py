import pytest

from backend.head_to_head import (
    NoResultsError,
    get_available_seasons,
    get_driver_season_stats,
    get_head_to_head,
    get_teams_and_drivers,
)
from backend.models import Constructor, Driver, Race, SessionResult

SEASON = 2025


def add_result(db, driver, race, team, session_type="Race", grid=None, finish=None,
               points=0.0, status="Finished", classified=None):
    db.add(SessionResult(
        driver_id=driver.id, race_id=race.id, team_id=team.id, session_type=session_type,
        grid_position=grid, position_finished=finish, points_scored=points, status=status,
        classified_position=classified))


@pytest.fixture
def world(db_session):
    """2025: three races (round 2 is a sprint weekend). Hand-calculated expectations:

    Norris   races 3  points 25+18+0+8 sprint = 51  wins 1  poles 2  DNFs 1
             avg grid (2+1+3)/3 = 2.0   avg finish (1+2)/2 = 1.5 (the DNF is excluded)
             last team Williams (moved for round 3)
    Piastri  races 3  points 18+25+12+7 sprint = 62  wins 1  poles 1  DNFs 0
             avg grid (1+3)/2 = 2.0 (round 3 was a pit-lane start, grid 0, ignored)
             avg finish (2+1+4)/3 = 2.333...   team McLaren
    Verstappen only raced round 1: points 15, wins 0, grid 3, finish 3
    There is also a 2024 win for Norris and a 2023 round with only a Qualifying row.
    """
    mclaren, williams, red_bull = (Constructor(name=n) for n in ["McLaren", "Williams", "Red Bull"])
    norris = Driver(driver_ref="norris", code="NOR", number=4, full_name="Lando Norris", nationality="British")
    piastri = Driver(driver_ref="piastri", code="PIA", number=81, full_name="Oscar Piastri", nationality="Australian")
    verstappen = Driver(driver_ref="verstappen", code="VER", number=1, full_name="Max Verstappen", nationality="Dutch")
    r1, r2, r3 = (Race(season=SEASON, round_num=n, race_name=f"Race {n}", circuit_name=f"Circuit {n}") for n in (1, 2, 3))
    r2024 = Race(season=2024, round_num=1, race_name="Old Race", circuit_name="Old")
    r2023 = Race(season=2023, round_num=1, race_name="Quali Only", circuit_name="Quali")
    db_session.add_all([mclaren, williams, red_bull, norris, piastri, verstappen, r1, r2, r3, r2024, r2023])
    db_session.flush()

    a = lambda *args, **kw: add_result(db_session, *args, **kw)  # noqa: E731

    # Races
    a(norris, r1, mclaren, grid=2, finish=1, points=25.0)
    a(norris, r2, mclaren, grid=1, finish=2, points=18.0, status="+1 Lap")
    a(norris, r3, williams, grid=3, finish=20, points=0.0, status="Engine")
    a(piastri, r1, mclaren, grid=1, finish=2, points=18.0, status="finished")
    a(piastri, r2, mclaren, grid=3, finish=1, points=25.0)
    a(piastri, r3, mclaren, grid=0, finish=4, points=12.0)
    a(verstappen, r1, red_bull, grid=3, finish=3, points=15.0)
    # Sprint (round 2): points count, wins and poles do not
    a(norris, r2, mclaren, session_type="Sprint", grid=1, finish=1, points=8.0)
    a(piastri, r2, mclaren, session_type="Sprint", grid=2, finish=2, points=7.0)
    # Qualifying
    a(piastri, r1, mclaren, session_type="Qualifying", finish=1)
    a(norris, r1, mclaren, session_type="Qualifying", finish=2)
    a(norris, r2, mclaren, session_type="Qualifying", finish=1)
    a(piastri, r2, mclaren, session_type="Qualifying", finish=3)
    a(norris, r3, williams, session_type="Qualifying", finish=1)
    a(piastri, r3, mclaren, session_type="Qualifying", finish=2)
    # Other seasons
    a(norris, r2024, mclaren, grid=1, finish=1, points=25.0)
    a(norris, r2023, mclaren, session_type="Qualifying", finish=1)
    db_session.flush()
    return {"norris": norris, "piastri": piastri, "mclaren": mclaren}


# --- get_driver_season_stats -------------------------------------------------


def test_stats_for_norris(world, db_session):
    stats = get_driver_season_stats(db_session, SEASON, "norris")

    assert stats.name == "Lando Norris"
    assert stats.team == "Williams"  # last team of the season
    assert stats.races == 3
    assert stats.points == 51.0  # sprint points included
    assert stats.wins == 1  # the sprint win and the 2024 win don't count
    assert stats.poles == 2
    assert stats.dnfs == 1
    assert stats.avg_grid == pytest.approx(2.0)
    assert stats.avg_finish == pytest.approx(1.5)  # the DNF's P20 is left out


def test_stats_for_piastri(world, db_session):
    stats = get_driver_season_stats(db_session, SEASON, "piastri")

    assert stats.team == "McLaren"
    assert stats.races == 3
    assert stats.points == 62.0
    assert stats.wins == 1
    assert stats.poles == 1
    assert stats.dnfs == 0  # "finished" in lower case is still a finish
    assert stats.avg_grid == pytest.approx(2.0)  # the pit-lane start (grid 0) is ignored
    assert stats.avg_finish == pytest.approx(7 / 3)


def test_avg_qualifying_is_the_average_qualifying_position(world, db_session):
    """Hand-calculated from the world fixture (Qualifying rows only):
      Norris   P2, P1, P1 -> 4/3     (his Race grids average 2.0 and his Sprint P1 is not counted)
      Piastri  P1, P3, P2 -> 2.0
      Verstappen only raced round 1 and has no Qualifying row -> None, not 0
    Norris's 2023 Qualifying P1 is another season and must not leak in.
    """
    norris = get_driver_season_stats(db_session, SEASON, "norris")
    piastri = get_driver_season_stats(db_session, SEASON, "piastri")
    verstappen = get_driver_season_stats(db_session, SEASON, "verstappen")

    assert norris.avg_qualifying == pytest.approx(4 / 3)
    assert norris.avg_qualifying != pytest.approx(norris.avg_grid)  # not the starting grid
    assert piastri.avg_qualifying == pytest.approx(2.0)
    assert verstappen.avg_qualifying is None


def test_avg_qualifying_counts_a_qualifying_even_when_he_did_not_start_the_race(db_session):
    """Like Albon in China and Las Vegas 2026: he qualified, then did not start the race.
      R1 qualified P16, Race grid 15, finished P12
      R2 qualified P20, "Did not start"  (its grid slot is left out of the average grid)
      R3 qualified P14, Race grid 14, finished P9
    avg qualifying (16 + 20 + 14) / 3 = 50/3, avg grid (15 + 14) / 2 = 14.5
    """
    team = Constructor(name="QA Team")
    driver = Driver(driver_ref="qualifies", code="QLF", number=95, full_name="Quin Alifies", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for round_num, quali, grid, finish, status in [
        (1, 16, 15, 12, "Finished"), (2, 20, 22, 22, "Did not start"), (3, 14, 14, 9, "Finished")]:
        race = Race(season=2036, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, session_type="Qualifying", finish=quali)
        add_result(db_session, driver, race, team, grid=grid, finish=finish, status=status)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2036, "qualifies")

    assert stats.avg_qualifying == pytest.approx(50 / 3)
    assert stats.avg_grid == pytest.approx(14.5)


def test_avg_qualifying_skips_a_qualifying_row_without_a_position(db_session):
    """P5, no position, P7 -> (5 + 7) / 2 = 6.0. A missing position must not count as 0 (which
    would give 4.0) or as a session in the divisor."""
    team = Constructor(name="Gap Team")
    driver = Driver(driver_ref="gappy", code="GAP", number=94, full_name="Gap Py", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for round_num, quali in [(1, 5), (2, None), (3, 7)]:
        race = Race(season=2037, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, session_type="Qualifying", finish=quali)
        add_result(db_session, driver, race, team, grid=3, finish=3)
    db_session.flush()

    assert get_driver_season_stats(db_session, 2037, "gappy").avg_qualifying == pytest.approx(6.0)


def test_stats_only_count_the_requested_season(world, db_session):
    stats_2024 = get_driver_season_stats(db_session, 2024, "norris")

    assert (stats_2024.races, stats_2024.points, stats_2024.wins, stats_2024.poles) == (1, 25.0, 1, 0)


def test_stats_none_for_unknown_driver(world, db_session):
    assert get_driver_season_stats(db_session, SEASON, "nobody") is None


def test_stats_none_when_driver_has_no_race_that_season(world, db_session):
    assert get_driver_season_stats(db_session, 2026, "norris") is None
    # 2023 has a Qualifying row for Norris but no Race row, so it isn't a raced season
    assert get_driver_season_stats(db_session, 2023, "norris") is None


def test_stats_averages_are_none_without_classified_finishes(db_session):
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="unlucky", code="UNL", number=99, full_name="Una Lucky", nationality="x")
    race = Race(season=2031, round_num=1, race_name="Crash Fest", circuit_name="x")
    db_session.add_all([team, driver, race])
    db_session.flush()
    add_result(db_session, driver, race, team, grid=0, finish=19, status="Accident")
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2031, "unlucky")

    assert stats.dnfs == 1
    assert stats.avg_grid is None  # only a pit-lane start
    assert stats.avg_finish is None  # no classified finish


CLASSIFIED_STATUSES = ["Finished", "finished", "Lapped", "+1 Lap", "+2 Laps", "+10 Laps"]
DNF_STATUSES = ["Retired", "Accident", "Collision", "Engine", "Gearbox", "Disqualified", "Withdrew"]


def test_which_statuses_count_as_a_dnf(db_session):
    team = Constructor(name="Status Team")
    driver = Driver(driver_ref="tester", code="TST", number=98, full_name="Test Driver", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for i, status in enumerate(CLASSIFIED_STATUSES + DNF_STATUSES, start=1):
        race = Race(season=2032, round_num=i, race_name=f"R{i}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=1, finish=5, status=status)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2032, "tester")

    assert stats.races == len(CLASSIFIED_STATUSES) + len(DNF_STATUSES)
    assert stats.dnfs == len(DNF_STATUSES)


def test_did_not_start_is_not_a_dnf_and_not_a_start(db_session):
    """A "Did not start" row is a race he was entered in, but he never raced: it is not a
    DNF, and the grid slot the data gives him is not a start. Hand-calculated:
      R1 grid 10, P8, Finished       -> a finish from a real start
      R2 grid 22, "Did not start"    -> not a DNF, grid 22 left out, no finish
      R3 grid 12, P20, Engine        -> the only DNF
      R4 grid 5, "did not start"     -> lower case counts the same
    races 4, DNFs 1, avg grid (10 + 12) / 2 = 11.0 (not 12.25), avg finish 8.0
    """
    team = Constructor(name="DNS Team")
    driver = Driver(driver_ref="skipper", code="SKP", number=97, full_name="Sam Skipper", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    rows = [(1, 10, 8, "Finished"), (2, 22, 22, "Did not start"),
            (3, 12, 20, "Engine"), (4, 5, 22, "did not start")]
    for round_num, grid, finish, status in rows:
        race = Race(season=2034, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=grid, finish=finish, status=status)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2034, "skipper")

    assert stats.races == 4  # entries, including the two he did not start
    assert stats.dnfs == 1
    assert stats.avg_grid == pytest.approx(11.0)
    assert stats.avg_finish == pytest.approx(8.0)


def test_not_classified_is_neither_a_dnf_nor_a_finish(db_session):
    """Every kind of row side by side. Hand-calculated:
      R1 grid 10, P8,  Finished, code "8"     -> a finish
      R2 grid 12, P18, Lapped,   code "R"     -> NC (running at the end, not classified):
                                                 not a DNF, not a finish, but he did start
      R3 grid 14, P20, Retired,  code "R"     -> DNF
      R4 grid 16, P17, Retired,  code "17"    -> a late retirement that was still classified:
                                                 a DNF, not a finish
      R5 grid 6,  P6,  Lapped,   no code yet  -> row loaded before the column existed: a finish
      R6 grid 8,  P19, +2 Laps,  code "N"     -> NC (the other not-classified code)
    races 6, DNFs 2 (R3, R4), avg grid 66 / 6 = 11.0, avg finish (8 + 6) / 2 = 7.0
    """
    team = Constructor(name="NC Team")
    driver = Driver(driver_ref="nancy", code="NAN", number=96, full_name="Nan Cee", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    rows = [(1, 10, 8, "Finished", "8"), (2, 12, 18, "Lapped", "R"), (3, 14, 20, "Retired", "R"),
            (4, 16, 17, "Retired", "17"), (5, 6, 6, "Lapped", None), (6, 8, 19, "+2 Laps", "N")]
    for round_num, grid, finish, status, code in rows:
        race = Race(season=2035, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=grid, finish=finish, status=status, classified=code)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2035, "nancy")

    assert stats.races == 6
    assert stats.dnfs == 2
    assert stats.avg_grid == pytest.approx(11.0)
    assert stats.avg_finish == pytest.approx(7.0)


# Albon's 2026 Race rows as stored in the database:
# (round, grid, finish, status, points, official classification code).
# The codes for rounds 2, 5, 7, 12, 17 and 21 are exactly what FastF1 reported for him
# (check_classified.py); for the other rounds they are the usual value: the finishing
# number for a finish, "R" for a retirement.
# Official record: 6 DNFs (Canada, Britain, Netherlands, Azerbaijan, Bahrain, Singapore),
# 2 did-not-starts (China, Las Vegas), 1 NC (Barcelona), 12 classified finishes averaging
# 174 / 12 = 14.5, and 5 points (Miami 1 + Monaco 4).
ALBON_2026 = [
    (1, 15, 12, "Lapped", 0, "12"), (2, 22, 22, "Did not start", 0, "W"), (3, 17, 20, "Lapped", 0, "20"),
    (4, 15, 10, "Finished", 1, "10"), (5, 18, 21, "Retired", 0, "R"), (6, 11, 8, "Finished", 4, "8"),
    (7, 18, 18, "Lapped", 0, "R"), (8, 18, 17, "Lapped", 0, "17"), (9, 16, 21, "Retired", 0, "R"),
    (10, 15, 15, "Finished", 0, "15"), (11, 19, 17, "Lapped", 0, "17"), (12, 16, 17, "Retired", 0, "17"),
    (13, 20, 17, "Lapped", 0, "17"), (14, 16, 15, "Lapped", 0, "15"), (15, 12, 20, "Retired", 0, "R"),
    (16, 18, 21, "Retired", 0, "R"), (17, 16, 18, "Retired", 0, "18"), (18, 17, 17, "Lapped", 0, "17"),
    (19, 16, 11, "Finished", 0, "11"), (20, 9, 15, "Lapped", 0, "15"), (21, 14, 22, "Did not start", 0, "W"),
]


def test_albon_2026_real_rows(db_session):
    team = Constructor(name="Williams")
    driver = Driver(driver_ref="albon", code="ALB", number=23, full_name="Alexander Albon", nationality="Thai")
    db_session.add_all([team, driver])
    db_session.flush()
    for round_num, grid, finish, status, points, code in ALBON_2026:
        race = Race(season=2026, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=grid, finish=finish, points=float(points),
                   status=status, classified=code)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2026, "albon")

    assert stats.races == 21
    assert stats.points == 5.0
    assert stats.dnfs == 6
    # Race grid over the 19 races he started: 302 / 19. (Over all 21 rows it would be
    # 338 / 21 = 16.1, which wrongly counts the two grid slots of races he never started.
    # And 16.43 is his average QUALIFYING position, a different number.)
    assert stats.avg_grid == pytest.approx(302 / 19)
    # The 12 classified finishes add up to 174. Barcelona (round 7, P18) has status
    # "Lapped" but the code "R" (not classified), so it is left out. Without the code it
    # would be 192 / 13 = 14.77, which the page used to show as 14.8.
    assert stats.avg_finish == pytest.approx(174 / 12)
    assert stats.avg_finish == pytest.approx(14.5)


# --- seasons and teams ---------------------------------------------------------


def test_available_seasons_newest_first_and_only_with_race_results(world, db_session):
    # 2023 only has a Qualifying row, so it is not listed
    assert get_available_seasons(db_session) == [2025, 2024]


def test_teams_and_drivers_groups_by_team(world, db_session):
    teams = get_teams_and_drivers(db_session, SEASON)

    assert [(t.team, [d.full_name for d in t.drivers]) for t in teams] == [
        ("McLaren", ["Lando Norris", "Oscar Piastri"]),
        ("Red Bull", ["Max Verstappen"]),
        ("Williams", ["Lando Norris"]),  # Norris moved, so he is listed under both teams
    ]
    mclaren = teams[0]
    assert mclaren.drivers[0].driver_ref == "norris" and mclaren.drivers[0].code == "NOR"


def test_teams_and_drivers_empty_for_unknown_season(world, db_session):
    assert get_teams_and_drivers(db_session, 1999) == []


# --- get_head_to_head ----------------------------------------------------------


def test_head_to_head_combines_both_drivers(world, db_session):
    result = get_head_to_head(db_session, SEASON, "norris", "piastri")

    assert result.first_driver_name == "Lando Norris"
    assert result.first_driver_team == "Williams"
    assert (result.first_driver_races, result.first_driver_points, result.first_driver_wins,
            result.first_driver_poles, result.first_driver_dnf) == (3, 51.0, 1, 2, 1)
    assert result.first_driver_avg_finish_position == pytest.approx(1.5)
    assert result.first_driver_avg_qualifying_position == pytest.approx(4 / 3)
    assert result.second_driver_name == "Oscar Piastri"
    assert result.second_driver_team == "McLaren"
    assert (result.second_driver_races, result.second_driver_points, result.second_driver_wins,
            result.second_driver_poles, result.second_driver_dnf) == (3, 62.0, 1, 1, 0)
    assert result.second_driver_avg_finish_position == pytest.approx(7 / 3)
    assert result.second_driver_avg_qualifying_position == pytest.approx(2.0)


def test_head_to_head_order_follows_arguments(world, db_session):
    result = get_head_to_head(db_session, SEASON, "piastri", "norris")

    assert result.first_driver_name == "Oscar Piastri"
    assert result.second_driver_name == "Lando Norris"


def test_head_to_head_names_the_driver_without_results(world, db_session):
    with pytest.raises(NoResultsError, match="nobody"):
        get_head_to_head(db_session, SEASON, "norris", "nobody")
    with pytest.raises(NoResultsError, match="verstappen.*2024"):
        get_head_to_head(db_session, 2024, "norris", "verstappen")
