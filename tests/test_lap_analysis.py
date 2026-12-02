"""Tests for the Lap Analysis queries and endpoints. The expected numbers are worked out
by hand in the fixture's docstring, not copied from the code's output.
"""
import pytest
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.head_to_head import NoResultsError
from backend.lap_analysis import get_race_laps, get_race_sectors, get_races, is_quick_lap
from backend.main import app
from backend.models import Constructor, Driver, LapSummary, Race, SessionResult

# (lap_number, lap_time_ms, (sector1, sector2, sector3), compound)
ZULU_LAPS = [
    (1, 95000, (31000, 33000, 31000), "SOFT"),
    (2, 90000, (30000, 31000, 29000), "MEDIUM"),
    (3, 96300, (29000, 34800, 32500), "MEDIUM"),  # exactly 107% of his best sector lap
    (4, 96299, (29500, 36000, 30799), "MEDIUM"),  # just inside 107%
    (5, 120000, (28000, 60000, 32000), "HARD"),   # a pit lap: slow, with a very short sector 1
    (6, 91000, (30200, 31200, 29600), None),
    (7, 89000, (31000, None, 28000), "HARD"),     # his fastest lap overall, but sector 2 is missing
]
YANKEE_LAPS = [
    (1, 92000, (30500, 31500, 30000), "SOFT"),
    (2, 98440, (30000, 32000, 36440), "SOFT"),    # exactly 107% of 92000
    (3, 98439, (31000, 31439, 36000), "SOFT"),
    (4, 130000, (40000, 50000, 40000), "MEDIUM"),
    (5, 92000, (30600, 31400, 30000), "MEDIUM"),  # the same time as lap 1
    (12, None, (None, None, None), None),         # no lap time: never shown
]
XRAY_LAPS = [  # has laps, but no sector times at all
    (1, 100000, (None, None, None), "SOFT"),
    (2, 101000, (None, None, None), "SOFT"),
    (10, 150000, (None, None, None), "HARD"),     # his highest lap number: laps 3-9 had no time
]


@pytest.fixture
def laps_world(db_session):
    """Season 2030.

    Round 1 "Alpha Grand Prix" has Race laps. Finishing order is Zulu 1st, Yankee 2nd,
    Xray with no position (last); Whiskey has a result but no laps (did not start).
    Names are alphabetical W, X, Y, Z, so the finishing order can't come from sorting names.

    Quick laps (get_race_laps): a lap is quick when it is under 107% of the driver's best lap.
      Zulu   best 89000 -> limit 95230   laps 1..7 -> T T F F F T T   (95000 in, 96299 out)
      Yankee best 92000 -> limit 98440   laps 1..5 -> T F T F T       (98440 is exactly 107%: out)
      Xray   best 100000 -> limit 107000 laps 1, 2, 10 -> T T F
    total_laps = 10: the highest lap number that has a time (Xray's lap 10). Yankee's lap 12
    has no time, so it doesn't count; Zulu, who finished first, only has laps up to 7.

    Sectors (get_race_sectors): only laps with all three sectors count.
      Zulu   laps 1-6. Best = lap 2, 90000 (lap 7 is faster but has no sector 2). Limit 96300.
             Quick: 1, 2, 4, 6 (lap 3 is exactly 107%: out; lap 5 is slow: out).
             Ideal S1 = min(31000, 30000, 29500, 30200) = 29500
                   S2 = min(33000, 31000, 36000, 31200) = 31000
                   S3 = min(31000, 29000, 30799, 29600) = 29000
             Best lap sectors (30000, 31000, 29000)
      Yankee laps 1-5. Best = lap 1 (lap 5 has the same time, the first one clocked wins).
             Quick: 1, 3, 5.  Ideal S1 = min(30500, 31000, 30600) = 30500
                              S2 = min(31500, 31439, 31400) = 31400
                              S3 = min(30000, 36000, 30000) = 30000
      Xray   no lap has sectors -> best lap and ideal are None.

    Round 2 "Beta Grand Prix": Race results and one Sprint lap, but no Race laps.
    Round 3 "Gamma Grand Prix": a Qualifying result only (not a race yet).
    Zulu also has a Sprint lap of 80000 in round 1, which must be ignored everywhere.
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
    races = {n: Race(season=2030, round_num=n, race_name=f"{name} Grand Prix", circuit_name="x")
             for n, name in [(1, "Alpha"), (2, "Beta"), (3, "Gamma")]}
    db_session.add_all(races.values())
    db_session.flush()

    def result(driver, race, session_type, position):
        db_session.add(SessionResult(
            driver_id=drivers[driver].id, race_id=races[race].id, team_id=team.id,
            session_type=session_type, position_finished=position, points_scored=0.0, status="Finished"))

    for driver, position in [("zulu", 1), ("yankee", 2), ("xray", None), ("whiskey", 20)]:
        result(driver, 1, "Race", position)
    result("zulu", 2, "Race", 1)
    result("zulu", 3, "Qualifying", 1)

    def lap(driver, race, session_type, number, time, sectors, compound):
        s1, s2, s3 = sectors
        db_session.add(LapSummary(
            driver_id=drivers[driver].id, race_id=races[race].id, session_type=session_type,
            lap_number=number, lap_time_ms=time, sector1_time_ms=s1, sector2_time_ms=s2,
            sector3_time_ms=s3, tire_compound=compound))

    for driver, laps in [("zulu", ZULU_LAPS), ("yankee", YANKEE_LAPS), ("xray", XRAY_LAPS)]:
        for number, time, sectors, compound in laps:
            lap(driver, 1, "Race", number, time, sectors, compound)
    lap("zulu", 1, "Sprint", 1, 80000, (26000, 27000, 27000), "SOFT")
    lap("zulu", 2, "Sprint", 1, 80000, (26000, 27000, 27000), "SOFT")
    db_session.flush()
    return races


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


# --- the quick-lap rule on its own -------------------------------------------------


@pytest.mark.parametrize("lap, best, expected", [
    (96299, 90000, True),    # 106.99%
    (96300, 90000, False),   # exactly 107%: not "faster than"
    (96301, 90000, False),
    (90000, 90000, True),    # the best lap itself
    (64200, 60000, False),   # exactly 107%; but 60000 * 1.07 is 64200.00000000001 in floats
    (64199, 60000, True),
])
def test_quick_lap_rule(lap, best, expected):
    assert is_quick_lap(lap, best) is expected


# --- races ----------------------------------------------------------------------------


def test_races_lists_only_races_with_race_results_in_round_order(laps_world, db_session):
    races = get_races(db_session, 2030)

    assert [(r.round_num, r.race_name) for r in races] == [(1, "Alpha Grand Prix"), (2, "Beta Grand Prix")]


def test_has_laps_is_about_race_laps_only(laps_world, db_session):
    # Round 2 has a Sprint lap but no Race lap.
    assert [(r.round_num, r.has_laps) for r in get_races(db_session, 2030)] == [(1, True), (2, False)]


def test_races_of_an_unknown_season_is_empty(laps_world, db_session):
    assert get_races(db_session, 1999) == []


# --- laps -----------------------------------------------------------------------------


def test_drivers_are_in_finishing_order_and_drivers_without_laps_are_left_out(laps_world, db_session):
    laps = get_race_laps(db_session, 2030, 1)

    assert [d.driver_ref for d in laps.drivers] == ["zulu", "yankee", "xray"]  # no whiskey
    assert laps.drivers[0].code == "ZUL" and laps.drivers[0].full_name == "Zed Zulu"
    assert (laps.season, laps.round_num, laps.race_name) == (2030, 1, "Alpha Grand Prix")


def test_quick_laps_use_107_percent_of_the_drivers_own_best_lap(laps_world, db_session):
    by_ref = {d.driver_ref: d for d in get_race_laps(db_session, 2030, 1).drivers}

    assert [l.is_quick for l in by_ref["zulu"].laps] == [True, True, False, False, False, True, True]
    assert [l.is_quick for l in by_ref["yankee"].laps] == [True, False, True, False, True]
    assert [(l.lap_number, l.is_quick) for l in by_ref["xray"].laps] == [(1, True), (2, True), (10, False)]


def test_laps_are_in_lap_order_with_times_and_compounds(laps_world, db_session):
    zulu = get_race_laps(db_session, 2030, 1).drivers[0]

    assert [l.lap_number for l in zulu.laps] == [1, 2, 3, 4, 5, 6, 7]
    assert [l.lap_time_ms for l in zulu.laps] == [95000, 90000, 96300, 96299, 120000, 91000, 89000]
    assert [l.tire_compound for l in zulu.laps] == ["SOFT", "MEDIUM", "MEDIUM", "MEDIUM", "HARD", None, "HARD"]


def test_a_lap_with_no_time_is_left_out_and_does_not_count_as_a_lap(laps_world, db_session):
    laps = get_race_laps(db_session, 2030, 1)

    yankee = next(d for d in laps.drivers if d.driver_ref == "yankee")
    assert [l.lap_number for l in yankee.laps] == [1, 2, 3, 4, 5]  # lap 12 has no time
    assert laps.total_laps == 10  # not 12 (no time), and not 7 (the winner's last lap)


def test_sprint_laps_are_ignored(laps_world, db_session):
    # Zulu's Sprint lap of 80000 would make his best lap 80000 and change every flag.
    zulu = get_race_laps(db_session, 2030, 1).drivers[0]

    assert len(zulu.laps) == 7
    assert [l.is_quick for l in zulu.laps] == [True, True, False, False, False, True, True]


def test_laps_of_a_race_with_no_race_laps_raise(laps_world, db_session):
    with pytest.raises(NoResultsError, match="No lap data"):
        get_race_laps(db_session, 2030, 2)  # only a Sprint lap exists


def test_laps_of_an_unknown_race_raise(laps_world, db_session):
    with pytest.raises(NoResultsError, match="No race with round 99"):
        get_race_laps(db_session, 2030, 99)


# --- sectors --------------------------------------------------------------------------


def test_best_lap_needs_all_three_sectors(laps_world, db_session):
    zulu = get_race_sectors(db_session, 2030, 1).drivers[0]

    # Lap 7 (89000) is faster, but its sector 2 is missing, so lap 2 is the best lap.
    assert zulu.best_lap.lap_number == 2
    assert zulu.best_lap.lap_time_ms == 90000
    assert (zulu.best_lap.sector1_ms, zulu.best_lap.sector2_ms, zulu.best_lap.sector3_ms) == (30000, 31000, 29000)


def test_ideal_sectors_come_from_quick_laps_only(laps_world, db_session):
    zulu = get_race_sectors(db_session, 2030, 1).drivers[0]

    # Lap 3 (exactly 107%, sector 1 = 29000) and lap 5 (slow, sector 1 = 28000) must not count.
    assert (zulu.ideal.sector1_ms, zulu.ideal.sector2_ms, zulu.ideal.sector3_ms) == (29500, 31000, 29000)


def test_sector_quick_laps_use_the_best_lap_that_has_sectors(laps_world, db_session):
    # In get_race_laps Zulu's limit is 95230 (from lap 7), which makes lap 4 (96299) slow.
    # For sectors the limit is 96300 (from lap 2), so lap 4 counts: its S1 = 29500 is the ideal S1.
    laps = get_race_laps(db_session, 2030, 1).drivers[0].laps
    assert laps[3].is_quick is False

    assert get_race_sectors(db_session, 2030, 1).drivers[0].ideal.sector1_ms == 29500


def test_yankee_sectors_and_a_tie_for_best_lap_goes_to_the_first_lap(laps_world, db_session):
    yankee = get_race_sectors(db_session, 2030, 1).drivers[1]

    assert yankee.best_lap.lap_number == 1  # lap 5 has the same time
    assert yankee.best_lap.lap_time_ms == 92000
    assert (yankee.ideal.sector1_ms, yankee.ideal.sector2_ms, yankee.ideal.sector3_ms) == (30500, 31400, 30000)


def test_ideal_is_never_slower_than_the_best_lap_in_any_sector(laps_world, db_session):
    for driver in get_race_sectors(db_session, 2030, 1).drivers:
        if driver.best_lap is None:
            continue
        assert driver.ideal.sector1_ms <= driver.best_lap.sector1_ms
        assert driver.ideal.sector2_ms <= driver.best_lap.sector2_ms
        assert driver.ideal.sector3_ms <= driver.best_lap.sector3_ms


def test_driver_without_any_sector_times_is_listed_with_none(laps_world, db_session):
    sectors = get_race_sectors(db_session, 2030, 1)

    assert [d.driver_ref for d in sectors.drivers] == ["zulu", "yankee", "xray"]
    xray = sectors.drivers[2]
    assert xray.best_lap is None and xray.ideal is None


def test_sectors_of_a_race_with_no_race_laps_raise(laps_world, db_session):
    with pytest.raises(NoResultsError, match="No lap data"):
        get_race_sectors(db_session, 2030, 2)


# --- the endpoints ---------------------------------------------------------------------


def test_races_endpoint(laps_world, client):
    response = client.get("/seasons/2030/races")

    assert response.status_code == 200
    assert response.json() == [
        {"round_num": 1, "race_name": "Alpha Grand Prix", "has_laps": True},
        {"round_num": 2, "race_name": "Beta Grand Prix", "has_laps": False},
    ]


def test_races_endpoint_unknown_season_is_404(laps_world, client):
    response = client.get("/seasons/1999/races")

    assert response.status_code == 404
    assert "1999" in response.json()["detail"]


def test_laps_endpoint_shape(laps_world, client):
    response = client.get("/seasons/2030/races/1/laps")

    assert response.status_code == 200
    body = response.json()
    assert (body["season"], body["round_num"], body["race_name"], body["total_laps"]) == (2030, 1, "Alpha Grand Prix", 10)
    assert [d["driver_ref"] for d in body["drivers"]] == ["zulu", "yankee", "xray"]
    assert body["drivers"][0]["laps"][1] == {
        "lap_number": 2, "lap_time_ms": 90000.0, "is_quick": True, "tire_compound": "MEDIUM"}
    assert body["drivers"][0]["laps"][5]["tire_compound"] is None


def test_sectors_endpoint_shape(laps_world, client):
    response = client.get("/seasons/2030/races/1/sectors")

    assert response.status_code == 200
    drivers = response.json()["drivers"]
    assert drivers[0]["best_lap"] == {
        "lap_number": 2, "lap_time_ms": 90000.0, "sector1_ms": 30000.0, "sector2_ms": 31000.0, "sector3_ms": 29000.0}
    assert drivers[0]["ideal"] == {"sector1_ms": 29500.0, "sector2_ms": 31000.0, "sector3_ms": 29000.0}
    assert drivers[2]["best_lap"] is None and drivers[2]["ideal"] is None


@pytest.mark.parametrize("path", ["laps", "sectors"])
def test_unknown_race_and_race_without_laps_are_404_with_a_message(laps_world, client, path):
    unknown = client.get(f"/seasons/2030/races/99/{path}")
    no_laps = client.get(f"/seasons/2030/races/2/{path}")

    assert unknown.status_code == 404 and "round 99" in unknown.json()["detail"]
    assert no_laps.status_code == 404 and "Beta Grand Prix" in no_laps.json()["detail"]


def test_bad_round_is_422(client):
    assert client.get("/seasons/2030/races/abc/laps").status_code == 422


# --- untimed laps are stored but never shown here -------------------------------------


def test_a_race_whose_only_laps_have_no_time_is_not_offered_as_having_laps(db_session):
    """The ingest now stores untimed laps too (the tyre page needs them). A race that has
    only those must not light up the lap page and then fail when it is opened."""
    team = Constructor(name="Only Team")
    driver = Driver(driver_ref="solo", code="SOL", number=9, full_name="Solo Driver", nationality="x")
    race = Race(season=2031, round_num=1, race_name="Untimed Grand Prix", circuit_name="x")
    db_session.add_all([team, driver, race])
    db_session.flush()
    db_session.add(SessionResult(driver_id=driver.id, race_id=race.id, team_id=team.id,
                                 session_type="Race", position_finished=1, points_scored=25.0,
                                 status="Finished"))
    for number in (1, 2, 3):
        db_session.add(LapSummary(driver_id=driver.id, race_id=race.id, session_type="Race",
                                  lap_number=number, lap_time_ms=None, tire_compound="SOFT",
                                  stint=1, tire_life=number, fresh_tire=True))
    db_session.flush()

    assert [(r.round_num, r.has_laps) for r in get_races(db_session, 2031)] == [(1, False)]
    with pytest.raises(NoResultsError):
        get_race_laps(db_session, 2031, 1)
    with pytest.raises(NoResultsError):
        get_race_sectors(db_session, 2031, 1)

    db_session.add(LapSummary(driver_id=driver.id, race_id=race.id, session_type="Race",
                              lap_number=4, lap_time_ms=90000.0, tire_compound="SOFT"))
    db_session.flush()
    assert [(r.round_num, r.has_laps) for r in get_races(db_session, 2031)] == [(1, True)]
    assert [lap.lap_number for lap in get_race_laps(db_session, 2031, 1).drivers[0].laps] == [4]
