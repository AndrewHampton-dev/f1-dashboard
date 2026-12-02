"""Tests for the Tire & Pit Strategy queries and endpoint. The expected numbers are worked out
by hand in the fixture's docstring, not copied from the code's output.
"""
import pytest
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.head_to_head import NoResultsError
from backend.main import app
from backend.models import Constructor, Driver, LapSummary, Race, SessionResult
from backend.tire_strategy import build_pit_stops, build_stints, get_race_strategy

# (lap_number, stint, compound, tire_life, fresh_tire, pit_in_ms, pit_out_ms, lap_time_ms)
ZULU = [
    (1, 1, "SOFT", 1, True, None, None, None),       # the opening lap has no time, but it is still a lap
    (2, 1, "SOFT", 2, True, None, None, 91000.0),
    (3, 1, "SOFT", 3, True, 400000.0, None, 95000.0),   # in-lap: boxes
    (4, 2, "HARD", 1, True, None, 421500.0, 118000.0),  # out-lap: leaves the pits 21.5 s later
    (5, 2, "HARD", 2, True, None, None, 90500.0),
    (6, 2, "HARD", 3, True, 700000.0, None, 95500.0),   # boxes again
    (7, 3, "HARD", 5, False, None, 722000.0, 117000.0),  # HARD -> HARD, but a used set: a new stint
    (8, 3, "HARD", 6, False, None, None, 90200.0),
]
YANKEE = [
    (1, 1, None, 1, None, None, None, None),         # compound and freshness unknown on lap 1
    (2, 1, "MEDIUM", 2, True, None, None, 92000.0),
    (3, 1, "MEDIUM", 3, True, None, None, 92500.0),
    (4, 1, "MEDIUM", 4, True, 500000.0, None, 93000.0),
    (5, 2, "HARD", 1, True, None, 523000.0, 119000.0),
    (6, 2, "HARD", 2, True, 900000.0, None, 94000.0),  # boxes on his last lap and never comes out
]
XRAY = [  # one stint, no stops. Lap 1 has a pit-OUT time (he started from the pit lane) but no pit-in.
    (1, 1, "SOFT", 1, True, None, 1000.0, None),
    (2, 1, "SOFT", 2, True, None, None, 96000.0),
    (3, 1, "SOFT", 3, True, None, None, 96100.0),
    (4, 1, "SOFT", 4, True, None, None, 96200.0),
    (5, 1, "SOFT", 5, True, None, None, 96300.0),
    (6, None, None, None, None, None, None, 96400.0),  # a lap FastF1 gave no tyre data for
]


@pytest.fixture
def strategy_world(db_session):
    """Season 2032.

    Round 1 "Alpha Grand Prix" has Race laps with tyre data. Finishing order: Zulu 1st,
    Yankee 2nd, Xray with no position (last). Whiskey has a result and two laps with no tyre
    data (stint NULL), so he is left out. Names are alphabetical W, X, Y, Z, so the finishing
    order can't come from sorting names.

    Zulu   3 stints: SOFT laps 1-3 (3 laps, life 1..3, fresh), HARD laps 4-6 (life 1..3, fresh),
           HARD laps 7-8 (life 5..6, used). Two stops:
             stop 1: in-lap 3 at 400000, out-lap 4 at 421500 -> 21500 ms, fitted HARD
             stop 2: in-lap 6 at 700000, out-lap 7 at 722000 -> 22000 ms, fitted HARD
    Yankee 2 stints: MEDIUM laps 1-4 (compound unknown on lap 1; fresh unknown on lap 1 but
           True later, so the stint is fresh), HARD laps 5-6. Two stops:
             stop 1: in-lap 4 at 500000, out-lap 5 at 523000 -> 23000 ms, fitted HARD
             stop 2: in-lap 6 at 900000, never comes out (no lap 7) -> no out time, no duration
    Xray   1 stint SOFT laps 1-5, no stops (the pit-out time on lap 1 is not a stop). His lap 6
           has no tyre data: it is in no stint and not in his laps list (5 laps).
    total_laps = 8: Zulu's last lap. Zulu's Sprint laps (up to lap 20) must be ignored.

    Round 2 "Beta": laps loaded before the tyre columns existed (every stint is NULL).
    Round 3 "Gamma": a Race result but no laps at all.
    Round 4 "Delta": only Sprint laps, no Race laps.
    """
    team = Constructor(name="Test Team")
    drivers = {
        "zulu": Driver(driver_ref="zulu", code="ZUL", number=1, full_name="Zed Zulu", nationality="x"),
        "yankee": Driver(driver_ref="yankee", code="YAN", number=2, full_name="Yan Yankee", nationality="x"),
        "xray": Driver(driver_ref="xray", code="XRA", number=3, full_name="Xia Xray", nationality="x"),
        "whiskey": Driver(driver_ref="whiskey", code="WHI", number=4, full_name="Wes Whiskey", nationality="x"),
    }
    db_session.add(team)
    db_session.add_all(drivers.values())
    races = {n: Race(season=2032, round_num=n, race_name=f"{name} Grand Prix", circuit_name="x")
             for n, name in [(1, "Alpha"), (2, "Beta"), (3, "Gamma"), (4, "Delta")]}
    db_session.add_all(races.values())
    db_session.flush()

    for race in races.values():
        for driver, position in [("zulu", 1), ("yankee", 2), ("xray", None), ("whiskey", 20)]:
            db_session.add(SessionResult(
                driver_id=drivers[driver].id, race_id=race.id, team_id=team.id, session_type="Race",
                position_finished=position, points_scored=0.0, status="Finished"))

    def lap(driver, race, session_type, number, stint, compound, life, fresh, pit_in, pit_out, time):
        db_session.add(LapSummary(
            driver_id=drivers[driver].id, race_id=races[race].id, session_type=session_type,
            lap_number=number, lap_time_ms=time, tire_compound=compound, stint=stint, tire_life=life,
            fresh_tire=fresh, pit_in_time_ms=pit_in, pit_out_time_ms=pit_out))

    for driver, laps in [("zulu", ZULU), ("yankee", YANKEE), ("xray", XRAY)]:
        for number, stint, compound, life, fresh, pit_in, pit_out, time in laps:
            lap(driver, 1, "Race", number, stint, compound, life, fresh, pit_in, pit_out, time)
    for number in (1, 2):  # laps without tyre data, in a race where others have it
        lap("whiskey", 1, "Race", number, None, "SOFT", None, None, None, None, 99000.0)
    for number in range(1, 21):  # a Sprint with more laps than the race: must never leak in
        lap("zulu", 1, "Sprint", number, 1, "SOFT", number, True, 111.0 if number == 5 else None, None, 80000.0)
    for number in (1, 2, 3):  # round 2: old rows, no tyre data
        lap("zulu", 2, "Race", number, None, "SOFT", None, None, None, None, 90000.0)
    lap("zulu", 4, "Sprint", 1, 1, "SOFT", 1, True, None, None, 80000.0)
    db_session.flush()
    return races


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def by_code(strategy):
    return {d.code: d for d in strategy.drivers}


# --- the race as a whole ------------------------------------------------------------


def test_drivers_come_in_finishing_order_and_only_those_with_tyre_data(db_session, strategy_world):
    strategy = get_race_strategy(db_session, 2032, 1)

    assert [d.code for d in strategy.drivers] == ["ZUL", "YAN", "XRA"]  # not W, X, Y, Z; no Whiskey
    assert (strategy.season, strategy.round_num, strategy.race_name) == (2032, 1, "Alpha Grand Prix")
    assert strategy.total_laps == 8


# --- stints -----------------------------------------------------------------------------


def test_zulu_stints(db_session, strategy_world):
    zulu = by_code(get_race_strategy(db_session, 2032, 1))["ZUL"]

    assert [(s.stint, s.compound, s.start_lap, s.end_lap, s.laps,
             s.start_tire_life, s.end_tire_life, s.fresh_tire) for s in zulu.stints] == [
        (1, "SOFT", 1, 3, 3, 1, 3, True),    # includes the untimed lap 1
        (2, "HARD", 4, 6, 3, 1, 3, True),
        (3, "HARD", 7, 8, 2, 5, 6, False),   # HARD -> HARD stays two stints; this set was used
    ]


def test_a_stop_between_two_sets_of_the_same_compound_is_a_new_stint(db_session, strategy_world):
    zulu = by_code(get_race_strategy(db_session, 2032, 1))["ZUL"]

    assert [s.compound for s in zulu.stints] == ["SOFT", "HARD", "HARD"]  # grouping by compound would give 2


def test_unknown_compound_and_freshness_on_the_first_lap_fall_back_to_the_next_known_one(db_session, strategy_world):
    yankee = by_code(get_race_strategy(db_session, 2032, 1))["YAN"]

    assert [(s.stint, s.compound, s.start_lap, s.end_lap, s.laps, s.fresh_tire) for s in yankee.stints] == [
        (1, "MEDIUM", 1, 4, 4, True),
        (2, "HARD", 5, 6, 2, True),
    ]
    assert yankee.stints[0].start_tire_life == 1  # tyre life is not "filled in": lap 1 does have it


def test_laps_list_has_every_lap_with_tyre_data_in_order(db_session, strategy_world):
    zulu = by_code(get_race_strategy(db_session, 2032, 1))["ZUL"]

    assert [(l.lap_number, l.stint, l.tire_compound, l.tire_life) for l in zulu.laps] == [
        (1, 1, "SOFT", 1), (2, 1, "SOFT", 2), (3, 1, "SOFT", 3), (4, 2, "HARD", 1),
        (5, 2, "HARD", 2), (6, 2, "HARD", 3), (7, 3, "HARD", 5), (8, 3, "HARD", 6)]


def test_sprint_laps_are_ignored(db_session, strategy_world):
    strategy = get_race_strategy(db_session, 2032, 1)

    assert strategy.total_laps == 8  # not the Sprint's 20
    assert len(by_code(strategy)["ZUL"].laps) == 8
    assert len(by_code(strategy)["ZUL"].pit_stops) == 2  # the Sprint's lap-5 pit-in is not a stop


# --- pit stops -----------------------------------------------------------------------------


def test_zulu_pit_stops(db_session, strategy_world):
    zulu = by_code(get_race_strategy(db_session, 2032, 1))["ZUL"]

    assert [(p.stop_number, p.lap, p.in_time_ms, p.out_time_ms, p.duration_ms, p.fitted_compound)
            for p in zulu.pit_stops] == [
        (1, 3, 400000.0, 421500.0, 21500.0, "HARD"),
        (2, 6, 700000.0, 722000.0, 22000.0, "HARD"),
    ]


def test_a_driver_who_never_leaves_the_pits_has_a_stop_with_no_duration(db_session, strategy_world):
    yankee = by_code(get_race_strategy(db_session, 2032, 1))["YAN"]

    assert [(p.stop_number, p.lap, p.in_time_ms, p.out_time_ms, p.duration_ms, p.fitted_compound)
            for p in yankee.pit_stops] == [
        (1, 4, 500000.0, 523000.0, 23000.0, "HARD"),
        (2, 6, 900000.0, None, None, None),
    ]


def test_a_pit_out_time_with_no_pit_in_is_not_a_stop(db_session, strategy_world):
    xray = by_code(get_race_strategy(db_session, 2032, 1))["XRA"]

    assert xray.pit_stops == []  # he started from the pit lane (pit-out on lap 1)
    assert [(s.compound, s.start_lap, s.end_lap) for s in xray.stints] == [("SOFT", 1, 5)]
    assert [l.lap_number for l in xray.laps] == [1, 2, 3, 4, 5]  # lap 6 has no stint, so it is not listed


def lap_obj(number, **fields):
    """A lap that was never saved: enough to test the grouping rules on their own."""
    return LapSummary(lap_number=number, **fields)


def test_a_pit_out_time_earlier_than_the_pit_in_time_gives_no_duration():
    laps = [lap_obj(2, pit_in_time_ms=300000.0), lap_obj(3, pit_out_time_ms=299000.0)]

    (stop,) = build_pit_stops(laps)

    assert (stop.in_time_ms, stop.out_time_ms, stop.duration_ms) == (300000.0, None, None)


def test_the_out_time_must_be_on_the_very_next_lap():
    laps = [lap_obj(2, pit_in_time_ms=300000.0), lap_obj(4, pit_out_time_ms=321000.0)]  # lap 3 is missing

    (stop,) = build_pit_stops(laps)

    assert stop.duration_ms is None


def test_a_zero_length_stop_is_kept_with_zero_duration():
    laps = [lap_obj(2, pit_in_time_ms=300000.0), lap_obj(3, pit_out_time_ms=300000.0)]

    (stop,) = build_pit_stops(laps)

    assert (stop.out_time_ms, stop.duration_ms) == (300000.0, 0.0)  # 0.0 is a duration; only None means "unknown"


def test_stints_are_ordered_by_stint_number_not_by_when_they_appear():
    laps = [lap_obj(1, stint=2, tire_compound="HARD"), lap_obj(2, stint=1, tire_compound="SOFT")]

    assert [(s.stint, s.compound) for s in build_stints(laps)] == [(1, "SOFT"), (2, "HARD")]


def test_a_stint_with_a_missing_lap_reports_the_laps_that_have_data():
    laps = [lap_obj(5, stint=2, tire_compound="HARD", tire_life=1),
            lap_obj(6, stint=2, tire_compound="HARD", tire_life=2),
            lap_obj(8, stint=2, tire_compound="HARD", tire_life=4)]  # lap 7 has no row

    (stint,) = build_stints(laps)

    assert (stint.start_lap, stint.end_lap, stint.laps) == (5, 8, 3)  # 4 laps long, 3 with data


# --- what can go wrong -----------------------------------------------------------------------------


def test_unknown_race_raises(db_session, strategy_world):
    with pytest.raises(NoResultsError, match="No race with round 99"):
        get_race_strategy(db_session, 2032, 99)


def test_race_with_no_laps_raises(db_session, strategy_world):
    with pytest.raises(NoResultsError, match="No lap data has been loaded"):
        get_race_strategy(db_session, 2032, 3)


def test_race_with_only_sprint_laps_raises(db_session, strategy_world):
    with pytest.raises(NoResultsError, match="No lap data has been loaded"):
        get_race_strategy(db_session, 2032, 4)


def test_laps_loaded_before_the_tyre_columns_say_which_command_to_run(db_session, strategy_world):
    with pytest.raises(NoResultsError) as error:
        get_race_strategy(db_session, 2032, 2)

    assert "python -m backend.backfill_lap_details 2032" in str(error.value)


# --- the endpoint --------------------------------------------------------------------------------------


def test_endpoint_returns_the_strategy_as_json(client, strategy_world):
    response = client.get("/seasons/2032/races/1/strategy")

    assert response.status_code == 200
    body = response.json()
    assert (body["season"], body["round_num"], body["race_name"], body["total_laps"]) == (
        2032, 1, "Alpha Grand Prix", 8)
    assert [d["code"] for d in body["drivers"]] == ["ZUL", "YAN", "XRA"]
    zulu = body["drivers"][0]
    assert zulu["stints"][2] == {
        "stint": 3, "compound": "HARD", "start_lap": 7, "end_lap": 8, "laps": 2,
        "start_tire_life": 5, "end_tire_life": 6, "fresh_tire": False}
    assert zulu["pit_stops"][0] == {
        "stop_number": 1, "lap": 3, "in_time_ms": 400000.0, "out_time_ms": 421500.0,
        "duration_ms": 21500.0, "fitted_compound": "HARD"}
    assert body["drivers"][1]["pit_stops"][1]["duration_ms"] is None  # JSON null


@pytest.mark.parametrize("round_num, fragment", [
    (99, "No race with round 99"),
    (3, "No lap data has been loaded"),
    (2, "backfill_lap_details 2032"),
])
def test_endpoint_answers_404_with_the_reason(client, strategy_world, round_num, fragment):
    response = client.get(f"/seasons/2032/races/{round_num}/strategy")

    assert response.status_code == 404
    assert fragment in response.json()["detail"]


def test_endpoint_rejects_a_non_numeric_round(client, strategy_world):
    assert client.get("/seasons/2032/races/abc/strategy").status_code == 422
