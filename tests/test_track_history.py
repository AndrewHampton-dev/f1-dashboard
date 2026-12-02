"""Tests for the Individual Tracks queries and endpoint. The expected numbers are worked out by
hand in the fixture's docstring, not copied from the code's output.
"""
import pytest
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.Driver_History import get_driver_career
from backend.head_to_head import NoResultsError
from backend.main import app
from backend.models import Constructor, Driver, Race, SessionResult
from backend.track_history import CIRCUIT_ALIASES, get_driver_tracks


def add_result(db, driver, race, team, session_type="Race", grid=None, finish=None,
               points=0.0, status="Finished", classified=None):
    db.add(SessionResult(
        driver_id=driver.id, race_id=race.id, team_id=team.id, session_type=session_type,
        grid_position=grid, position_finished=finish, points_scored=points, status=status,
        classified_position=classified))


@pytest.fixture
def tracks_world(db_session):
    """Hand-calculated expectations. Norris races for McLaren, then Williams from 2025.

        season round circuit       Race name               Qualifying  Race (grid -> finish, status, points)
        2022   1     Imola         Emilia Romagna GP       P1          no Race row: he did not race (Piastri did)
        2022   2     Monza         Italian GP              P1          no Race row
        2023   1     Monza         Italian Grand Prix      P3          3 -> 2, Finished, 18
        2023   2     Albert Park   Australian Grand Prix   P6          6 -> 6, Finished, 8
        2024   1     Monza         Italian Grand Prix      P1          1 -> 1, Finished, 25 + a Sprint win worth 8
        2024   2     Spa           Belgian Grand Prix      P2          2 -> 4, "+1 Lap", 12
        2025   1     Monza         Italian Grand Prix      P5          pit lane (0) -> 20, Engine (a DNF), 0   [Williams]
        2025   2     Spa           Spa Grand Prix          (none)      6 -> 17, "Lapped" but classified "N" (an NC), 0  [Williams]
        2025   3     Suzuka        Japanese Grand Prix     P4          4 -> none, "Did not start", 0   [Williams]

    The two 2022 weekends are Qualifying-only for Norris: they must not count anywhere (Monza's
    poles and Avg Qualifying would change, and Imola would appear as a track).
    Piastri is another driver and must never leak into Norris's numbers: Monza 2023 (Qualifying
    P1, Race 1 -> 1, 25 points) and Imola 2022 (Race 2 -> 2, 18 points).

    Norris, per circuit (Avg Qualifying = mean of his Qualifying positions there; Avg Grid skips
    the pit-lane start and the DNS; Avg Finish uses classified finishes only, so no NC and no DNF):

        Monza        races 3  points 18 + (25 + 8) + 0 = 51  wins 1 (the Sprint win is not a win)
                     poles 1  DNFs 1  avg qualifying (3 + 1 + 5) / 3 = 3.0
                     avg grid (3 + 1) / 2 = 2.0  avg finish (2 + 1) / 2 = 1.5
        Spa          races 2  points 12  wins 0  poles 0  DNFs 0 (an NC is not a DNF)
                     avg qualifying 2.0 (one Qualifying result, the other weekend has none)
                     avg grid (2 + 6) / 2 = 4.0  avg finish 4.0 (the NC's P17 is left out)
        Albert Park  races 1  points 8  wins 0  poles 0  DNFs 0  qualifying 6.0  grid 6.0  finish 6.0
        Suzuka       races 1  points 0  wins 0  poles 0  DNFs 0 (a DNS is not a DNF)
                     avg qualifying 4.0 (he did qualify)  avg grid None  avg finish None

    Order: most visited first, ties by name: Monza, Spa, Albert Park, Suzuka.
    Career (2023-2025): races 7, points 18 + 8 + 33 + 12 = 71, wins 1, poles 1, DNFs 1 = the circuits added up.
    """
    mclaren = Constructor(name="McLaren")
    williams = Constructor(name="Williams")
    norris = Driver(driver_ref="norris", code="NOR", number=4,
                    full_name="Lando Norris", nationality="British")
    piastri = Driver(driver_ref="piastri", code="PIA", number=81,
                     full_name="Oscar Piastri", nationality="Australian")
    db_session.add_all([mclaren, williams, norris, piastri])
    db_session.flush()

    def race(season, round_num, name, circuit):
        r = Race(season=season, round_num=round_num, race_name=name, circuit_name=circuit)
        db_session.add(r)
        db_session.flush()
        return r

    imola22 = race(2022, 1, "Emilia Romagna GP", "Imola")
    monza22 = race(2022, 2, "Italian GP", "Monza")
    monza23 = race(2023, 1, "Italian Grand Prix", "Monza")
    albert23 = race(2023, 2, "Australian Grand Prix", "Albert Park")
    monza24 = race(2024, 1, "Italian Grand Prix", "Monza")
    spa24 = race(2024, 2, "Belgian Grand Prix", "Spa")
    monza25 = race(2025, 1, "Italian Grand Prix", "Monza")
    spa25 = race(2025, 2, "Spa Grand Prix", "Spa")  # same circuit, a different Grand Prix name
    suzuka25 = race(2025, 3, "Japanese Grand Prix", "Suzuka")

    q = "Qualifying"
    add_result(db_session, norris, imola22, mclaren, q, finish=1)
    add_result(db_session, norris, monza22, mclaren, q, finish=1)

    add_result(db_session, norris, monza23, mclaren, q, finish=3)
    add_result(db_session, norris, monza23, mclaren, grid=3, finish=2, points=18.0)
    add_result(db_session, norris, albert23, mclaren, q, finish=6)
    add_result(db_session, norris, albert23, mclaren, grid=6, finish=6, points=8.0)

    add_result(db_session, norris, monza24, mclaren, q, finish=1)
    add_result(db_session, norris, monza24, mclaren, "Sprint", grid=2, finish=1, points=8.0)
    add_result(db_session, norris, monza24, mclaren, grid=1, finish=1, points=25.0)
    add_result(db_session, norris, spa24, mclaren, q, finish=2)
    add_result(db_session, norris, spa24, mclaren, grid=2, finish=4, points=12.0, status="+1 Lap")

    add_result(db_session, norris, monza25, williams, q, finish=5)
    add_result(db_session, norris, monza25, williams, grid=0, finish=20, status="Engine")
    add_result(db_session, norris, spa25, williams, grid=6,
               finish=17, status="Lapped", classified="N")
    add_result(db_session, norris, suzuka25, williams, q, finish=4)
    add_result(db_session, norris, suzuka25, williams, grid=4, finish=None, status="Did not start")

    add_result(db_session, piastri, monza23, mclaren, q, finish=1)
    add_result(db_session, piastri, monza23, mclaren, grid=1, finish=1, points=25.0)
    add_result(db_session, piastri, imola22, mclaren, grid=2, finish=2, points=18.0)
    db_session.flush()


def circuits(tracks):
    return {track.circuit: track for track in tracks.tracks}


def stat_tuple(track):
    return (track.races, track.points, track.wins, track.poles, track.dnfs,
            track.avg_qualifying, track.avg_grid, track.avg_finish)


# --- which circuits, in which order -------------------------------------------------


def test_only_circuits_he_raced_at_are_listed_most_visited_first_then_by_name(tracks_world, db_session):
    tracks = get_driver_tracks(db_session, "norris")

    # Imola (a Qualifying-only weekend) is not there; Albert Park sorts before Suzuka (both 1 race).
    assert [t.circuit for t in tracks.tracks] == ["Monza", "Spa", "Albert Park", "Suzuka"]
    assert (tracks.driver_ref, tracks.name, tracks.code) == ("norris", "Lando Norris", "NOR")


def test_another_driver_gets_his_own_circuits(tracks_world, db_session):
    tracks = get_driver_tracks(db_session, "piastri")

    assert [t.circuit for t in tracks.tracks] == ["Imola", "Monza"]  # 1 race each, by name
    monza = circuits(tracks)["Monza"]
    assert stat_tuple(monza) == (1, 25.0, 1, 1, 0, 1.0, 1.0, 1.0)


# --- the stat line per circuit ------------------------------------------------------


def test_monza_counts_all_three_races_and_ignores_the_qualifying_only_weekend(tracks_world, db_session):
    monza = circuits(get_driver_tracks(db_session, "norris"))["Monza"]

    # poles 1, not 2, and avg qualifying 3.0, not 2.5: the 2022 pole was a weekend he did not race.
    assert stat_tuple(monza) == pytest.approx((3, 51.0, 1, 1, 1, 3.0, 2.0, 1.5))


def test_spa_an_nc_is_not_a_dnf_and_not_a_finish(tracks_world, db_session):
    spa = circuits(get_driver_tracks(db_session, "norris"))["Spa"]

    # avg finish 4.0: the NC's P17 is left out (including it would give 10.5).
    assert stat_tuple(spa) == pytest.approx((2, 12.0, 0, 0, 0, 2.0, 4.0, 4.0))


def test_a_did_not_start_counts_as_a_race_and_a_qualifying_but_not_as_a_dnf_or_a_grid_slot(
        tracks_world, db_session):
    suzuka = circuits(get_driver_tracks(db_session, "norris"))["Suzuka"]

    assert (suzuka.races, suzuka.dnfs, suzuka.avg_qualifying) == (1, 0, 4.0)
    assert suzuka.avg_grid is None and suzuka.avg_finish is None


def test_a_single_race_circuit(tracks_world, db_session):
    albert = circuits(get_driver_tracks(db_session, "norris"))["Albert Park"]

    assert stat_tuple(albert) == pytest.approx((1, 8.0, 0, 0, 0, 6.0, 6.0, 6.0))


# --- the weekends of a circuit ------------------------------------------------------


def test_monza_visits_oldest_first_with_the_team_and_sprint_points(tracks_world, db_session):
    visits = circuits(get_driver_tracks(db_session, "norris"))["Monza"].visits

    assert [(v.season, v.round_num, v.race_name, v.team) for v in visits] == [
        (2023, 1, "Italian Grand Prix", "McLaren"),
        (2024, 1, "Italian Grand Prix", "McLaren"),
        (2025, 1, "Italian Grand Prix", "Williams"),
    ]
    assert [(v.qualifying_position, v.grid_position, v.finish_position, v.outcome, v.status, v.points)
            for v in visits] == [
        (3, 3, 2, "finished", "Finished", 18.0),
        (1, 1, 1, "finished", "Finished", 33.0),  # 25 for the race + 8 for the Sprint
        (5, 0, 20, "dnf", "Engine", 0.0),  # grid 0 is passed on as stored: a pit-lane start
    ]


def test_spa_visits_keep_each_years_grand_prix_name_and_show_the_nc_and_the_missing_qualifying(
        tracks_world, db_session):
    visits = circuits(get_driver_tracks(db_session, "norris"))["Spa"].visits

    assert [v.race_name for v in visits] == ["Belgian Grand Prix", "Spa Grand Prix"]
    assert [(v.qualifying_position, v.grid_position, v.finish_position, v.outcome, v.status)
            for v in visits] == [
        (2, 2, 4, "finished", "+1 Lap"),
        (None, 6, 17, "nc", "Lapped"),
    ]


def test_a_did_not_start_visit(tracks_world, db_session):
    (visit,) = circuits(get_driver_tracks(db_session, "norris"))["Suzuka"].visits

    assert (visit.qualifying_position, visit.grid_position, visit.finish_position, visit.outcome,
            visit.status, visit.points) == (4, 4, None, "dns", "Did not start", 0.0)


def test_a_circuit_spelled_two_ways_is_one_track(db_session):
    """FastF1 gave Monaco as "Monaco" in 2025 and "Monte Carlo" in 2026 (CIRCUIT_ALIASES).

    Monaco 2025        Qualifying P8, grid 8, finish 6, 8 points
    "Monte Carlo" 2026 Qualifying P4, grid 4, finish 2, 18 points
    One track "Monaco": races 2, points 26, wins 0, poles 0, DNFs 0,
    avg qualifying (8 + 4) / 2 = 6.0, avg grid 6.0, avg finish (6 + 2) / 2 = 4.0.
    A third weekend at "Monza" stays a track of its own.
    """
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="roamer", code="ROA", number=96,
                    full_name="Ro Amer", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for season, circuit, name, quali, grid, finish, points in (
            (2034, "Monaco", "Monaco Grand Prix", 8, 8, 6, 8.0),
            (2035, "Monte Carlo", "Monaco Grand Prix", 4, 4, 2, 18.0),
            (2035, "Monza", "Italian Grand Prix", 1, 1, 1, 25.0)):
        race = Race(season=season, round_num=1 if circuit !=
                    "Monza" else 2, race_name=name, circuit_name=circuit)
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, "Qualifying", finish=quali)
        add_result(db_session, driver, race, team, grid=grid, finish=finish, points=points)
    db_session.flush()

    tracks = get_driver_tracks(db_session, "roamer").tracks

    assert [t.circuit for t in tracks] == ["Monaco", "Monza"]
    monaco = tracks[0]
    assert stat_tuple(monaco) == pytest.approx((2, 26.0, 0, 0, 0, 6.0, 6.0, 4.0))
    assert [(v.season, v.finish_position) for v in monaco.visits] == [(2034, 6), (2035, 2)]


@pytest.mark.parametrize("spelling, shown", sorted(CIRCUIT_ALIASES.items()))
def test_every_alias_merges_into_the_name_that_is_shown(db_session, spelling, shown):
    """Each pair in CIRCUIT_ALIASES: a weekend under the old spelling and one under the name shown
    are one track, with both weekends in it (so a pair added later is tested without a new test)."""
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="alias_driver", code="ALI",
                    number=95, full_name="Al Ias", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for season, circuit in ((2036, spelling), (2037, shown)):
        race = Race(season=season, round_num=1, race_name="Some Grand Prix", circuit_name=circuit)
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=5, finish=5, points=10.0)
    db_session.flush()

    (track,) = get_driver_tracks(db_session, "alias_driver").tracks

    assert track.circuit == shown
    assert (track.races, track.points) == (2, 20.0)
    assert [v.season for v in track.visits] == [2036, 2037]


def test_the_split_circuits_seen_in_the_real_data_are_in_the_alias_map():
    """Monaco and Abu Dhabi were each spelled in two different ways in the 2025 and 2026 data. The test above
    checks whatever the map holds, so this one pins that these pairs are in it, the right way round."""
    seen = {"Monte Carlo": "Monaco", "Yas Island": "Yas Marina"}

    assert {spelling: CIRCUIT_ALIASES.get(spelling) for spelling in seen} == seen


def test_the_relocated_bahrain_grand_prix_is_not_merged_into_sakhir(db_session):
    """In 2026 the Bahrain Grand Prix was held at Sepang (FastF1 location "Kuala Lumpur"). Same
    Grand Prix name, a different circuit: two tracks, not one."""
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="bahrain", code="BAH", number=94,
                    full_name="Bah Rain", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for season, circuit in ((2025, "Sakhir"), (2026, "Kuala Lumpur")):
        race = Race(season=season, round_num=4,
                    race_name="Bahrain Grand Prix", circuit_name=circuit)
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=5, finish=5)
    db_session.flush()

    tracks = get_driver_tracks(db_session, "bahrain").tracks

    assert [(t.circuit, t.races) for t in tracks] == [("Kuala Lumpur", 1), ("Sakhir", 1)]


def test_the_team_of_a_weekend_is_the_team_on_his_race_result(db_session):
    """If a weekend's rows disagree (a team renamed between sessions, say), the Race row decides,
    the same row the Points, Wins and DNF stats are counted from."""
    quali_team, race_team = Constructor(name="Old Name"), Constructor(name="New Name")
    driver = Driver(driver_ref="mover", code="MOV", number=97, full_name="Mo Ver", nationality="x")
    race = Race(season=2033, round_num=1, race_name="Rename GP", circuit_name="Ring")
    db_session.add_all([quali_team, race_team, driver, race])
    db_session.flush()
    add_result(db_session, driver, race, quali_team, "Qualifying", finish=3)
    add_result(db_session, driver, race, race_team, grid=3, finish=3, points=15.0)
    db_session.flush()

    (ring,) = get_driver_tracks(db_session, "mover").tracks

    assert [v.team for v in ring.visits] == ["New Name"]


def test_a_status_that_is_not_a_finish_is_a_dnf_whatever_the_status_text(db_session):
    """Anything that is not Finished / Lapped / +N Laps and not a DNS is a DNF: Engine, Accident,
    Disqualified ..."""
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="unlucky", code="UNL", number=99,
                    full_name="Una Lucky", nationality="x")
    db_session.add_all([team, driver])
    db_session.flush()
    for round_num, status in enumerate(["Accident", "Disqualified", "Finished", "+2 Laps"], start=1):
        race = Race(season=2031, round_num=round_num,
                    race_name=f"GP {round_num}", circuit_name="Ring")
        db_session.add(race)
        db_session.flush()
        add_result(db_session, driver, race, team, grid=5, finish=10, status=status)
    db_session.flush()

    (ring,) = get_driver_tracks(db_session, "unlucky").tracks

    assert [v.outcome for v in ring.visits] == ["dnf", "dnf", "finished", "finished"]
    assert ring.dnfs == 2


# --- the numbers agree with each other ----------------------------------------------


def test_every_circuit_line_matches_its_own_weekends(tracks_world, db_session):
    """The stat line (one SQL query) and the visit list (another) must tell the same story."""
    for track in get_driver_tracks(db_session, "norris").tracks:
        visits = track.visits
        assert track.races == len(visits), track.circuit
        assert track.points == pytest.approx(sum(v.points for v in visits)), track.circuit
        assert track.wins == sum(v.finish_position == 1 for v in visits), track.circuit
        assert track.poles == sum(v.qualifying_position == 1 for v in visits), track.circuit
        assert track.dnfs == sum(v.outcome == "dnf" for v in visits), track.circuit


def test_the_circuits_add_up_to_the_career_totals(tracks_world, db_session):
    tracks = get_driver_tracks(db_session, "norris").tracks
    totals = get_driver_career(db_session, "norris").totals

    assert sum(t.races for t in tracks) == totals.races == 7
    assert sum(t.points for t in tracks) == pytest.approx(71.0)
    assert totals.points == pytest.approx(71.0)
    assert sum(t.wins for t in tracks) == totals.wins == 1
    assert sum(t.poles for t in tracks) == totals.poles == 1
    assert sum(t.dnfs for t in tracks) == totals.dnfs == 1


# --- errors -------------------------------------------------------------------------


def test_unknown_driver_raises(tracks_world, db_session):
    with pytest.raises(NoResultsError, match="nobody"):
        get_driver_tracks(db_session, "nobody")


def test_a_driver_with_only_a_qualifying_row_raises(db_session):
    team = Constructor(name="Solo Team")
    driver = Driver(driver_ref="qualifier", code="QUA", number=98,
                    full_name="Quin Qualifier", nationality="x")
    race = Race(season=2032, round_num=1, race_name="Short GP", circuit_name="Ring")
    db_session.add_all([team, driver, race])
    db_session.flush()
    add_result(db_session, driver, race, team, "Qualifying", finish=1)
    db_session.flush()

    with pytest.raises(NoResultsError, match="qualifier"):
        get_driver_tracks(db_session, "qualifier")


# --- the endpoint -------------------------------------------------------------------


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_endpoint_returns_the_circuits_with_their_weekends(client, tracks_world):
    response = client.get("/drivers/norris/tracks")

    assert response.status_code == 200
    body = response.json()
    assert (body["driver_ref"], body["name"], body["code"]) == ("norris", "Lando Norris", "NOR")
    assert [t["circuit"] for t in body["tracks"]] == ["Monza", "Spa", "Albert Park", "Suzuka"]

    suzuka = body["tracks"][3]
    assert suzuka == {
        "circuit": "Suzuka", "races": 1, "points": 0.0, "wins": 0, "poles": 0, "dnfs": 0,
        "avg_qualifying": 4.0, "avg_grid": None, "avg_finish": None,
        "visits": [{
            "season": 2025, "round_num": 3, "race_name": "Japanese Grand Prix", "team": "Williams",
            "qualifying_position": 4, "grid_position": 4, "finish_position": None,
            "outcome": "dns", "status": "Did not start", "points": 0.0,
        }],
    }
    assert [v["outcome"] for v in body["tracks"][0]["visits"]] == ["finished", "finished", "dnf"]


def test_endpoint_unknown_driver_is_a_404_with_the_reason(client, tracks_world):
    response = client.get("/drivers/nobody/tracks")

    assert response.status_code == 404
    assert "nobody" in response.json()["detail"]
