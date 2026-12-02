"""Tests for backend/ingest_race.py.

FastF1 is never called: tiny stand-in sessions are built from DataFrames with the
same column names FastF1 uses, so these run offline and fast.
"""
import numpy as np
import pandas as pd
import pytest
from fastf1.exceptions import DataNotLoadedError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from backend import ingest_race
from backend.backfill_classified_position import backfill
from backend import backfill_lap_details
from backend.head_to_head import get_driver_season_stats
from backend.ingest_race import (
    ingest_laps,
    ingest_results,
    ingest_weekend,
    upsert_drivers_and_teams,
    upsert_race,
)
from backend.models import Constructor, Driver, LapSummary, Race, SessionResult

NaN = float("nan")
SEASON = 2025


class StubSession:
    def __init__(self, results=None, laps=None, event=None):
        self.results = results if results is not None else pd.DataFrame()
        self.laps = laps
        self.event = event or {
            "EventName": "Test Grand Prix", "Location": "Testville",
            "EventDate": pd.Timestamp("2025-03-16"), "EventFormat": "conventional",
        }

    def load(self, **kwargs):
        self.load_kwargs = kwargs


def results_df(rows):
    """rows: (abbr, driver_id, team, grid, position, points, status[, classified])
    classified is FastF1's ClassifiedPosition; when a row leaves it out it is NaN."""
    return pd.DataFrame(
        [{"DriverId": ref, "Abbreviation": abbr, "DriverNumber": str(i + 1), "FullName": ref.title(),
          "TeamName": team, "GridPosition": grid, "Position": pos, "Points": pts, "Status": status,
          "ClassifiedPosition": rest[0] if rest else NaN}
         for i, (abbr, ref, team, grid, pos, pts, status, *rest) in enumerate(rows)])


def laps_df(rows):
    """rows: (abbr, lap_number, lap_time_seconds | None, compound[, details])

    details is an optional dict with FastF1's tyre and pit columns for that lap:
    Stint, TyreLife, FreshTyre, and PitInTime / PitOutTime (seconds since the session
    started). A frame where no row has details has none of those columns at all,
    like an old session FastF1 doesn't have the data for."""
    frame_rows = []
    for abbr, n, t, compound, *rest in rows:
        row = {"Driver": abbr, "LapNumber": float(n),  # FastF1 stores lap numbers as floats
               "LapTime": pd.NaT if t is None else pd.Timedelta(seconds=t),
               "Sector1Time": pd.NaT if t is None else pd.Timedelta(seconds=t / 3),
               "Sector2Time": pd.NaT if t is None else pd.Timedelta(seconds=t / 3),
               "Sector3Time": pd.NaT if t is None else pd.Timedelta(seconds=t / 3),
               "Compound": compound}
        for key, value in (rest[0] if rest else {}).items():
            if key in ("PitInTime", "PitOutTime"):
                value = pd.NaT if value is None else pd.Timedelta(seconds=value)
            row[key] = value
        frame_rows.append(row)
    return pd.DataFrame(frame_rows)


RACE = results_df([
    ("NOR", "norris", "McLaren", 2.0, 1.0, 25.0, "Finished"),
    ("PIA", "piastri", "McLaren", 1.0, 2.0, 18.0, "Finished"),
    ("VER", "verstappen", "Red Bull", 3.0, NaN, 0.0, "Engine"),
])
SPRINT = results_df([
    ("NOR", "norris", "McLaren", 1.0, 1.0, 8.0, "Finished"),
    ("PIA", "piastri", "McLaren", 2.0, 2.0, 7.0, "Finished"),
    ("VER", "verstappen", "Red Bull", 3.0, 3.0, 6.0, "Finished"),
])
# Qualifying has no grid, points or (maybe) status: FastF1 leaves those as NaN
QUALI = results_df([
    ("NOR", "norris", "McLaren", NaN, 1.0, NaN, NaN),
    ("PIA", "piastri", "McLaren", NaN, 2.0, NaN, NaN),
    ("VER", "verstappen", "Red Bull", NaN, 3.0, NaN, NaN),
])


def store(db, df, session_type, race_id=None, laps=None):
    """Run the same steps ingest_weekend does for one session."""
    session = StubSession(results=df, laps=laps)
    race_id = race_id or upsert_race(db, session, SEASON, 1)
    driver_ids, team_ids = upsert_drivers_and_teams(db, df)
    ingest_results(db, session, race_id, driver_ids, team_ids, session_type=session_type)
    if laps is not None:
        ingest_laps(db, session, race_id, driver_ids, session_type=session_type)
    db.flush()
    return race_id


def count(db, model, **filters):
    return db.scalar(select(func.count()).select_from(model).filter_by(**filters))


# --- results -----------------------------------------------------------------


def test_race_sprint_and_qualifying_coexist(db_session):
    race_id = store(db_session, RACE, "Race")
    store(db_session, SPRINT, "Sprint", race_id)
    store(db_session, QUALI, "Qualifying", race_id)

    # One row per driver per session. The old two-column key allowed only one.
    assert count(db_session, SessionResult) == 9
    for session_type in ("Race", "Sprint", "Qualifying"):
        assert count(db_session, SessionResult, session_type=session_type) == 3


def test_rerun_updates_in_place_without_duplicates(db_session):
    race_id = store(db_session, RACE, "Race")
    changed = results_df([  # a post-race penalty: grid, finish, points, team and status all change
        ("NOR", "norris", "Williams", 5.0, 3.0, 15.0, "+1 Lap"),
        ("PIA", "piastri", "McLaren", 1.0, 2.0, 18.0, "Finished"),
        ("VER", "verstappen", "Red Bull", 3.0, NaN, 0.0, "Engine"),
    ])
    store(db_session, changed, "Race", race_id)

    assert count(db_session, SessionResult) == 3
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    row = db_session.query(SessionResult).filter_by(driver_id=norris.id).one()
    assert (row.grid_position, row.position_finished, row.points_scored, row.status) == (5, 3, 15.0, "+1 Lap")
    assert db_session.get(Constructor, row.team_id).name == "Williams"


def test_rerun_of_one_session_leaves_the_other_sessions_alone(db_session):
    race_id = store(db_session, RACE, "Race")
    store(db_session, SPRINT, "Sprint", race_id)
    store(db_session, SPRINT, "Sprint", race_id)  # same session again

    assert count(db_session, SessionResult, session_type="Sprint") == 3
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    race_row = db_session.query(SessionResult).filter_by(driver_id=norris.id, session_type="Race").one()
    assert race_row.points_scored == 25.0


def test_qualifying_nans_are_stored_safely(db_session):
    store(db_session, QUALI, "Qualifying")

    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    row = db_session.query(SessionResult).filter_by(driver_id=norris.id).one()
    assert row.grid_position is None
    assert row.position_finished == 1  # the pole sitter
    assert row.points_scored == 0.0
    assert row.status == ""  # the column is NOT NULL


def test_dnf_keeps_no_finishing_position(db_session):
    store(db_session, RACE, "Race")

    verstappen = db_session.query(Driver).filter_by(driver_ref="verstappen").one()
    row = db_session.query(SessionResult).filter_by(driver_id=verstappen.id).one()
    assert row.position_finished is None and row.status == "Engine"


def classified_codes(db):
    """driver_ref -> stored classified_position, for the Race rows."""
    rows = db.query(Driver.driver_ref, SessionResult.classified_position).join(
        SessionResult, SessionResult.driver_id == Driver.id).filter(SessionResult.session_type == "Race")
    return dict(rows.all())


def test_official_classification_is_stored_as_clean_text(db_session):
    store(db_session, results_df([
        ("NOR", "norris", "McLaren", 2.0, 1.0, 25.0, "Finished", "1"),       # a number
        ("PIA", "piastri", "McLaren", 1.0, 2.0, 18.0, "Finished", 2.0),      # a float -> "2"
        ("VER", "verstappen", "Red Bull", 3.0, 18.0, 0.0, "Lapped", " R "),  # spaces trimmed
        ("ALB", "albon", "Williams", 22.0, 22.0, 0.0, "Did not start", "W"),
        ("SAI", "sainz", "Williams", 5.0, 9.0, 2.0, "Finished", NaN),        # nothing given
        ("HAM", "hamilton", "Ferrari", 6.0, 8.0, 4.0, "Finished", "nan"),    # the text "nan"
    ]), "Race")

    assert classified_codes(db_session) == {
        "norris": "1", "piastri": "2", "verstappen": "R", "albon": "W", "sainz": None, "hamilton": None}


def test_rerun_fills_in_a_classification_that_was_missing(db_session):
    """What the backfill relies on: rows loaded before the column existed have no code,
    and loading the same round again fills it in without duplicating anything."""
    old = results_df([("NOR", "norris", "McLaren", 2.0, 18.0, 0.0, "Lapped")])  # no code
    store(db_session, old, "Race")
    assert classified_codes(db_session) == {"norris": None}

    store(db_session, results_df([("NOR", "norris", "McLaren", 2.0, 18.0, 0.0, "Lapped", "R")]), "Race")

    assert classified_codes(db_session) == {"norris": "R"}
    assert count(db_session, SessionResult) == 1


def test_session_type_is_required_and_validated(db_session):
    session = StubSession(results=RACE)
    race_id = upsert_race(db_session, session, SEASON, 1)
    driver_ids, team_ids = upsert_drivers_and_teams(db_session, RACE)

    with pytest.raises(TypeError):  # forgetting it must fail loudly, not store NULLs
        ingest_results(db_session, session, race_id, driver_ids, team_ids)
    for bad in ("race", "Sprint Shootout", None):
        with pytest.raises(ValueError):
            ingest_results(db_session, session, race_id, driver_ids, team_ids, session_type=bad)
    assert count(db_session, SessionResult) == 0


def test_database_rejects_a_result_without_session_type(db_session):
    """NULLs never match a unique key in Postgres, so a NULL session_type would let
    every re-run insert duplicates. NOT NULL on the column is what prevents that."""
    team, driver = Constructor(name="T"), Driver(driver_ref="d", code="D", number=1, full_name="D", nationality="")
    race = Race(season=2030, round_num=1, race_name="r", circuit_name="c")
    db_session.add_all([team, driver, race])
    db_session.flush()
    db_session.add(SessionResult(driver_id=driver.id, race_id=race.id, team_id=team.id, status="x"))

    with pytest.raises(IntegrityError):
        db_session.flush()


# --- drivers FastF1 couldn't identify ---------------------------------------------


def with_missing_id(df, code, missing):
    """Copy of a results table where one driver's DriverId is empty, like FastF1's São Paulo
    2025 Qualifying data for Bortoleto."""
    broken = df.copy()
    broken["DriverId"] = broken["DriverId"].astype(object)
    broken.loc[broken["Abbreviation"] == code, "DriverId"] = missing
    return broken


MISSING_IDS = [float("nan"), "nan", None, ""]


@pytest.mark.parametrize("missing", MISSING_IDS, ids=["NaN", "text-nan", "None", "empty"])
def test_missing_driver_id_uses_the_stored_driver_with_that_code(db_session, capsys, missing):
    store(db_session, RACE, "Race")  # creates norris, piastri and verstappen

    driver_ids, _ = upsert_drivers_and_teams(db_session, with_missing_id(RACE, "VER", missing))

    verstappen = db_session.query(Driver).filter_by(code="VER").one()
    assert driver_ids["VER"] == verstappen.id
    assert count(db_session, Driver) == 3  # nobody new was created
    # results_df() uses the driver id, title-cased, as the full name, hence "Verstappen"
    assert "Warning: no driver id for Verstappen (VER)" in capsys.readouterr().out


def test_result_row_is_stored_for_the_existing_driver_when_the_id_is_missing(db_session):
    race_id = store(db_session, RACE, "Race")
    store(db_session, with_missing_id(QUALI, "VER", "nan"), "Qualifying", race_id)

    verstappen = db_session.query(Driver).filter_by(driver_ref="verstappen").one()
    quali = db_session.query(SessionResult).filter_by(driver_id=verstappen.id, session_type="Qualifying").one()
    assert quali.position_finished == 3
    assert count(db_session, Driver) == 3
    assert count(db_session, SessionResult, session_type="Qualifying") == 3


def test_missing_id_for_a_driver_we_have_never_stored_is_an_error(db_session):
    unknown = results_df([("ZZZ", "nan", "McLaren", NaN, 1.0, NaN, NaN)])

    with pytest.raises(ValueError, match="ZZZ"):
        upsert_drivers_and_teams(db_session, unknown)

    assert count(db_session, Driver) == 0  # no junk driver called 'nan'


# --- the weekend feeds the Head-to-Head page ---------------------------------------


def test_ingested_weekend_produces_the_expected_h2h_stats(db_session):
    race_id = store(db_session, RACE, "Race")
    store(db_session, SPRINT, "Sprint", race_id)
    store(db_session, QUALI, "Qualifying", race_id)

    norris = get_driver_season_stats(db_session, SEASON, "norris")
    assert (norris.races, norris.points, norris.wins, norris.poles, norris.dnfs) == (1, 33.0, 1, 1, 0)
    assert norris.avg_grid == pytest.approx(2.0) and norris.avg_finish == pytest.approx(1.0)

    verstappen = get_driver_season_stats(db_session, SEASON, "verstappen")
    # Race 0 + Sprint 6, no pole, one DNF ("Engine"), so no average finish
    assert (verstappen.points, verstappen.poles, verstappen.dnfs) == (6.0, 0, 1)
    assert verstappen.avg_finish is None


# --- races -------------------------------------------------------------------------


def test_upsert_race_sets_event_date_and_reuses_the_row(db_session):
    session = StubSession()
    first = upsert_race(db_session, session, SEASON, 1)
    second = upsert_race(db_session, session, SEASON, 1)

    assert first == second
    assert db_session.get(Race, first).event_date.isoformat() == "2025-03-16"


def test_upsert_race_fills_a_missing_event_date_but_keeps_an_existing_one(db_session):
    undated = Race(season=SEASON, round_num=1, race_name="x", circuit_name="y")
    dated = Race(season=SEASON, round_num=2, race_name="x", circuit_name="y",
                 event_date=pd.Timestamp("2025-04-01").date())
    db_session.add_all([undated, dated])
    db_session.flush()

    upsert_race(db_session, StubSession(), SEASON, 1)
    upsert_race(db_session, StubSession(), SEASON, 2)

    assert undated.event_date.isoformat() == "2025-03-16"
    assert dated.event_date.isoformat() == "2025-04-01"


def test_upsert_race_handles_a_missing_event_date(db_session):
    session = StubSession(event={"EventName": "n", "Location": "l", "EventDate": pd.NaT})
    race_id = upsert_race(db_session, session, SEASON, 9)

    assert db_session.get(Race, race_id).event_date is None


# --- laps ------------------------------------------------------------------------


LAPS = laps_df([
    ("NOR", 1, 92.5, "MEDIUM"), ("NOR", 2, 91.0, "MEDIUM"), ("NOR", 3, None, "HARD"),  # no time: still stored
    ("PIA", 1, 93.25, None),
])


def test_lap_time_is_the_lap_time_in_ms_not_the_lap_number(db_session):
    store(db_session, RACE, "Race", laps=LAPS)

    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    lap2 = db_session.query(LapSummary).filter_by(driver_id=norris.id, lap_number=2).one()
    assert lap2.lap_time_ms == pytest.approx(91000.0)
    assert lap2.sector1_time_ms == pytest.approx(91000.0 / 3)
    assert lap2.tire_compound == "MEDIUM"
    piastri = db_session.query(Driver).filter_by(driver_ref="piastri").one()
    assert db_session.query(LapSummary).filter_by(driver_id=piastri.id).one().tire_compound is None


def test_laps_without_a_time_are_stored_with_empty_times(db_session):
    store(db_session, RACE, "Race", laps=LAPS)

    assert count(db_session, LapSummary) == 4  # the untimed lap 3 is kept: stints count laps
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    lap3 = db_session.query(LapSummary).filter_by(driver_id=norris.id, lap_number=3).one()
    assert lap3.lap_time_ms is None
    assert (lap3.sector1_time_ms, lap3.sector2_time_ms, lap3.sector3_time_ms) == (None, None, None)
    assert lap3.tire_compound == "HARD"


def test_race_and_sprint_laps_do_not_overwrite_each_other(db_session):
    race_id = store(db_session, RACE, "Race", laps=LAPS)
    sprint_laps = laps_df([("NOR", 1, 80.0, "SOFT"), ("NOR", 2, 81.0, "SOFT")])
    store(db_session, SPRINT, "Sprint", race_id, laps=sprint_laps)

    assert count(db_session, LapSummary) == 6  # 4 Race laps (one untimed) + 2 Sprint laps
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    race_lap1 = db_session.query(LapSummary).filter_by(
        driver_id=norris.id, session_type="Race", lap_number=1).one()
    assert race_lap1.lap_time_ms == pytest.approx(92500.0)


def test_rerunning_laps_updates_them_without_duplicates(db_session):
    race_id = store(db_session, RACE, "Race", laps=LAPS)
    corrected = laps_df([("NOR", 1, 90.0, "SOFT")])
    store(db_session, RACE, "Race", race_id, laps=corrected)

    assert count(db_session, LapSummary) == 4
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    lap1 = db_session.query(LapSummary).filter_by(driver_id=norris.id, lap_number=1).one()
    assert (lap1.lap_time_ms, lap1.tire_compound) == (pytest.approx(90000.0), "SOFT")


def test_every_lap_is_stored_when_there_is_more_than_one_batch(db_session, monkeypatch):
    monkeypatch.setattr(ingest_race, "LAP_BATCH", 3)
    many = laps_df([("NOR", n, 90.0 + n, "MEDIUM") for n in range(1, 11)])  # 10 laps -> 4 batches
    store(db_session, RACE, "Race", laps=many)

    assert count(db_session, LapSummary) == 10


# --- tyre and pit columns ---------------------------------------------------------------------


def detail(stint, tyre_life, fresh, pit_in=None, pit_out=None):
    return {"Stint": float(stint), "TyreLife": float(tyre_life), "FreshTyre": fresh,
            "PitInTime": pit_in, "PitOutTime": pit_out}


# Norris: one stop. He boxes at the end of lap 2 (in 300.0 s into the race), is out of the
# pits during lap 3 (323.5 s), and runs a used set (7 laps old) from there. Lap 1 is untimed.
STINT_LAPS = laps_df([
    ("NOR", 1, None, "MEDIUM", detail(1, 1, True)),
    ("NOR", 2, 91.0, "MEDIUM", detail(1, 2, True, pit_in=300.0)),
    ("NOR", 3, 118.5, "HARD", detail(2, 8, False, pit_out=323.5)),
    ("NOR", 4, 90.0, "HARD", detail(2, 9, False)),
])


def stored_laps(db, ref):
    driver = db.query(Driver).filter_by(driver_ref=ref).one()
    laps = db.query(LapSummary).filter_by(driver_id=driver.id).order_by(LapSummary.lap_number).all()
    return {lap.lap_number: lap for lap in laps}


def test_stint_tyre_and_pit_columns_are_stored(db_session):
    store(db_session, RACE, "Race", laps=STINT_LAPS)

    laps = stored_laps(db_session, "norris")
    assert [(laps[n].stint, laps[n].tire_life, laps[n].fresh_tire) for n in (1, 2, 3, 4)] == [
        (1, 1, True), (1, 2, True), (2, 8, False), (2, 9, False)]
    assert laps[2].pit_in_time_ms == pytest.approx(300000.0)  # seconds -> milliseconds
    assert laps[3].pit_out_time_ms == pytest.approx(323500.0)
    assert laps[2].pit_out_time_ms is None and laps[3].pit_in_time_ms is None  # empty where FastF1 has none
    assert laps[1].pit_in_time_ms is None and laps[4].pit_out_time_ms is None
    assert isinstance(laps[1].stint, int) and isinstance(laps[1].tire_life, int)  # not 1.0


def test_an_unknown_fresh_tyre_is_stored_as_null_not_true(db_session):
    laps = laps_df([("NOR", 1, 90.0, "SOFT", {"Stint": 1.0, "TyreLife": 1.0, "FreshTyre": NaN}),
                    ("NOR", 2, 90.0, "SOFT", {"Stint": 1.0, "TyreLife": 2.0, "FreshTyre": False})])
    store(db_session, RACE, "Race", laps=laps)

    stored = stored_laps(db_session, "norris")
    assert stored[1].fresh_tire is None  # bool(nan) is True, so this must be handled on purpose
    assert stored[2].fresh_tire is False


def test_a_lap_with_no_stint_info_keeps_its_other_data(db_session):
    laps = laps_df([("NOR", 1, 90.0, "SOFT", {"Stint": NaN, "TyreLife": NaN, "FreshTyre": NaN}),
                    ("NOR", 2, 90.0, "SOFT", detail(1, 2, True))])
    store(db_session, RACE, "Race", laps=laps)

    first = stored_laps(db_session, "norris")[1]
    assert (first.stint, first.tire_life, first.fresh_tire) == (None, None, None)
    assert first.lap_time_ms == pytest.approx(90000.0) and first.tire_compound == "SOFT"


def test_laps_from_a_session_without_the_tyre_columns_still_load(db_session):
    # laps_df with no details has no Stint / TyreLife / ... columns at all
    store(db_session, RACE, "Race", laps=laps_df([("NOR", 1, 90.0, "SOFT"), ("NOR", 2, 91.0, "SOFT")]))

    laps = stored_laps(db_session, "norris")
    assert len(laps) == 2
    assert all(lap.stint is None and lap.pit_in_time_ms is None for lap in laps.values())


def test_rerunning_fills_in_the_columns_on_laps_loaded_before_they_existed(db_session):
    """This is what the lap backfill relies on: same laps, no duplicates, new columns filled."""
    race_id = store(db_session, RACE, "Race",
                    laps=laps_df([("NOR", 1, 90.0, "MEDIUM"), ("NOR", 2, 91.0, "HARD")]))
    assert stored_laps(db_session, "norris")[2].stint is None

    store(db_session, RACE, "Race", race_id, laps=STINT_LAPS)

    laps = stored_laps(db_session, "norris")
    assert count(db_session, LapSummary) == 4  # lap 1 and 2 were updated, 3 and 4 are new
    assert [laps[n].stint for n in (1, 2, 3, 4)] == [1, 1, 2, 2]
    assert laps[2].pit_in_time_ms == pytest.approx(300000.0)
    assert laps[2].lap_time_ms == pytest.approx(91000.0)  # the existing data is still right


# --- ingest_weekend (FastF1 replaced by stubs) --------------------------------------


@pytest.fixture
def fake_fastf1(monkeypatch):
    """ff1.get_event / ff1.get_session answer from a dict keyed by session identifier."""
    state = {"event_format": "conventional", "sessions": {}, "requested": []}

    def get_event(year, round_num):
        return {"EventFormat": state["event_format"]}

    def get_session(year, round_num, identifier):
        state["requested"].append(identifier)
        return state["sessions"][identifier]

    monkeypatch.setattr(ingest_race.ff1, "get_event", get_event)
    monkeypatch.setattr(ingest_race.ff1, "get_session", get_session)
    return state


def test_sprint_weekend_stores_all_three_sessions(db_session, fake_fastf1):
    fake_fastf1["event_format"] = "sprint_qualifying"
    fake_fastf1["sessions"] = {
        "Q": StubSession(QUALI),
        "S": StubSession(SPRINT, laps=laps_df([("NOR", 1, 80.0, "SOFT")])),
        "R": StubSession(RACE, laps=LAPS),
    }

    stored = ingest_weekend(db_session, SEASON, 1)

    assert stored == ["Qualifying", "Sprint", "Race"]
    assert count(db_session, SessionResult) == 9
    assert count(db_session, LapSummary, session_type="Sprint") == 1
    assert count(db_session, LapSummary, session_type="Race") == 4
    assert fake_fastf1["sessions"]["Q"].load_kwargs["laps"] is False  # no qualifying laps wanted
    assert fake_fastf1["sessions"]["R"].load_kwargs["laps"] is True
    assert count(db_session, Race) == 1


def test_conventional_weekend_never_asks_for_a_sprint(db_session, fake_fastf1):
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=LAPS)}

    stored = ingest_weekend(db_session, SEASON, 1)

    assert stored == ["Qualifying", "Race"]
    assert "S" not in fake_fastf1["requested"]


def test_session_without_results_is_skipped(db_session, fake_fastf1):
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession()}  # race not published yet

    stored = ingest_weekend(db_session, SEASON, 1)

    assert stored == ["Qualifying"]
    assert count(db_session, SessionResult, session_type="Race") == 0


class NoLapsSession(StubSession):
    """What FastF1 gives you after "Failed to load timing data!": asking for
    session.laps raises instead of returning a table."""

    @property
    def laps(self):
        raise DataNotLoadedError("The data you are trying to access has not been loaded yet.")

    @laps.setter
    def laps(self, value):
        pass


def test_missing_lap_data_does_not_lose_the_results(db_session, fake_fastf1, capsys):
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": NoLapsSession(RACE)}

    stored = ingest_weekend(db_session, SEASON, 1)

    assert stored == ["Qualifying", "Race"]
    assert count(db_session, SessionResult) == 6  # Qualifying and Race results are both kept
    assert count(db_session, LapSummary) == 0
    assert "Skipping Race laps" in capsys.readouterr().out


def test_other_errors_while_storing_laps_still_stop_the_run(db_session, fake_fastf1):
    unknown_driver = laps_df([("XXX", 1, 90.0, "SOFT")])  # not in the results: a real bug, not missing data
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=unknown_driver)}

    with pytest.raises(KeyError):
        ingest_weekend(db_session, SEASON, 1)


def test_running_a_weekend_twice_changes_nothing(db_session, fake_fastf1):
    fake_fastf1["event_format"] = "sprint"
    fake_fastf1["sessions"] = {
        "Q": StubSession(QUALI), "S": StubSession(SPRINT, laps=LAPS), "R": StubSession(RACE, laps=LAPS)}

    ingest_weekend(db_session, SEASON, 1)
    ingest_weekend(db_session, SEASON, 1)

    assert count(db_session, SessionResult) == 9
    assert count(db_session, LapSummary) == 8  # 4 Race + 4 Sprint (same LAPS in both)
    assert count(db_session, Race) == 1
    assert count(db_session, Driver) == 3


def test_results_only_weekend_never_asks_for_laps_and_stores_none(db_session, fake_fastf1):
    fake_fastf1["event_format"] = "sprint"
    fake_fastf1["sessions"] = {
        "Q": StubSession(QUALI), "S": StubSession(SPRINT, laps=LAPS), "R": StubSession(RACE, laps=LAPS)}

    stored = ingest_weekend(db_session, SEASON, 1, with_laps=False)

    assert stored == ["Qualifying", "Sprint", "Race"]
    assert count(db_session, SessionResult) == 9
    assert count(db_session, LapSummary) == 0
    for identifier in ("Q", "S", "R"):
        assert fake_fastf1["sessions"][identifier].load_kwargs["laps"] is False


def test_results_only_run_over_a_loaded_round_keeps_its_laps(db_session, fake_fastf1):
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=LAPS)}
    ingest_weekend(db_session, SEASON, 1)  # the normal full load
    assert count(db_session, LapSummary) == 4

    ingest_weekend(db_session, SEASON, 1, with_laps=False)

    assert count(db_session, LapSummary) == 4  # untouched
    assert count(db_session, SessionResult) == 6


# --- backfill_classified_position.py ------------------------------------------------


def test_backfill_visits_every_stored_round_once_and_asks_for_results_only(db_session):
    for season, round_num in [(2026, 2), (2025, 1), (2025, 2), (2026, 1)]:
        db_session.add(Race(season=season, round_num=round_num, race_name="x", circuit_name="x"))
    db_session.flush()
    calls = []

    def fake_ingest(db, year, round_num, *, with_laps):
        calls.append((year, round_num, with_laps))
        return ["Race"]

    done = backfill(db_session, ingest=fake_ingest)

    assert calls == [(2025, 1, False), (2025, 2, False), (2026, 1, False), (2026, 2, False)]
    assert [(y, r) for y, r, _ in done] == [(2025, 1), (2025, 2), (2026, 1), (2026, 2)]


def test_backfill_can_be_limited_to_one_season(db_session):
    for season, round_num in [(2025, 1), (2026, 1), (2026, 2)]:
        db_session.add(Race(season=season, round_num=round_num, race_name="x", circuit_name="x"))
    db_session.flush()
    calls = []

    backfill(db_session, season=2026, ingest=lambda db, y, r, *, with_laps: calls.append((y, r)) or ["Race"])

    assert calls == [(2026, 1), (2026, 2)]


def test_backfill_fills_the_codes_for_a_round_that_has_none(db_session, fake_fastf1):
    """End to end with the stub FastF1: a stored round with no codes gets them, and
    no rows or laps are added."""
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=LAPS)}
    ingest_weekend(db_session, SEASON, 1)
    db_session.query(SessionResult).update({"classified_position": None})  # as before the migration
    db_session.flush()
    fake_fastf1["sessions"] = {
        "Q": StubSession(QUALI),
        "R": StubSession(results_df([
            ("NOR", "norris", "McLaren", 2.0, 1.0, 25.0, "Finished", "1"),
            ("PIA", "piastri", "McLaren", 1.0, 2.0, 18.0, "Finished", "2"),
            ("VER", "verstappen", "Red Bull", 3.0, NaN, 0.0, "Engine", "R")]))}

    backfill(db_session)

    assert classified_codes(db_session) == {"norris": "1", "piastri": "2", "verstappen": "R"}
    assert count(db_session, SessionResult) == 6
    assert count(db_session, LapSummary) == 4


# --- backfill_lap_details.py ---------------------------------------------------------------


def loaded_round(db, season, round_num, *, with_details, session_types=("Race",)):
    """A round already in the database: a Race result, and Race (and Sprint) laps, with or
    without the stint column filled in."""
    team = db.query(Constructor).filter_by(name="BF Team").one_or_none() or Constructor(name="BF Team")
    driver = db.query(Driver).filter_by(driver_ref="bf").one_or_none() or Driver(
        driver_ref="bf", code="BFD", number=7, full_name="Bf Driver", nationality="x")
    race = Race(season=season, round_num=round_num, race_name=f"R{round_num}", circuit_name="x")
    db.add_all([team, driver, race])
    db.flush()
    db.add(SessionResult(driver_id=driver.id, race_id=race.id, team_id=team.id, session_type="Race",
                         position_finished=1, points_scored=25.0, status="Finished"))
    for session_type in session_types:
        for number in (1, 2):
            db.add(LapSummary(driver_id=driver.id, race_id=race.id, session_type=session_type,
                              lap_number=number, lap_time_ms=90000.0,
                              stint=1 if with_details else None))
    db.flush()
    return race


def set_stint(db, season, round_num, value):
    """Stand-in for what the real ingest does to a round's lap rows."""
    race_id = db.scalar(select(Race.id).where(Race.season == season, Race.round_num == round_num))
    db.execute(update(LapSummary).where(LapSummary.race_id == race_id).values(stint=value))


def test_backfill_picks_only_rounds_that_still_need_the_columns(db_session):
    loaded_round(db_session, 2025, 1, with_details=False)                   # needs it
    loaded_round(db_session, 2025, 2, with_details=True)                    # already done
    loaded_round(db_session, 2025, 3, with_details=True, session_types=("Race", "Sprint"))
    sprint = db_session.query(LapSummary).filter_by(session_type="Sprint").first()
    sprint.stint = None                                                     # only its Sprint laps lack it
    race4 = loaded_round(db_session, 2026, 1, with_details=False)           # another season
    db_session.query(LapSummary).filter_by(race_id=race4.id).delete()       # results but no laps at all
    # a round with only a Qualifying result: not a race, never needs laps
    quali_only = Race(season=2025, round_num=9, race_name="Q", circuit_name="x")
    db_session.add(quali_only)
    db_session.flush()
    team = db_session.query(Constructor).filter_by(name="BF Team").one()
    driver = db_session.query(Driver).filter_by(driver_ref="bf").one()
    db_session.add(SessionResult(driver_id=driver.id, race_id=quali_only.id, team_id=team.id,
                                 session_type="Qualifying", status=""))
    db_session.flush()

    assert backfill_lap_details.rounds_needing_details(db_session) == [(2025, 1), (2025, 3), (2026, 1)]
    assert backfill_lap_details.rounds_needing_details(db_session, [2026]) == [(2026, 1)]
    assert backfill_lap_details.rounds_needing_details(db_session, [2025, 2026]) == [
        (2025, 1), (2025, 3), (2026, 1)]


def test_backfill_loads_laps_for_each_round_and_a_second_run_has_nothing_left_to_do(db_session, capsys):
    loaded_round(db_session, 2025, 1, with_details=False)
    loaded_round(db_session, 2025, 2, with_details=False)
    calls = []

    def fake_ingest(db, year, round_num, *, with_laps):
        calls.append((year, round_num, with_laps))
        set_stint(db, year, round_num, 1)  # what the real ingest does to the rows
        return ["Race"]

    done, failed = backfill_lap_details.backfill(db_session, ingest=fake_ingest)

    assert calls == [(2025, 1, True), (2025, 2, True)]  # laps ARE wanted, unlike the other backfill
    assert [(y, r) for y, r, _ in done] == [(2025, 1), (2025, 2)] and failed == []
    assert "[2/2] 2025 round 2 done" in capsys.readouterr().out

    again, _ = backfill_lap_details.backfill(db_session, ingest=fake_ingest)
    assert again == [] and len(calls) == 2  # nothing visited twice


def test_one_failing_round_does_not_stop_the_others_or_undo_what_it_wrote(db_session, capsys):
    loaded_round(db_session, 2025, 1, with_details=False)
    loaded_round(db_session, 2025, 2, with_details=False)
    loaded_round(db_session, 2025, 3, with_details=False)

    def flaky_ingest(db, year, round_num, *, with_laps):
        # writes something, then fails halfway through round 2
        set_stint(db, year, round_num, 9)
        if round_num == 2:
            raise ConnectionError("no internet")
        return ["Race"]

    done, failed = backfill_lap_details.backfill(db_session, ingest=flaky_ingest)

    assert [r for _, r, _ in done] == [1, 3]
    assert failed == [(2025, 2, "ConnectionError: no internet")]
    assert "FAILED" in capsys.readouterr().out
    db_session.expire_all()  # re-read the rows from the database, not from Python's memory
    stints = {n: {stint for (stint,) in db_session.execute(
        select(LapSummary.stint).join(Race, Race.id == LapSummary.race_id).where(Race.round_num == n))}
        for n in (1, 2, 3)}
    assert stints == {1: {9}, 2: {None}, 3: {9}}  # round 2's half-done write was rolled back
    assert backfill_lap_details.rounds_needing_details(db_session) == [(2025, 2)]  # it is retried next run


class CommitSpy:
    """Wraps the test session and counts commit() calls. The test session never really commits
    (the fixture rolls everything back), so this is how a test can see WHEN a commit happens."""

    def __init__(self, db):
        self._db = db
        self.commits = 0

    def __getattr__(self, name):
        return getattr(self._db, name)

    def commit(self):
        self.commits += 1


def test_every_finished_round_is_committed_on_its_own_and_a_failed_one_is_not(db_session):
    """Stopping with Ctrl+C must not lose finished rounds, so each one is committed as soon as
    it is done, not all at the end."""
    for round_num in (1, 2, 3):
        loaded_round(db_session, 2025, round_num, with_details=False)
    spy = CommitSpy(db_session)
    seen_commits = []

    def ingest(db, year, round_num, *, with_laps):
        seen_commits.append(spy.commits)  # how many commits had happened before this round began
        if round_num == 2:
            raise ConnectionError("boom")
        set_stint(db, year, round_num, 1)
        return ["Race"]

    backfill_lap_details.backfill(spy, ingest=ingest)

    assert seen_commits == [0, 1, 1]  # round 1 was committed before round 2 started
    assert spy.commits == 2           # rounds 1 and 3; the failed round 2 never was


def test_backfill_end_to_end_with_the_stub_fastf1(db_session, fake_fastf1):
    """Laps loaded the old way (no stints) are filled in by the real ingest code, without
    duplicating anything."""
    fake_fastf1["sessions"] = {
        "Q": StubSession(QUALI),
        "R": StubSession(RACE, laps=laps_df([("NOR", 1, 90.0, "MEDIUM"), ("NOR", 2, 91.0, "HARD")]))}
    ingest_weekend(db_session, SEASON, 1)
    assert backfill_lap_details.rounds_needing_details(db_session) == [(SEASON, 1)]
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=STINT_LAPS)}

    done, failed = backfill_lap_details.backfill(db_session)

    assert [(y, r) for y, r, _ in done] == [(SEASON, 1)] and failed == []
    assert [lap.stint for lap in stored_laps(db_session, "norris").values()] == [1, 1, 2, 2]
    assert count(db_session, LapSummary) == 4
    assert backfill_lap_details.rounds_needing_details(db_session) == []
