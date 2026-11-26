"""Tests for backend/ingest_race.py.

FastF1 is never called: tiny stand-in sessions are built from DataFrames with the
same column names FastF1 uses, so these run offline and fast.
"""
import numpy as np
import pandas as pd
import pytest
from fastf1.exceptions import DataNotLoadedError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend import ingest_race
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
    """rows: (abbr, driver_id, team, grid, position, points, status)"""
    return pd.DataFrame(
        [{"DriverId": ref, "Abbreviation": abbr, "DriverNumber": str(i + 1), "FullName": ref.title(),
          "TeamName": team, "GridPosition": grid, "Position": pos, "Points": pts, "Status": status}
         for i, (abbr, ref, team, grid, pos, pts, status) in enumerate(rows)])


def laps_df(rows):
    """rows: (abbr, lap_number, lap_time_seconds | None, compound)"""
    def seconds(value):
        return float("nan") if value is None else value

    df = pd.DataFrame(
        [{"Driver": abbr, "LapNumber": float(n),  # FastF1 stores lap numbers as floats
          "LapTime": seconds(t),
          "Sector1Time": seconds(t) / 3,
          "Sector2Time": seconds(t) / 3,
          "Sector3Time": seconds(t) / 3,
          "Compound": compound}
         for abbr, n, t, compound in rows])
    # Turn the plain seconds into timedelta columns in one step (NaN becomes NaT). Putting
    # pd.NaT and Timedelta objects side by side in a list is what triggers NumPy's warning.
    for column in ("LapTime", "Sector1Time", "Sector2Time", "Sector3Time"):
        df[column] = pd.to_timedelta(df[column], unit="s")
    return df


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
    assert (row.grid_position, row.position_finished,
            row.points_scored, row.status) == (5, 3, 15.0, "+1 Lap")
    assert db_session.get(Constructor, row.team_id).name == "Williams"


def test_rerun_of_one_session_leaves_the_other_sessions_alone(db_session):
    race_id = store(db_session, RACE, "Race")
    store(db_session, SPRINT, "Sprint", race_id)
    store(db_session, SPRINT, "Sprint", race_id)  # same session again

    assert count(db_session, SessionResult, session_type="Sprint") == 3
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    race_row = db_session.query(SessionResult).filter_by(
        driver_id=norris.id, session_type="Race").one()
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
    team, driver = Constructor(name="T"), Driver(
        driver_ref="d", code="D", number=1, full_name="D", nationality="")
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
    quali = db_session.query(SessionResult).filter_by(
        driver_id=verstappen.id, session_type="Qualifying").one()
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
    assert (norris.races, norris.points, norris.wins,
            norris.poles, norris.dnfs) == (1, 33.0, 1, 1, 0)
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
    ("NOR", 1, 92.5, "MEDIUM"), ("NOR", 2, 91.0, "MEDIUM"), ("NOR", 3, None, "HARD"),  # no time: skipped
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


def test_laps_without_a_time_are_skipped(db_session):
    store(db_session, RACE, "Race", laps=LAPS)

    assert count(db_session, LapSummary) == 3


def test_race_and_sprint_laps_do_not_overwrite_each_other(db_session):
    race_id = store(db_session, RACE, "Race", laps=LAPS)
    sprint_laps = laps_df([("NOR", 1, 80.0, "SOFT"), ("NOR", 2, 81.0, "SOFT")])
    store(db_session, SPRINT, "Sprint", race_id, laps=sprint_laps)

    assert count(db_session, LapSummary) == 5
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    race_lap1 = db_session.query(LapSummary).filter_by(
        driver_id=norris.id, session_type="Race", lap_number=1).one()
    assert race_lap1.lap_time_ms == pytest.approx(92500.0)


def test_rerunning_laps_updates_them_without_duplicates(db_session):
    race_id = store(db_session, RACE, "Race", laps=LAPS)
    corrected = laps_df([("NOR", 1, 90.0, "SOFT")])
    store(db_session, RACE, "Race", race_id, laps=corrected)

    assert count(db_session, LapSummary) == 3
    norris = db_session.query(Driver).filter_by(driver_ref="norris").one()
    lap1 = db_session.query(LapSummary).filter_by(driver_id=norris.id, lap_number=1).one()
    assert (lap1.lap_time_ms, lap1.tire_compound) == (pytest.approx(90000.0), "SOFT")


def test_every_lap_is_stored_when_there_is_more_than_one_batch(db_session, monkeypatch):
    monkeypatch.setattr(ingest_race, "LAP_BATCH", 3)
    many = laps_df([("NOR", n, 90.0 + n, "MEDIUM") for n in range(1, 11)])  # 10 laps -> 4 batches
    store(db_session, RACE, "Race", laps=many)

    assert count(db_session, LapSummary) == 10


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
    assert count(db_session, LapSummary, session_type="Race") == 3
    assert fake_fastf1["sessions"]["Q"].load_kwargs["laps"] is False  # no qualifying laps wanted
    assert fake_fastf1["sessions"]["R"].load_kwargs["laps"] is True
    assert count(db_session, Race) == 1


def test_conventional_weekend_never_asks_for_a_sprint(db_session, fake_fastf1):
    fake_fastf1["sessions"] = {"Q": StubSession(QUALI), "R": StubSession(RACE, laps=LAPS)}

    stored = ingest_weekend(db_session, SEASON, 1)

    assert stored == ["Qualifying", "Race"]
    assert "S" not in fake_fastf1["requested"]


def test_session_without_results_is_skipped(db_session, fake_fastf1):
    fake_fastf1["sessions"] = {"Q": StubSession(
        QUALI), "R": StubSession()}  # race not published yet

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
    # not in the results: a real bug, not missing data
    unknown_driver = laps_df([("XXX", 1, 90.0, "SOFT")])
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
    assert count(db_session, LapSummary) == 6
    assert count(db_session, Race) == 1
    assert count(db_session, Driver) == 3
