import os
from datetime import datetime

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="F1 Analytics", layout="wide")

# Where the FastAPI server is running. Set the API_URL environment variable to
# point somewhere else.
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")


@st.cache_data(ttl=300)
def fetch_home(season: int) -> dict:
    """Ask the API for everything this page shows, in one request.

    Streamlit re-runs this whole script on every click. cache_data remembers the
    result for 5 minutes per season, so most re-runs never call the API.
    Errors are not cached, so a failed call is tried again on the next run.
    """
    response = requests.get(f"{API_URL}/home/{season}", timeout=10)
    response.raise_for_status()  # turns a 404 or 500 into requests.HTTPError
    return response.json()


def points_text(value: float) -> str:
    """12.0 -> "12", 12.5 -> "12.5", -3.5 -> "-3.5". Points can be half points
    (a shortened race pays them), so they can't be shown as whole numbers."""
    return f"{value:g}"


st.title("🏎️ Formula 1 Stats Dashboard")

current_year = datetime.now().year
season = int(st.sidebar.number_input(
    "Season", min_value=1950, max_value=current_year, value=current_year, step=1))

try:
    data = fetch_home(season)
except requests.HTTPError as err:
    if err.response.status_code == 404:
        st.info(f"No standings for {season} yet. Pick another season in the sidebar.")
    else:
        st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
                 "On the live demo, wait a minute and reload.")
    st.stop()
except requests.RequestException:
    st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
             "On the live demo, wait a minute and reload.")
    st.stop()

# "%g" prints 25.0 as 25 and 12.5 as 12.5
POINTS_COLUMN = {"Points": st.column_config.NumberColumn(format="%g")}

constructors = data["constructor_summary"]
drivers = data["driver_summary"]
race = data["race_info"]

st.subheader("Current Championships Standings")

# A positive delta shows green with an up arrow, a negative one red with a down
# arrow. The leader's delta is their lead; challengers show how far behind they are.
c1, c2, c3 = st.columns(3)
c1.metric("Current Constructor Championship Leader",
          constructors["leader_name"], points_text(constructors["leader_points_gap"]))
c2.metric("Closest Challenger",
          constructors["second_challenger_name"], points_text(-constructors["second_challenger_points_gap"]))
c3.metric("Races Remaining", race["race_remaining"])
if race["next_race"]:
    next_date = f" ({race['next_race_date']})" if race["next_race_date"] else ""
    c3.caption(f"Next: {race['next_race']}{next_date}")
else:
    c3.caption("Season complete")

d1, d2, d3 = st.columns(3)
d1.metric("Current Driver's Championship Leader",
          drivers["leader_name"], points_text(drivers["leader_points_gap"]))
d2.metric("Closest Challenger",
          drivers["second_challenger_name"], points_text(-drivers["second_challenger_points_gap"]))
d3.metric("Closest Challenger",
          drivers["third_challenger_name"], points_text(-drivers["third_challenger_points_gap"]))

st.subheader("Constructor Championships Standings")
constructor_df = pd.DataFrame(data["constructor_standings"]).rename(columns={
    "position": "Position", "team": "Constructor", "points": "Points", "wins": "Wins"})
st.dataframe(constructor_df, width="stretch", hide_index=True, column_config=POINTS_COLUMN)

st.subheader("Driver Championships Standings")
driver_df = pd.DataFrame(data["driver_standings"]).rename(columns={
    "position": "Position", "name": "Driver", "team": "Team", "points": "Points", "wins": "Wins"})
st.dataframe(driver_df, width="stretch", hide_index=True, column_config=POINTS_COLUMN)
