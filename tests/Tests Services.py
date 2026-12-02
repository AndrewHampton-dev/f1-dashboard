from datetime import date

import pytest

from backend.models import Constructor, Driver, Race, SessionResult
from backend.services import get_home_summary, get_race_info

SEASON = 2025


@pytest.fixture
def season(db_session):
    """3 drivers and 3 teams, 2 finished races, and 3 races still to come.

    After the two finished races:
      Drivers:      VER 43, NOR 40, LEC 33
      Constructors: Red Bull 43, McLaren 40, Ferrari 33
    The upcoming races are 22 Nov, 30 Nov, and one with no date at all.
    """
    teams = {n: Constructor(name=n) for n in ["McLaren", "Red Bull", "Ferrari"]}
    drivers = {
        "norris": Driver(driver_ref="norris", code="NOR", number=4,
                         full_name="Lando Norris", nationality="British"),
        "verstappen": Driver(driver_ref="verstappen", code="VER", number=1,
                             full_name="Max Verstappen", nationality="Dutch"),
        "leclerc": Driver(driver_ref="leclerc", code="LEC", number=16,
                          full_name="Charles Leclerc", nationality="Monegasque"),
    }
    races = [
        Race(season=SEASON, round_num=1, race_name="Australian Grand Prix",
             circuit_name="Melbourne", event_date=date(2025, 3, 16)),
        Race(season=SEASON, round_num=2, race_name="Chinese Grand Prix",
             circuit_name="Shanghai", event_date=date(2025, 3, 23)),
        Race(season=SEASON, round_num=3, race_name="Las Vegas Grand Prix",
             circuit_name="Las Vegas", event_date=date(2025, 11, 22)),
        Race(season=SEASON, round_num=4, race_name="Qatar Grand Prix",
             circuit_name="Lusail", event_date=date(2025, 11, 30)),
        Race(season=SEASON, round_num=5, race_name="Undated Grand Prix",
             circuit_name="Nowhere", event_date=None),
    ]
    db_session.add_all([*teams.values(), *drivers.values(), *races])
    db_session.flush()

    # (driver, race index, finish, points, team)
    results = [
        ("norris", 0, 1, 25.0, "McLaren"), ("verstappen", 0, 2, 18.0, "Red Bull"),
        ("leclerc", 0, 3, 15.0, "Ferrari"), ("verstappen", 1, 1, 25.0, "Red Bull"),
        ("leclerc", 1, 2, 18.0, "Ferrari"), ("norris", 1, 3, 15.0, "McLaren"),
    ]
    for ref, race_idx, finish, points, team in results:
        db_session.add(SessionResult(
            driver_id=drivers[ref].id, race_id=races[race_idx].id,
            team_id=teams[team].id, grid_position=finish, position_finished=finish,
            points_scored=points, status="finished", session_type="Race"))
    db_session.flush()
    return {"drivers": drivers, "teams": teams}


# --- race info ---------------------------------------------------------------


def test_race_info_counts_remaining_races(season, db_session):
    info = get_race_info(db_session, SEASON, today=date(2025, 11, 25))

    assert info.race_remaining == 1
    assert info.next_race == "Qatar Grand Prix"
    assert info.next_race_date == date(2025, 11, 30)


def test_race_info_race_day_still_counts_as_remaining(season, db_session):
    info = get_race_info(db_session, SEASON, today=date(2025, 11, 22))

    assert info.race_remaining == 2
    assert info.next_race == "Las Vegas Grand Prix"


def test_race_info_season_over(season, db_session):
    info = get_race_info(db_session, SEASON, today=date(2025, 12, 1))

    assert info.race_remaining == 0
    assert info.next_race is None
    assert info.next_race_date is None


def test_race_info_ignores_races_without_a_date(season, db_session):
    # 4 dated races are still ahead; the undated 5th must not be counted.
    info = get_race_info(db_session, SEASON, today=date(2025, 1, 1))

    assert info.race_remaining == 4
    assert info.next_race == "Australian Grand Prix"


# --- home summary ------------------------------------------------------------


def test_home_summary_driver_leaders_and_gaps(season, db_session):
    summary = get_home_summary(db_session, SEASON, today=date(2025, 11, 25))

    assert summary.driver_summary.model_dump() == {
        "leader_name": "Max Verstappen", "leader_points": 43, "leader_points_gap": 3,
        "second_challenger_name": "Lando Norris", "second_challenger_points": 40,
        "second_challenger_points_gap": 3,
        "third_challenger_name": "Charles Leclerc", "third_challenger_points": 33,
        "third_challenger_points_gap": 10,
    }


def test_home_summary_constructor_leaders_and_gaps(season, db_session):
    summary = get_home_summary(db_session, SEASON, today=date(2025, 11, 25))

    assert summary.constructor_summary.model_dump() == {
        "leader_name": "Red Bull", "leader_points": 43, "leader_points_gap": 3,
        "second_challenger_name": "McLaren", "second_challenger_points": 40,
        "second_challenger_points_gap": 3,
        "third_challenger_name": "Ferrari", "third_challenger_points": 33,
        "third_challenger_points_gap": 10,
    }


def test_home_summary_includes_full_standings_and_race_info(season, db_session):
    summary = get_home_summary(db_session, SEASON, today=date(2025, 11, 25))

    assert [r.name for r in summary.driver_standings] == [
        "Max Verstappen", "Lando Norris", "Charles Leclerc"]
    assert [r.team for r in summary.constructor_standings] == [
        "Red Bull", "McLaren", "Ferrari"]
    assert summary.race_info.race_remaining == 1


def test_home_summary_none_for_unknown_season(season, db_session):
    assert get_home_summary(db_session, 1999) is None


def test_home_summary_none_with_fewer_than_three_drivers(season, db_session):
    # A season where only two drivers have results is not enough for a podium summary.
    race = Race(season=2030, round_num=1, race_name="Test Grand Prix",
                circuit_name="Testville", event_date=date(2030, 3, 1))
    db_session.add(race)
    db_session.flush()
    for ref, team, finish, points in [("norris", "McLaren", 1, 25.0), ("leclerc", "Ferrari", 2, 18.0)]:
        db_session.add(SessionResult(
            driver_id=season["drivers"][ref].id, race_id=race.id,
            team_id=season["teams"][team].id, position_finished=finish,
            points_scored=points, status="finished", session_type="Race"))
    db_session.flush()

    assert get_home_summary(db_session, 2030) is None


# --- half points -------------------------------------------------------------


# Two point sets, chosen so that every one of the six fields has a fractional value
# in at least one of them (a whole-number float like 5.0 would pass an `int` field).
@pytest.mark.parametrize("entries, expected", [
    # leader, leader gap, 2nd, 2nd gap, 3rd, 3rd gap
    ([("A", 12.5), ("B", 9.0), ("C", 7.5)], (12.5, 3.5, 9.0, 3.5, 7.5, 5.0)),
    ([("A", 10.0), ("B", 7.5), ("C", 4.5)], (10.0, 2.5, 7.5, 2.5, 4.5, 5.5)),
])
def test_leader_challenger_summary_keeps_half_points(entries, expected):
    from backend.services import _leader_challenger_summary

    s = _leader_challenger_summary(entries)

    assert (s.leader_points, s.leader_points_gap,
            s.second_challenger_points, s.second_challenger_points_gap,
            s.third_challenger_points, s.third_challenger_points_gap) == expected
