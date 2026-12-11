import os

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="F1 Driver History", layout="wide")

# Where the FastAPI server is running. Set the API_URL environment variable to
# point somewhere else.
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")


def api_get(path: str, **params):
    response = requests.get(f"{API_URL}{path}", params=params, timeout=90)
    response.raise_for_status()  # turns a 404 or 500 into requests.HTTPError
    return response.json()


# Streamlit re-runs this whole script on every click. cache_data remembers each
# answer for 5 minutes, so re-runs don't call the API again. Errors aren't cached.
@st.cache_data(ttl=300)
def fetch_seasons() -> list[int]:
    return api_get("/seasons")


@st.cache_data(ttl=300)
def fetch_teams(season: int) -> list[dict]:
    return api_get(f"/seasons/{season}/teams")


@st.cache_data(ttl=300)
def fetch_driver_season(season: int, driver_ref: str) -> dict:
    return api_get(f"/seasons/{season}/drivers/{driver_ref}")


@st.cache_data(ttl=300)
def fetch_drivers() -> list[dict]:
    return api_get("/drivers")


@st.cache_data(ttl=300)
def fetch_driver_career(driver_ref: str) -> dict:
    return api_get(f"/drivers/{driver_ref}/career")


@st.cache_data(ttl=300)
def fetch_driver_tracks(driver_ref: str) -> dict:
    return api_get(f"/drivers/{driver_ref}/tracks")


def show_error(err: requests.RequestException, not_found_message: str | None = None):
    """Show a friendly message for a failed API call.

    This does NOT stop the page. st.stop() halts the whole script, including the
    other tab, so inside a tab the caller shows the error and then `return`s.
    """
    if isinstance(err, requests.HTTPError):
        if err.response.status_code == 404:
            try:
                detail = err.response.json()["detail"]
            except (ValueError, KeyError, TypeError):
                detail = "Nothing found."
            st.info(not_found_message or detail)
        else:
            st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
                     "On the live demo, wait a minute and reload.")
    else:
        st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
                 "On the live demo, wait a minute and reload.")


def one_decimal(value):
    """Averages are None when a driver has no data for them (e.g. never finished a race)."""
    return "—" if value is None else f"{value:.1f}"


def driver_labels(drivers: list[dict]) -> dict[str, str]:
    """driver_ref -> "NOR - Lando Norris" (or just the name when there is no code).
    The dropdowns work with the driver_ref, which is what the API wants."""
    return {
        d["driver_ref"]: f"{d['code']} - {d['full_name']}" if d["code"] else d["full_name"]
        for d in drivers
    }


def teams_text(teams: list[str]) -> str:
    return " → ".join(teams)  # "Red Bull → Racing Bulls"


def show_stats(stats: dict):
    """The same eight numbers for a season line, career totals and one track."""
    columns = st.columns(8)
    columns[0].metric("Races", stats["races"],
                      help="Races entered, including any he did not start.")
    columns[1].metric("Points", f"{stats['points']:g}")  # 51.0 -> "51", 12.5 stays "12.5"
    columns[2].metric("Wins", stats["wins"], help="Race wins only. Sprint wins are not counted.")
    columns[3].metric("Poles", stats["poles"], help="Qualifying P1.")
    columns[4].metric("DNFs", stats["dnfs"],
                      help="Races started but not finished (a finish a lap or more down still counts as a finish). A race he did not start is not a DNF.")
    columns[5].metric("Avg Quali", one_decimal(stats["avg_qualifying"]),
                      help="Average qualifying result over every qualifying session he has a position in, including rounds where he then did not start the race. This is not the starting grid, which can change after penalties.")
    columns[6].metric("Avg Grid", one_decimal(stats["avg_grid"]),
                      help="Average Race grid position over the races he started. Pit-lane starts are left out. This is the starting grid, not the qualifying result.")
    columns[7].metric("Avg Finish", one_decimal(stats["avg_finish"]),
                      help="Average finishing position, classified finishes only.")


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' if count != 1 else ''}"


def position_text(value) -> str:
    """A position as "P3", or a dash when there isn't one."""
    return "—" if value is None else f"P{value}"


def grid_text(value) -> str:
    """The starting grid slot. The database stores a pit-lane start as 0."""
    return "Pit lane" if value == 0 else position_text(value)


def finish_text(visit: dict) -> str:
    """"P3" for a classified finish, otherwise how the race ended: DNF, NC or DNS."""
    if visit["outcome"] == "finished":
        return position_text(visit["finish_position"])
    return visit["outcome"].upper()


def season_tab(seasons: list[int]):
    first, second, third = st.columns(3)
    season = first.selectbox("Season", options=seasons, key="season_tab_season")  # newest first

    try:
        teams = fetch_teams(season)
    except requests.RequestException as err:
        show_error(err, f"No data available for {season}. Try a different season.")
        return

    team_name = second.selectbox("Team", options=[t["team"] for t in teams], key="season_tab_team")
    team_drivers = next(t["drivers"] for t in teams if t["team"] == team_name)
    labels = driver_labels(team_drivers)
    driver_ref = third.selectbox("Driver", options=list(labels), format_func=labels.get,
                                 key="season_tab_driver")

    try:
        summary = fetch_driver_season(season, driver_ref)
    except requests.RequestException as err:
        show_error(err)
        return

    st.subheader(f"🏎️ {summary['name']} · {season}")
    st.caption(f"Team: {teams_text(summary['teams'])}")
    show_stats(summary)


def overall_tab():
    try:
        drivers = fetch_drivers()
    except requests.RequestException as err:
        show_error(err)
        return
    if not drivers:
        st.info("No race results are loaded yet. Load a season into the database first.")
        return

    labels = driver_labels(drivers)
    driver_ref = st.selectbox("Driver", options=list(labels), format_func=labels.get,
                              key="overall_tab_driver")

    try:
        career = fetch_driver_career(driver_ref)
    except requests.RequestException as err:
        show_error(err)
        return

    seasons = career["seasons"]
    span = f"{seasons[0]['season']}–{seasons[-1]['season']}" if len(
        seasons) > 1 else str(seasons[0]["season"])
    count = f"{len(seasons)} season{'s' if len(seasons) != 1 else ''} in the database ({span})"

    st.subheader(f"🏎️ {career['name']} · Career")
    st.caption(" · ".join(part for part in [
               career["nationality"], count, teams_text(career["teams"])] if part))
    show_stats(career["totals"])

    st.markdown("#### Season by season")
    table = pd.DataFrame([
        {
            "Season": row["season"],
            "Team": teams_text(row["teams"]),
            "Races": row["races"],
            "Points": row["points"],
            "Wins": row["wins"],
            "Poles": row["poles"],
            "DNFs": row["dnfs"],
            "Avg Qualifying": row["avg_qualifying"],
            "Avg Grid": row["avg_grid"],
            "Avg Finish": row["avg_finish"],
        }
        for row in seasons
    ])
    st.dataframe(
        table, width="stretch", hide_index=True,
        column_config={
            "Season": st.column_config.NumberColumn(format="%d"),  # not "2,025"
            "Points": st.column_config.NumberColumn(format="%g"),
            "Avg Qualifying": st.column_config.NumberColumn(format="%.1f"),
            "Avg Grid": st.column_config.NumberColumn(format="%.1f"),
            "Avg Finish": st.column_config.NumberColumn(format="%.1f"),
        },
    )


def tracks_tab():
    try:
        drivers = fetch_drivers()
    except requests.RequestException as err:
        show_error(err)
        return
    if not drivers:
        st.info("No race results are loaded yet. Load a season into the database first.")
        return

    labels = driver_labels(drivers)
    first, second = st.columns(2)
    driver_ref = first.selectbox("Driver", options=list(labels), format_func=labels.get,
                                 key="tracks_tab_driver")

    try:
        history = fetch_driver_tracks(driver_ref)
    except requests.RequestException as err:
        show_error(err)
        return

    by_circuit = {track["circuit"]: track for track in history["tracks"]}  # most visited first
    circuit = second.selectbox(
        "Track", options=list(by_circuit),
        format_func=lambda name: f"{name} · {plural(by_circuit[name]['races'], 'race')}",
        key="tracks_tab_track")
    track = by_circuit[circuit]

    years = ", ".join(str(season) for season in sorted({v["season"] for v in track["visits"]}))
    st.subheader(f"🏁 {history['name']} · {circuit}")
    st.caption(f"{plural(track['races'], 'race')}: {years}")
    show_stats(track)

    st.markdown("#### Race by race")
    st.dataframe(
        pd.DataFrame([
            {
                "Season": visit["season"],
                "Race": visit["race_name"],
                "Team": visit["team"],
                "Qualifying": position_text(visit["qualifying_position"]),
                "Grid": grid_text(visit["grid_position"]),
                "Finish": finish_text(visit),
                "Status": visit["status"],
                "Points": visit["points"],
            }
            for visit in track["visits"]
        ]),
        width="stretch", hide_index=True,
        column_config={
            "Season": st.column_config.NumberColumn(format="%d"),  # not "2,025"
            "Points": st.column_config.NumberColumn(format="%g"),
        },
    )
    st.caption("Points include the Sprint. Grid \"Pit lane\" is a pit-lane start. "
               "NC: not classified. DNS: did not start.")

    st.markdown("#### All tracks")
    st.dataframe(
        pd.DataFrame([
            {
                "Track": row["circuit"],
                "Races": row["races"],
                "Points": row["points"],
                "Wins": row["wins"],
                "Poles": row["poles"],
                "DNFs": row["dnfs"],
                "Avg Qualifying": row["avg_qualifying"],
                "Avg Grid": row["avg_grid"],
                "Avg Finish": row["avg_finish"],
            }
            for row in history["tracks"]
        ]),
        width="stretch", hide_index=True,
        column_config={
            "Points": st.column_config.NumberColumn(format="%g"),
            "Avg Qualifying": st.column_config.NumberColumn(format="%.1f"),
            "Avg Grid": st.column_config.NumberColumn(format="%.1f"),
            "Avg Finish": st.column_config.NumberColumn(format="%.1f"),
        },
    )


st.title("🏎️ Driver Career Statistics")

# Outside the tabs, so st.stop() is fine here: if the API is down neither tab can work.
try:
    seasons = fetch_seasons()  # newest first
except requests.RequestException as err:
    show_error(err)
    st.stop()

if not seasons:
    st.info("No race results are loaded yet. Load a season into the database first.")
    st.stop()

# Streamlit runs the code of every tab on every re-run, not just the open one.
# The cached fetch_* functions keep that cheap.
season_view, overall_view, tracks_view = st.tabs(
    ["Individual Season", "Overall", "Individual Tracks"])
with season_view:
    season_tab(seasons)
with overall_view:
    overall_tab()
with tracks_view:
    tracks_tab()
