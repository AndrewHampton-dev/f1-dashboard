from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.main import app
from backend.models import Constructor, Driver, Race, SessionResult

SEASON = 2025


@pytest.fixture
def client(db_session):
    """A fake web client that talks to the API, using the rollback test DB session."""

    def override_get_db():
        # Instead of opening a fresh session (and a real commit), hand every
        # request the same `db_session` the other tests use. The real get_db is
        # never run, so nothing is committed and the rollback in conftest.py
        # undoes everything at the end of each test.
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()  # don't leak the override into other tests


@pytest.fixture
def small_season(db_session):
    """3 drivers and 3 teams, one finished race, and two races still to come.

    The upcoming race dates are worked out from today's date, because the API
    uses the real clock to decide which races are "remaining".
    """
    today = datetime.now(timezone.utc).date()

    mclaren = Constructor(name="McLaren")
    ferrari = Constructor(name="Ferrari")
    red_bull = Constructor(name="Red Bull")
    norris = Driver(driver_ref="norris", code="NOR", number=4,
                    full_name="Lando Norris", nationality="British")
    leclerc = Driver(driver_ref="leclerc", code="LEC", number=16,
                     full_name="Charles Leclerc", nationality="Monegasque")
    verstappen = Driver(driver_ref="verstappen", code="VER", number=1,
                        full_name="Max Verstappen", nationality="Dutch")
    finished = Race(season=SEASON, round_num=1, race_name="Bahrain Grand Prix",
                    circuit_name="Sakhir", event_date=today - timedelta(days=30))
    next_up = Race(season=SEASON, round_num=2, race_name="Upcoming Grand Prix",
                   circuit_name="Soon", event_date=today + timedelta(days=7))
    last_one = Race(season=SEASON, round_num=3, race_name="Finale Grand Prix",
                    circuit_name="Later", event_date=today + timedelta(days=14))
    db_session.add_all([mclaren, ferrari, red_bull, norris, leclerc, verstappen,
                        finished, next_up, last_one])
    db_session.flush()  # flush so the rows get ids

    for driver, team, finish, points in [
        (norris, mclaren, 1, 25.0), (leclerc, ferrari, 2, 18.0), (verstappen, red_bull, 3, 15.0),
    ]:
        db_session.add(SessionResult(
            driver_id=driver.id, race_id=finished.id, team_id=team.id,
            grid_position=finish, position_finished=finish, points_scored=points,
            status="finished", session_type="Race"))
    db_session.flush()
    return {"next_race_date": today + timedelta(days=7)}


# The standings maths is already tested in test_repositories.py and the home page
# maths in test_services.py. These tests only check what the API adds:
# URL -> JSON, status codes, and input validation.


def test_driver_standings_returns_json(client, small_season):
    response = client.get(f"/standings/{SEASON}/drivers")

    assert response.status_code == 200
    assert response.json() == [
        {"position": 1, "name": "Lando Norris", "team": "McLaren", "points": 25, "wins": 1},
        {"position": 2, "name": "Charles Leclerc", "team": "Ferrari", "points": 18, "wins": 0},
        {"position": 3, "name": "Max Verstappen", "team": "Red Bull", "points": 15, "wins": 0},
    ]


def test_constructor_standings_returns_json(client, small_season):
    response = client.get(f"/standings/{SEASON}/constructors")

    assert response.status_code == 200
    assert response.json() == [
        {"position": 1, "team": "McLaren", "points": 25, "wins": 1},
        {"position": 2, "team": "Ferrari", "points": 18, "wins": 0},
        {"position": 3, "team": "Red Bull", "points": 15, "wins": 0},
    ]


def test_home_returns_dashboard(client, small_season):
    response = client.get(f"/home/{SEASON}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"constructor_summary", "driver_summary", "race_info",
                         "constructor_standings", "driver_standings"}
    assert body["driver_summary"]["leader_name"] == "Lando Norris"
    assert body["driver_summary"]["leader_points_gap"] == 7
    assert body["constructor_summary"]["leader_name"] == "McLaren"
    assert body["race_info"] == {
        "race_remaining": 2,
        "next_race": "Upcoming Grand Prix",
        "next_race_date": small_season["next_race_date"].isoformat(),
    }
    assert len(body["driver_standings"]) == 3
    assert len(body["constructor_standings"]) == 3


# parametrize runs the same test once per value, so one test covers every endpoint.
@pytest.mark.parametrize("path", [
    "/standings/1999/drivers",
    "/standings/1999/constructors",
    "/home/1999",
])
def test_unknown_season_returns_404(client, small_season, path):
    response = client.get(path)

    assert response.status_code == 404
    assert "1999" in response.json()["detail"]


@pytest.mark.parametrize("path", [
    "/standings/abc/drivers",
    "/standings/abc/constructors",
    "/home/abc",
])
def test_non_integer_season_returns_422(client, path):
    # FastAPI rejects this itself, before our function runs.
    response = client.get(path)

    assert response.status_code == 422


# --- Driver head-to-head endpoints ---------------------------------------------


def test_seasons_lists_seasons_with_results(client, small_season):
    response = client.get("/seasons")

    assert response.status_code == 200
    assert response.json() == [SEASON]


def test_seasons_is_empty_list_when_nothing_loaded(client):
    response = client.get("/seasons")

    assert response.status_code == 200
    assert response.json() == []


def test_season_teams_returns_teams_with_drivers(client, small_season):
    response = client.get(f"/seasons/{SEASON}/teams")

    assert response.status_code == 200
    assert response.json() == [
        {"team": "Ferrari", "drivers": [
            {"driver_ref": "leclerc", "code": "LEC", "full_name": "Charles Leclerc"}]},
        {"team": "McLaren", "drivers": [
            {"driver_ref": "norris", "code": "NOR", "full_name": "Lando Norris"}]},
        {"team": "Red Bull", "drivers": [
            {"driver_ref": "verstappen", "code": "VER", "full_name": "Max Verstappen"}]},
    ]


def test_head_to_head_returns_both_drivers(client, small_season):
    response = client.get(f"/seasons/{SEASON}/head-to-head",
                          params={"driver1": "norris", "driver2": "leclerc"})

    assert response.status_code == 200
    assert response.json() == {
        "first_driver_name": "Lando Norris", "first_driver_team": "McLaren",
        "first_driver_races": 1, "first_driver_points": 25.0, "first_driver_wins": 1,
        "first_driver_poles": 0, "first_driver_dnf": 0,
        "first_driver_avg_qualifying_position": None,  # no Qualifying rows in this fixture
        "first_driver_avg_grid_position": 1.0, "first_driver_avg_finish_position": 1.0,
        "second_driver_name": "Charles Leclerc", "second_driver_team": "Ferrari",
        "second_driver_races": 1, "second_driver_points": 18.0, "second_driver_wins": 0,
        "second_driver_poles": 0, "second_driver_dnf": 0,
        "second_driver_avg_qualifying_position": None,
        "second_driver_avg_grid_position": 2.0, "second_driver_avg_finish_position": 2.0,
    }


def test_season_teams_unknown_season_returns_404(client, small_season):
    response = client.get("/seasons/1999/teams")

    assert response.status_code == 404
    assert "1999" in response.json()["detail"]


def test_head_to_head_unknown_driver_returns_404(client, small_season):
    response = client.get(f"/seasons/{SEASON}/head-to-head",
                          params={"driver1": "norris", "driver2": "nobody"})

    assert response.status_code == 404
    assert "nobody" in response.json()["detail"]


def test_head_to_head_same_driver_twice_returns_400(client, small_season):
    response = client.get(f"/seasons/{SEASON}/head-to-head",
                          params={"driver1": "norris", "driver2": "norris"})

    assert response.status_code == 400


@pytest.mark.parametrize("params", [{"driver1": "norris"}, {"driver2": "norris"}, {}])
def test_head_to_head_missing_driver_returns_422(client, params):
    response = client.get(f"/seasons/{SEASON}/head-to-head", params=params)

    assert response.status_code == 422


def test_head_to_head_non_integer_season_returns_422(client):
    response = client.get("/seasons/abc/head-to-head", params={"driver1": "a", "driver2": "b"})

    assert response.status_code == 422


# --- Driver history endpoints --------------------------------------------------


def test_drivers_lists_everyone_with_a_race_by_name(client, small_season):
    response = client.get("/drivers")

    assert response.status_code == 200
    assert response.json() == [
        {"driver_ref": "leclerc", "code": "LEC", "full_name": "Charles Leclerc"},
        {"driver_ref": "norris", "code": "NOR", "full_name": "Lando Norris"},
        {"driver_ref": "verstappen", "code": "VER", "full_name": "Max Verstappen"},
    ]


def test_drivers_is_empty_list_when_nothing_loaded(client):
    response = client.get("/drivers")

    assert response.status_code == 200
    assert response.json() == []


def test_driver_season_returns_the_season_line(client, small_season):
    response = client.get(f"/seasons/{SEASON}/drivers/norris")

    assert response.status_code == 200
    assert response.json() == {
        "driver_ref": "norris", "name": "Lando Norris", "code": "NOR", "season": SEASON,
        "teams": ["McLaren"], "races": 1, "points": 25.0, "wins": 1, "poles": 0, "dnfs": 0,
        "avg_qualifying": None, "avg_grid": 1.0, "avg_finish": 1.0,
    }


@pytest.mark.parametrize("path", [
    f"/seasons/{SEASON}/drivers/nobody",   # no such driver
    "/seasons/1999/drivers/norris",        # no race that season
])
def test_driver_season_without_results_returns_404(client, small_season, path):
    response = client.get(path)

    assert response.status_code == 404
    assert "no race results" in response.json()["detail"].lower()


def test_driver_season_non_integer_season_returns_422(client):
    assert client.get("/seasons/abc/drivers/norris").status_code == 422


def test_driver_career_returns_totals_and_seasons(client, small_season):
    response = client.get("/drivers/norris/career")

    assert response.status_code == 200
    line = {"races": 1, "points": 25.0, "wins": 1, "poles": 0, "dnfs": 0,
            "avg_qualifying": None, "avg_grid": 1.0, "avg_finish": 1.0}
    assert response.json() == {
        "driver_ref": "norris", "name": "Lando Norris", "code": "NOR",
        "nationality": "British", "teams": ["McLaren"],
        "totals": line,
        "seasons": [{"season": SEASON, "teams": ["McLaren"], **line}],
    }


def test_driver_career_unknown_driver_returns_404(client, small_season):
    response = client.get("/drivers/nobody/career")

    assert response.status_code == 404
    assert "nobody" in response.json()["detail"]


# --- average qualifying -----------------------------------------------------

def test_avg_qualifying_reaches_every_endpoint(client, small_season, db_session):
    """Leclerc qualified P4 in round 1 and P6 in round 2, so his average is 5.0 (his average
    starting grid stays 2.0: they are different numbers). Norris has no Qualifying rows."""
    leclerc = db_session.query(Driver).filter_by(driver_ref="leclerc").one()
    ferrari = db_session.query(Constructor).filter_by(name="Ferrari").one()
    for round_num, position in ((1, 4), (2, 6)):
        race = db_session.query(Race).filter_by(season=SEASON, round_num=round_num).one()
        db_session.add(SessionResult(
            driver_id=leclerc.id, race_id=race.id, team_id=ferrari.id, session_type="Qualifying",
            position_finished=position, points_scored=0.0, status=""))
    db_session.flush()

    h2h = client.get(f"/seasons/{SEASON}/head-to-head",
                     params={"driver1": "norris", "driver2": "leclerc"}).json()
    assert h2h["second_driver_avg_qualifying_position"] == 5.0
    assert h2h["second_driver_avg_grid_position"] == 2.0
    assert h2h["first_driver_avg_qualifying_position"] is None

    season_line = client.get(f"/seasons/{SEASON}/drivers/leclerc").json()
    assert season_line["avg_qualifying"] == 5.0 and season_line["avg_grid"] == 2.0

    career = client.get("/drivers/leclerc/career").json()
    assert career["totals"]["avg_qualifying"] == 5.0
    assert career["seasons"][0]["avg_qualifying"] == 5.0


# --- half points -----------------------------------------------------------
# A race that is stopped early pays half points (Belgium 2021 gave P1 12.5), so
# points are not always whole numbers.


@pytest.fixture
def half_points_season(db_session):
    """One finished race that paid half points: P1 12.5, P2 9, P3 7.5. One race to come."""
    today = datetime.now(timezone.utc).date()
    teams = [Constructor(name=n) for n in ["McLaren", "Ferrari", "Red Bull"]]
    drivers = [
        Driver(driver_ref="norris", code="NOR", number=4, full_name="Lando Norris", nationality="British"),
        Driver(driver_ref="leclerc", code="LEC", number=16, full_name="Charles Leclerc", nationality="Monegasque"),
        Driver(driver_ref="verstappen", code="VER", number=1, full_name="Max Verstappen", nationality="Dutch"),
    ]
    short_race = Race(season=SEASON, round_num=1, race_name="Rain-shortened Grand Prix",
                      circuit_name="Spa", event_date=today - timedelta(days=30))
    next_up = Race(season=SEASON, round_num=2, race_name="Upcoming Grand Prix",
                   circuit_name="Soon", event_date=today + timedelta(days=7))
    db_session.add_all([*teams, *drivers, short_race, next_up])
    db_session.flush()
    for finish, (driver, team, points) in enumerate(
            zip(drivers, teams, [12.5, 9.0, 7.5]), start=1):
        db_session.add(SessionResult(
            driver_id=driver.id, race_id=short_race.id, team_id=team.id,
            grid_position=finish, position_finished=finish, points_scored=points,
            status="finished", session_type="Race"))
    db_session.flush()


def test_driver_standings_keep_half_points(client, half_points_season):
    body = client.get(f"/standings/{SEASON}/drivers").json()

    assert [row["points"] for row in body] == [12.5, 9.0, 7.5]


def test_constructor_standings_keep_half_points(client, half_points_season):
    body = client.get(f"/standings/{SEASON}/constructors").json()

    assert [row["points"] for row in body] == [12.5, 9.0, 7.5]


def test_home_points_and_gaps_keep_half_points(client, half_points_season):
    body = client.get(f"/home/{SEASON}").json()

    for summary in (body["driver_summary"], body["constructor_summary"]):
        assert summary["leader_points"] == 12.5
        assert summary["leader_points_gap"] == 3.5          # 12.5 - 9
        assert summary["second_challenger_points"] == 9.0
        assert summary["second_challenger_points_gap"] == 3.5
        assert summary["third_challenger_points"] == 7.5
        assert summary["third_challenger_points_gap"] == 5.0  # 12.5 - 7.5
