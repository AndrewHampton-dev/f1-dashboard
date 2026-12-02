import pytest

from backend.Driver_History import (
    get_all_drivers,
    get_driver_career,
    get_driver_season_summary,
)
from backend.head_to_head import NoResultsError
from backend.models import Constructor, Driver, Race, SessionResult


def add_result(db, driver, race, team, session_type="Race", grid=None, finish=None,
               points=0.0, status="Finished"):
    db.add(SessionResult(
        driver_id=driver.id, race_id=race.id, team_id=team.id, session_type=session_type,
        grid_position=grid, position_finished=finish, points_scored=points, status=status))


@pytest.fixture
def history(db_session):
    """Hand-calculated expectations.

    Norris (all his Race rows have status "Finished" unless noted)

        season  races  points        wins  poles  DNFs  avg grid  avg finish  teams
        2023    1      25            1     1      0     1.0       1.0         McLaren
        2024    3      1+1+1 = 3     0     0      0     5.0       10.0        McLaren
        2025    2      18+0+8 = 26   0     1      1     3.0       2.0         McLaren, Williams
                (round 2: Engine DNF in the race, a Sprint win worth 8, pole in Qualifying)

        2022 has only a Qualifying row (a pole) and no race, so it is not a raced season.

        Career: races 6, points 54, wins 1, poles 2, DNFs 1
          avg grid   = (1 + 5+5+5 + 2+4) / 6 = 22/6 = 3.666...
          avg finish = (1 + 10+10+10 + 2) / 5 = 33/5 = 6.6   (the DNF's P20 is left out)
        An "average of the season averages" would give 3.0 and 4.333..., which is wrong
        because the seasons have different numbers of races.

        Average Qualifying (his Qualifying rows; 2022's pole is not a raced season, so it is out):
          2023 P1 -> 1.0   2024 P2, P2, P2 -> 2.0   2025 P3, P1 -> 2.0
          Career (1 + 2+2+2 + 3+1) / 6 = 11/6 = 1.8333...  (the season averages would give 5/3)
        Lawson 2026: only his Williams round-4 Qualifying row (P15) is a Qualifying session
        for him, so 15.0; it counts even though he has no Race row for that round.

    Lawson, 2026: Racing Bulls, then a stint at Red Bull, then back to Racing Bulls
        races 3, points 6+8+2 = 16, avg grid (8+6+10)/3 = 8.0, avg finish (7+6+9)/3 = 22/3
        status "+1 Lap" and "Lapped" both count as classified finishes
        His nationality is stored as "" (what the ingest script stores).
        Round 4 has only a Qualifying row for Williams (he qualified, never raced for them):
        it must not add Williams to his teams, or a race to his count.

    Qualifier: a Qualifying row in 2022 and a Qualifying + Sprint row in 2027, never a Race.
    """
    mclaren, williams, red_bull, racing_bulls = (
        Constructor(name=n) for n in ["McLaren", "Williams", "Red Bull", "Racing Bulls"])
    norris = Driver(driver_ref="norris", code="NOR", number=4, full_name="Lando Norris",
                    nationality="British")
    lawson = Driver(driver_ref="lawson", code="LAW", number=30, full_name="Liam Lawson",
                    nationality="")
    qualifier = Driver(driver_ref="qualifier", code="QUA", number=77, full_name="Quinn Qualifier",
                       nationality="x")
    races = {key: Race(season=key[0], round_num=key[1], race_name=f"R{key}", circuit_name="x")
             for key in [(2022, 1), (2023, 1), (2024, 1), (2024, 2), (2024, 3), (2025, 1),
                         (2025, 2), (2026, 1), (2026, 2), (2026, 3), (2026, 4), (2027, 1)]}
    db_session.add_all([mclaren, williams, red_bull, racing_bulls, norris, lawson, qualifier,
                        *races.values()])
    db_session.flush()

    a = lambda *args, **kw: add_result(db_session, *args, **kw)  # noqa: E731

    # Norris
    a(norris, races[2022, 1], mclaren, session_type="Qualifying", finish=1)
    a(norris, races[2023, 1], mclaren, grid=1, finish=1, points=25.0)
    a(norris, races[2023, 1], mclaren, session_type="Qualifying", finish=1)
    for round_num in (1, 2, 3):
        a(norris, races[2024, round_num], mclaren, grid=5, finish=10, points=1.0)
        a(norris, races[2024, round_num], mclaren, session_type="Qualifying", finish=2)
    a(norris, races[2025, 1], mclaren, grid=2, finish=2, points=18.0)
    a(norris, races[2025, 1], mclaren, session_type="Qualifying", finish=3)
    a(norris, races[2025, 2], williams, grid=4, finish=20, points=0.0, status="Engine")
    a(norris, races[2025, 2], williams, session_type="Sprint", grid=3, finish=1, points=8.0)
    a(norris, races[2025, 2], williams, session_type="Qualifying", finish=1)

    # Lawson
    a(lawson, races[2026, 1], racing_bulls, grid=8, finish=7, points=6.0)
    a(lawson, races[2026, 2], red_bull, grid=6, finish=6, points=8.0, status="+1 Lap")
    a(lawson, races[2026, 3], racing_bulls, grid=10, finish=9, points=2.0, status="Lapped")
    a(lawson, races[2026, 4], williams, session_type="Qualifying", finish=15)

    # Qualifier never races
    a(qualifier, races[2022, 1], mclaren, session_type="Qualifying", finish=2)
    a(qualifier, races[2027, 1], mclaren, session_type="Qualifying", finish=1)
    a(qualifier, races[2027, 1], mclaren, session_type="Sprint", grid=1, finish=1, points=8.0)
    db_session.flush()
    return {"mclaren": mclaren}


# --- get_all_drivers --------------------------------------------------------------


def test_all_drivers_are_listed_by_name_once_each(history, db_session):
    drivers = get_all_drivers(db_session)

    # Norris raced in three seasons but appears once. The Qualifier never started a race.
    assert [d.full_name for d in drivers] == ["Lando Norris", "Liam Lawson"]
    assert (drivers[0].driver_ref, drivers[0].code) == ("norris", "NOR")


def test_all_drivers_empty_database(db_session):
    assert get_all_drivers(db_session) == []


# --- get_driver_season_summary ------------------------------------------------------


def test_season_summary_for_a_driver_who_changed_teams(history, db_session):
    summary = get_driver_season_summary(db_session, 2025, "norris")

    assert (summary.driver_ref, summary.name, summary.code, summary.season) == (
        "norris", "Lando Norris", "NOR", 2025)
    assert summary.teams == ["McLaren", "Williams"]
    assert summary.races == 2
    assert summary.points == 26.0  # 18 + 0 + the 8-point sprint win
    assert summary.wins == 0  # the sprint win is not a race win
    assert summary.poles == 1
    assert summary.dnfs == 1
    assert summary.avg_grid == pytest.approx(3.0)
    assert summary.avg_finish == pytest.approx(2.0)  # the DNF's P20 is left out


def test_season_summary_average_qualifying(history, db_session):
    norris = get_driver_season_summary(db_session, 2025, "norris")
    lawson = get_driver_season_summary(db_session, 2026, "lawson")

    assert norris.avg_qualifying == pytest.approx(2.0)  # (P3 + P1) / 2
    assert norris.avg_qualifying != pytest.approx(norris.avg_grid)  # his grid average is 3.0
    assert lawson.avg_qualifying == pytest.approx(15.0)


def test_season_summary_only_counts_that_season(history, db_session):
    summary = get_driver_season_summary(db_session, 2024, "norris")

    assert (summary.races, summary.points, summary.wins, summary.poles) == (3, 3.0, 0, 0)
    assert summary.teams == ["McLaren"]


def test_season_summary_keeps_a_team_the_driver_returned_to(history, db_session):
    summary = get_driver_season_summary(db_session, 2026, "lawson")

    assert summary.teams == ["Racing Bulls", "Red Bull", "Racing Bulls"]  # not Williams
    assert summary.races == 3
    assert summary.points == 16.0
    assert summary.avg_grid == pytest.approx(8.0)
    assert summary.avg_finish == pytest.approx(22 / 3)  # "+1 Lap" and "Lapped" are finishes
    assert summary.dnfs == 0


@pytest.mark.parametrize("season, driver_ref", [
    (2025, "nobody"),      # no such driver
    (1999, "norris"),      # no such season
    (2022, "norris"),      # a Qualifying row but no race
    (2027, "qualifier"),   # Qualifying + Sprint rows but no race
    (2025, "lawson"),      # real driver, but he didn't race in 2025
])
def test_season_summary_raises_without_a_race(history, db_session, season, driver_ref):
    with pytest.raises(NoResultsError, match=f"'{driver_ref}'.*{season}"):
        get_driver_season_summary(db_session, season, driver_ref)


# --- get_driver_career --------------------------------------------------------------


def test_career_totals(history, db_session):
    career = get_driver_career(db_session, "norris")

    assert (career.driver_ref, career.name, career.code, career.nationality) == (
        "norris", "Lando Norris", "NOR", "British")
    totals = career.totals
    assert (totals.races, totals.points, totals.wins,
            totals.poles, totals.dnfs) == (6, 54.0, 1, 2, 1)


def test_career_averages_weight_every_race_equally(history, db_session):
    totals = get_driver_career(db_session, "norris").totals

    assert totals.avg_grid == pytest.approx(22 / 6)
    assert totals.avg_finish == pytest.approx(33 / 5)
    # These are what you get from averaging the three season averages. They must not match.
    assert totals.avg_grid != pytest.approx(3.0)
    assert totals.avg_finish != pytest.approx(13 / 3)


def test_career_average_qualifying_counts_every_session_equally(history, db_session):
    totals = get_driver_career(db_session, "norris").totals

    assert totals.avg_qualifying == pytest.approx(11 / 6)
    assert totals.avg_qualifying != pytest.approx(5 / 3)   # the average of the season averages
    # would include 2022, a season he never raced
    assert totals.avg_qualifying != pytest.approx(12 / 7)


def test_career_seasons_are_oldest_first_and_skip_seasons_without_a_race(history, db_session):
    career = get_driver_career(db_session, "norris")

    assert [row.season for row in career.seasons] == [2023, 2024, 2025]  # not 2022


def test_career_season_rows(history, db_session):
    rows = {row.season: row for row in get_driver_career(db_session, "norris").seasons}

    assert (rows[2023].races, rows[2023].points, rows[2023].wins, rows[2023].poles,
            rows[2023].dnfs) == (1, 25.0, 1, 1, 0)
    assert (rows[2024].races, rows[2024].points, rows[2024].wins, rows[2024].poles,
            rows[2024].dnfs) == (3, 3.0, 0, 0, 0)
    assert (rows[2025].races, rows[2025].points, rows[2025].wins, rows[2025].poles,
            rows[2025].dnfs) == (2, 26.0, 0, 1, 1)
    assert [rows[year].avg_qualifying for year in (
        2023, 2024, 2025)] == pytest.approx([1.0, 2.0, 2.0])
    assert rows[2024].avg_grid == pytest.approx(5.0)
    assert rows[2024].avg_finish == pytest.approx(10.0)
    assert rows[2025].avg_grid == pytest.approx(3.0)
    assert rows[2025].avg_finish == pytest.approx(2.0)


def test_career_teams_per_season_and_overall(history, db_session):
    career = get_driver_career(db_session, "norris")

    assert [row.teams for row in career.seasons] == [
        ["McLaren"], ["McLaren"], ["McLaren", "Williams"]]
    assert career.teams == ["McLaren", "Williams"]  # McLaren is not repeated between seasons


def test_career_teams_keep_a_return_to_an_old_team(history, db_session):
    career = get_driver_career(db_session, "lawson")

    assert career.teams == ["Racing Bulls", "Red Bull", "Racing Bulls"]  # not Williams


@pytest.mark.parametrize("season", [2023, 2024, 2025])
def test_each_career_season_matches_the_single_season_summary(history, db_session, season):
    """The Overall tab and the Individual Season tab must never disagree."""
    row = next(r for r in get_driver_career(db_session, "norris").seasons if r.season == season)
    summary = get_driver_season_summary(db_session, season, "norris")

    for field in ("teams", "races", "points", "wins", "poles", "dnfs", "avg_qualifying", "avg_grid",
                  "avg_finish"):
        assert getattr(row, field) == getattr(summary, field), field


def test_career_totals_add_up_the_season_rows(history, db_session):
    career = get_driver_career(db_session, "norris")

    for field in ("races", "points", "wins", "poles", "dnfs"):
        assert getattr(career.totals, field) == sum(getattr(r, field)
                                                    for r in career.seasons), field


def test_career_empty_nationality_becomes_none(history, db_session):
    assert get_driver_career(db_session, "lawson").nationality is None


@pytest.mark.parametrize("driver_ref", ["nobody", "qualifier"])
def test_career_raises_without_a_race(history, db_session, driver_ref):
    # "qualifier" has Qualifying and Sprint rows but never a Race row.
    with pytest.raises(NoResultsError, match=driver_ref):
        get_driver_career(db_session, driver_ref)


def test_career_averages_are_none_without_classified_finishes(db_session):
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="unlucky", code="UNL", number=99,
                    full_name="Una Lucky", nationality="x")
    race = Race(season=2031, round_num=1, race_name="Crash Fest", circuit_name="x")
    db_session.add_all([team, driver, race])
    db_session.flush()
    add_result(db_session, driver, race, team, grid=0, finish=19, status="Accident")
    db_session.flush()

    career = get_driver_career(db_session, "unlucky")

    assert career.totals.dnfs == 1
    assert career.totals.avg_grid is None  # only a pit-lane start
    assert career.totals.avg_qualifying is None  # no Qualifying row at all
    assert career.totals.avg_finish is None
    assert career.seasons[0].avg_grid is None and career.seasons[0].avg_finish is None
