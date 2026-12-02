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
               points=0.0, status="Finished"):
    db.add(SessionResult(
        driver_id=driver.id, race_id=race.id, team_id=team.id, session_type=session_type,
        grid_position=grid, position_finished=finish, points_scored=points, status=status))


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
    norris = Driver(driver_ref="norris", code="NOR", number=4,
                    full_name="Lando Norris", nationality="British")
    piastri = Driver(driver_ref="piastri", code="PIA", number=81,
                     full_name="Oscar Piastri", nationality="Australian")
    verstappen = Driver(driver_ref="verstappen", code="VER", number=1,
                        full_name="Max Verstappen", nationality="Dutch")
    r1, r2, r3 = (Race(season=SEASON, round_num=n,
                  race_name=f"Race {n}", circuit_name=f"Circuit {n}") for n in (1, 2, 3))
    r2024 = Race(season=2024, round_num=1, race_name="Old Race", circuit_name="Old")
    r2023 = Race(season=2023, round_num=1, race_name="Quali Only", circuit_name="Quali")
    db_session.add_all([mclaren, williams, red_bull, norris, piastri,
                       verstappen, r1, r2, r3, r2024, r2023])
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


def test_stats_only_count_the_requested_season(world, db_session):
    stats_2024 = get_driver_season_stats(db_session, 2024, "norris")

    assert (stats_2024.races, stats_2024.points,
            stats_2024.wins, stats_2024.poles) == (1, 25.0, 1, 0)


def test_stats_none_for_unknown_driver(world, db_session):
    assert get_driver_season_stats(db_session, SEASON, "nobody") is None


def test_stats_none_when_driver_has_no_race_that_season(world, db_session):
    assert get_driver_season_stats(db_session, 2026, "norris") is None
    # 2023 has a Qualifying row for Norris but no Race row, so it isn't a raced season
    assert get_driver_season_stats(db_session, 2023, "norris") is None


def test_stats_averages_are_none_without_classified_finishes(db_session):
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="unlucky", code="UNL", number=99,
                    full_name="Una Lucky", nationality="x")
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
    driver = Driver(driver_ref="tester", code="TST", number=98,
                    full_name="Test Driver", nationality="x")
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
    driver = Driver(driver_ref="skipper", code="SKP", number=97,
                    full_name="Sam Skipper", nationality="x")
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


# Albon's 2026 Race rows as stored in the database: (round, grid, finish, status, points).
# Official record: 6 DNFs (Canada, Britain, Netherlands, Azerbaijan, Bahrain, Singapore),
# 2 did-not-starts (China, Las Vegas), 5 points (Miami 1 + Monaco 4).
ALBON_2026 = [
    (1, 15, 12, "Lapped", 0), (2, 22, 22, "Did not start", 0), (3, 17, 20, "Lapped", 0),
    (4, 15, 10, "Finished", 1), (5, 18, 21, "Retired", 0), (6, 11, 8, "Finished", 4),
    (7, 18, 18, "Lapped", 0), (8, 18, 17, "Lapped", 0), (9, 16, 21, "Retired", 0),
    (10, 15, 15, "Finished", 0), (11, 19, 17, "Lapped", 0), (12, 16, 17, "Retired", 0),
    (13, 20, 17, "Lapped", 0), (14, 16, 15, "Lapped", 0), (15, 12, 20, "Retired", 0),
    (16, 18, 21, "Retired", 0), (17, 16, 18, "Retired", 0), (18, 17, 17, "Lapped", 0),
    (19, 16, 11, "Finished", 0), (20, 9, 15, "Lapped", 0), (21, 14, 22, "Did not start", 0),
]


def test_albon_2026_real_rows(db_session):
    team = Constructor(name="Williams")
    driver = Driver(driver_ref="albon", code="ALB", number=23,
                    full_name="Alexander Albon", nationality="Thai")
    db_session.add_all([team, driver])
    db_session.flush()
    for round_num, grid, finish, status, points in ALBON_2026:
        race = Race(season=2026, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=grid,
                   finish=finish, points=float(points), status=status)
    db_session.flush()

    stats = get_driver_season_stats(db_session, 2026, "albon")

    assert stats.races == 21
    assert stats.points == 5.0
    assert stats.dnfs == 6
    # Race grid over the 19 races he started: 302 / 19. (Over all 21 rows it would be
    # 338 / 21 = 16.1, which wrongly counts the two grid slots of races he never started.
    # And 16.43 is his average QUALIFYING position, a different number.)
    assert stats.avg_grid == pytest.approx(302 / 19)
    # avg_finish isn't asserted here: the official result lists Barcelona (round 7) as NC,
    # but it is stored as "Lapped" in P18, so nothing in these columns can tell it apart.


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
    assert result.second_driver_name == "Oscar Piastri"
    assert result.second_driver_team == "McLaren"
    assert (result.second_driver_races, result.second_driver_points, result.second_driver_wins,
            result.second_driver_poles, result.second_driver_dnf) == (3, 62.0, 1, 1, 0)
    assert result.second_driver_avg_finish_position == pytest.approx(7 / 3)


def test_head_to_head_order_follows_arguments(world, db_session):
    result = get_head_to_head(db_session, SEASON, "piastri", "norris")

    assert result.first_driver_name == "Oscar Piastri"
    assert result.second_driver_name == "Lando Norris"


def test_head_to_head_names_the_driver_without_results(world, db_session):
    with pytest.raises(NoResultsError, match="nobody"):
        get_head_to_head(db_session, SEASON, "norris", "nobody")
    with pytest.raises(NoResultsError, match="verstappen.*2024"):
        get_head_to_head(db_session, 2024, "norris", "verstappen")
