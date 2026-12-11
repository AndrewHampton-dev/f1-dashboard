import os

import requests
import streamlit as st

st.set_page_config(page_title="F1 Head-to-Head", layout="wide")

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
def fetch_head_to_head(season: int, driver1: str, driver2: str) -> dict:
    return api_get(f"/seasons/{season}/head-to-head", driver1=driver1, driver2=driver2)


def stop_with_error(err: requests.RequestException, not_found_message: str | None = None):
    """Show a friendly message for a failed API call, then stop the page."""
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
    st.stop()


def one_decimal(value):
    """Averages are None when a driver has no data for them (e.g. never finished a race)."""
    return "—" if value is None else f"{value:.1f}"


def show_driver(column, stats: dict, which: str):
    """which is "first" or "second": the API names fields first_driver_* / second_driver_*."""
    def get(field):
        return stats[f"{which}_driver_{field}"]

    with column:
        st.markdown(f"### 🏎️ {get('name')}")
        st.metric("Team", get("team"))
        st.metric("Races", get("races"))
        st.metric("Points", f"{get('points'):g}")  # 51.0 -> "51", 12.5 stays "12.5"
        st.metric("Wins", get("wins"))
        st.metric("Poles", get("poles"))
        st.metric("DNFs", get("dnf"))
        st.metric("Avg Qualifying Position", one_decimal(get("avg_qualifying_position")),
                  help="Average qualifying result over every qualifying session he has a position in, "
                       "including rounds where he then did not start the race. This is not the "
                       "starting grid, which can change after penalties.")
        st.metric("Avg Grid Position", one_decimal(get("avg_grid_position")),
                  help="Average Race starting slot over the races he started (penalties applied, "
                       "pit-lane starts left out).")
        st.metric("Avg Finish Position", one_decimal(get("avg_finish_position")))


st.title("🏎️ F1 Head-to-Head Comparison")

try:
    seasons = fetch_seasons()  # newest first
except requests.RequestException as err:
    stop_with_error(err)

if not seasons:
    st.info("No race results are loaded yet. Load a season into the database first.")
    st.stop()

season = st.sidebar.selectbox("Select Season", options=seasons)  # defaults to the newest

try:
    teams = fetch_teams(season)
except requests.RequestException as err:
    stop_with_error(err, f"No data available for {season}. Try a different season.")

team_name = st.sidebar.selectbox("Select Team", options=[t["team"] for t in teams])
team_drivers = next(t["drivers"] for t in teams if t["team"] == team_name)

if len(team_drivers) < 2:
    st.warning(f"Only {len(team_drivers)} driver(s) found for {team_name} in {season}. "
               "Need at least 2 for comparison.")
    st.stop()

# The dropdowns work with each driver's driver_ref (what the API wants) and show
# "NOR - Lando Norris" (or just the name when a driver has no code).
labels = {
    d["driver_ref"]: f"{d['code']} - {d['full_name']}" if d["code"] else d["full_name"]
    for d in team_drivers
}
driver1 = st.sidebar.selectbox("Driver 1", options=list(labels), format_func=labels.get)
# Exclude Driver 1 from Driver 2's options
driver2 = st.sidebar.selectbox(
    "Driver 2", options=[ref for ref in labels if ref != driver1], format_func=labels.get)

# One quick API call, so there is no need for a "Compare" button any more.
try:
    stats = fetch_head_to_head(season, driver1, driver2)
except requests.RequestException as err:
    stop_with_error(err)

st.divider()
st.subheader(f"📊 {season} Season Comparison")
st.caption(f"Team: {team_name}")

left, right = st.columns(2)
show_driver(left, stats, "first")
show_driver(right, stats, "second")
