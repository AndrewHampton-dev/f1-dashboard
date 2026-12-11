import os

import requests
import streamlit as st

st.set_page_config(page_title="F1 Season Comparison", layout="wide")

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
def fetch_drivers() -> list[dict]:
    return api_get("/drivers")


@st.cache_data(ttl=300)
def fetch_driver_career(driver_ref: str) -> dict:
    # One call gives everything this page needs: the seasons the driver raced in,
    # and the stats for each of them (the same numbers the Driver History page shows).
    return api_get(f"/drivers/{driver_ref}/career")


def show_error(err: requests.RequestException):
    """Show a friendly message for a failed API call."""
    if isinstance(err, requests.HTTPError):
        if err.response.status_code == 404:
            try:
                detail = err.response.json()["detail"]
            except (ValueError, KeyError, TypeError):
                detail = "Nothing found."
            st.info(detail)
        else:
            st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
                     "On the live demo, wait a minute and reload.")
    else:
        st.error("If you are running it locally, start it with:  uvicorn backend.main:app --reload. "
                 "On the live demo, wait a minute and reload.")


def driver_labels(drivers: list[dict]) -> dict[str, str]:
    """driver_ref -> "NOR - Lando Norris" (or just the name when there is no code).
    The dropdown works with the driver_ref, which is what the API wants."""
    return {
        d["driver_ref"]: f"{d['code']} - {d['full_name']}" if d["code"] else d["full_name"]
        for d in drivers
    }


def teams_text(teams: list[str]) -> str:
    return " → ".join(teams)  # "McLaren → Williams"


# label, key in the API data, how to show it, which direction is better, tooltip.
# "better" only decides the colour of the change arrow: more points is good, but
# more DNFs (or a higher average position) is bad. Races are neither.
STATS = [
    ("Races", "races", "count", None, "Races entered, including any he did not start."),
    ("Points", "points", "count", "higher", None),
    ("Wins", "wins", "count", "higher", "Race wins only. Sprint wins are not counted."),
    ("Poles", "poles", "count", "higher", "Qualifying P1."),
    ("DNFs", "dnfs", "count", "lower",
     "Races started but not finished (a finish a lap or more down still counts as a finish). "
     "A race he did not start is not a DNF."),
    ("Avg Qualifying", "avg_qualifying", "average", "lower",
     "Average qualifying result over every qualifying session he has a position in, including "
     "rounds where he then did not start the race. This is not the starting grid, which can "
     "change after penalties."),
    ("Avg Grid", "avg_grid", "average", "lower",
     "Average Race grid position over the races he started. Pit-lane starts are left out. "
     "This is the starting grid, not the qualifying result."),
    ("Avg Finish", "avg_finish", "average", "lower",
     "Average finishing position, classified finishes only."),


]
DELTA_COLOR = {"higher": "normal", "lower": "inverse", None: "off"}


def format_value(value, kind: str) -> str:
    if value is None:  # no data to average (e.g. never finished a race)
        return "—"
    if kind == "average":
        return f"{value:.1f}"
    return f"{value:g}"  # 51.0 -> "51", 12.5 stays "12.5"


def change_text(before, after, kind: str) -> str | None:
    """How much a number went up or down: "+23", "-1", "+0.7". None when there is nothing to show."""
    if before is None or after is None:
        return None
    change = round(after - before, 1 if kind == "average" else 6)
    if change == 0:
        return None  # no change, so no arrow
    return f"{change:+.1f}" if kind == "average" else f"{change:+g}"


def show_seasons(name: str, seasons: list[dict]):
    """The chosen seasons side by side, oldest on the left. Every season after the
    first also shows how each number changed since the first one.

    Each stat gets its own row of columns (instead of one tall column per season),
    so "Wins" lines up with "Wins" even when only one side has a change arrow."""
    for column, row in zip(st.columns(len(seasons)), seasons):
        column.subheader(f"🏎️ {name} · {row['season']}")
        column.caption(f"Team: {teams_text(row['teams'])}")

    first = seasons[0]
    for label, key, kind, better, help_text in STATS:
        for index, (column, row) in enumerate(zip(st.columns(len(seasons)), seasons)):
            delta = change_text(first[key], row[key], kind) if index else None
            column.metric(label, format_value(row[key], kind), delta=delta,
                          delta_color=DELTA_COLOR[better], help=help_text)


st.title("🏎️ Season Comparison Statistics")

try:
    drivers = fetch_drivers()
except requests.RequestException as err:
    show_error(err)
    st.stop()

if not drivers:
    st.info("No race results are loaded yet. Load a season into the database first.")
    st.stop()

labels = driver_labels(drivers)
driver_ref = st.sidebar.selectbox("Driver", options=list(labels), format_func=labels.get)

try:
    career = fetch_driver_career(driver_ref)
except requests.RequestException as err:
    show_error(err)
    st.stop()

# Only the seasons this driver actually raced in can be picked, so there is no
# "driver not found in that season" case to handle.
rows_by_season = {row["season"]: row for row in career["seasons"]}
years = sorted(rows_by_season, reverse=True)  # newest first

# Streamlit gives this picker a fresh state whenever its options change, so a
# different driver starts again from the default below.
selected = st.sidebar.multiselect(
    "Seasons (pick up to 2)",
    options=years,
    default=years[:2],  # the latest two, so the page shows something straight away
    max_selections=2,
)

if len(years) == 1:
    st.sidebar.caption(f"{career['name']} has only one season in the database, "
                       "so there is nothing to compare yet.")

if not selected:
    st.info("Pick one or two seasons in the sidebar.")
    st.stop()

chosen = [rows_by_season[year] for year in sorted(selected)]  # oldest on the left
show_seasons(career["name"], chosen)

if len(chosen) == 2:
    st.caption("The arrows on the right-hand season show the change since the left-hand season. "
               "For DNFs and average positions, lower is better, so a drop is shown in green. "
               "Seasons can have different numbers of races, so compare totals with that in mind.")
