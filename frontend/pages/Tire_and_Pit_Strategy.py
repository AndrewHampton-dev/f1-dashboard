import os

import altair as alt
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="F1 Tire & Pit Strategy", layout="wide")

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
def fetch_races(season: int) -> list[dict]:
    return api_get(f"/seasons/{season}/races")


@st.cache_data(ttl=300)
def fetch_strategy(season: int, round_num: int) -> dict:
    # Every driver's stints, tyre life and pit stops in one call. Picking drivers
    # below filters this, so changing the selection doesn't call the API again.
    return api_get(f"/seasons/{season}/races/{round_num}/strategy")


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


def driver_label(driver: dict) -> str:
    """"NOR - Lando Norris" (or just the name when there is no code)."""
    return f"{driver['code']} - {driver['full_name']}" if driver["code"] else driver["full_name"]


def short_name(driver: dict) -> str:
    return driver["code"] or driver["full_name"]


def format_seconds(ms: float) -> str:
    """21500 -> "21.500" (seconds)."""
    return f"{ms / 1000:.3f}"


# --- colours -------------------------------------------------------------------------
# Tyre colours follow the usual F1 ones. Every bar also carries its first letter, so the
# colour is never the only way to tell the compounds apart.
COMPOUND_ORDER = ["SOFT", "MEDIUM", "HARD", "INTERMEDIATE", "WET", "UNKNOWN"]
COMPOUND_COLORS = {"SOFT": "#e8002d", "MEDIUM": "#ffd12e", "HARD": "#f0f0ec",
                   "INTERMEDIATE": "#43b02a", "WET": "#0067ad", "UNKNOWN": "#9a9a9a"}
COMPOUND_INK = {"SOFT": "#ffffff", "MEDIUM": "#1a1a1a", "HARD": "#1a1a1a",
                "INTERMEDIATE": "#1a1a1a", "WET": "#ffffff", "UNKNOWN": "#1a1a1a"}
COMPOUND_LETTER = {"SOFT": "S", "MEDIUM": "M", "HARD": "H",
                   "INTERMEDIATE": "I", "WET": "W", "UNKNOWN": "?"}
BAR_EDGE = {"light": "#222222", "dark": "#0e1117"}  # the line between neighbouring stints

# Eight line colours in a fixed order (light and dark versions of the same eight hues).
# Neighbours in this list are the pairs that stay easy to tell apart for colour-blind
# readers, so never shuffle it.
SERIES_COLORS = {
    "light": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    "dark": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
}
MAX_LINES = len(SERIES_COLORS["light"])  # a ninth line would need a colour that looks like another
CHART_INK = {  # axis text, gridlines and axis lines
    "light": {"text": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2"},
    "dark": {"text": "#9c9c9c", "grid": "#303030", "axis": "#474747"},
}

# Stops longer than this are almost always a red flag or a repair, and would squash every
# normal stop (about 20-30 s) into a sliver of the chart. The page can hide them.
LONG_STOP_SECONDS = 60


def theme_mode() -> str:
    """"dark" or "light", from the Streamlit theme. Falls back to light when it isn't known
    (Streamlit can report nothing on the very first run; the next click fixes it)."""
    try:
        return "dark" if st.context.theme.type == "dark" else "light"
    except Exception:
        return "light"


def compound_key(name: str | None) -> str:
    """A compound name we have a colour for; anything else (None, "TEST_UNKNOWN"...) is UNKNOWN."""
    return name if name in COMPOUND_COLORS else "UNKNOWN"


def set_label(fresh: bool | None) -> str:
    return {True: "New", False: "Used"}.get(fresh, "—")


def life_label(start: int | None, end: int | None) -> str:
    """"1 → 18" (laps on the tyres at the stint's first and last lap), or "—" when unknown."""
    if start is None or end is None:
        return "—"
    return f"{start} → {end}"


def stints_table(drivers: list[dict]) -> pd.DataFrame:
    """One row per stint for the given drivers, in the order given."""
    rows = []
    for driver in drivers:
        for stint in driver["stints"]:
            compound = compound_key(stint["compound"])
            rows.append({
                "Driver": short_name(driver),
                "Stint": stint["stint"],
                "Compound": compound,
                "Letter": COMPOUND_LETTER[compound],
                "Ink": COMPOUND_INK[compound],
                "Start": stint["start_lap"] - 1,  # a bar for laps 1-10 runs from 0 to 10
                "End": stint["end_lap"],
                "Middle": (stint["start_lap"] - 1 + stint["end_lap"]) / 2,
                "Laps": stint["laps"],
                "Lap range": f"{stint['start_lap']}–{stint['end_lap']}",
                "Tyre life": life_label(stint["start_tire_life"], stint["end_tire_life"]),
                "Set": set_label(stint["fresh_tire"]),
            })
    return pd.DataFrame(rows, columns=["Driver", "Stint", "Compound", "Letter", "Ink", "Start", "End",
                                       "Middle", "Laps", "Lap range", "Tyre life", "Set"])


def strategy_chart(table: pd.DataFrame, names: list[str], total_laps: int, mode: str) -> alt.LayerChart:
    """One row per driver, one coloured bar per stint, laps along the bottom."""
    ink = CHART_INK[mode]
    present = [c for c in COMPOUND_ORDER if c in set(table["Compound"])]
    y = alt.Y("Driver:N", sort=names, title=None)
    x = alt.X("Start:Q", title="Lap", scale=alt.Scale(domain=[0, total_laps], nice=False),
              axis=alt.Axis(tickMinStep=1, format="d"))

    bars = alt.Chart(table).mark_bar(size=22, stroke=BAR_EDGE[mode], strokeWidth=1.5).encode(
        x=x, x2="End:Q", y=y,
        color=alt.Color("Compound:N", title=None, sort=present,
                        scale=alt.Scale(domain=present, range=[
                                        COMPOUND_COLORS[c] for c in present]),
                        legend=alt.Legend(orient="top")),
        tooltip=["Driver", "Stint", "Compound", "Lap range", "Laps", "Tyre life", "Set"],
    )
    # The compound's first letter in the middle of each bar (hidden on very short stints).
    letters = alt.Chart(table).mark_text(fontWeight="bold", fontSize=12).encode(
        x=alt.X("Middle:Q"), y=y, text="Letter:N", color=alt.Color("Ink:N", scale=None),
        opacity=alt.condition("datum.Laps >= 3", alt.value(1), alt.value(0)),
    )
    return (
        (bars + letters)
        # Streamlit fits the whole chart (legend and axis included) into this height, so each
        # driver row gets 34 px and the ~110 px the legend, axis labels and title take come on top.
        .properties(height=34 * len(names) + 110)
        .configure_axis(gridColor=ink["grid"], domainColor=ink["axis"], tickColor=ink["axis"],
                        labelColor=ink["text"], titleColor=ink["text"])
        .configure_legend(labelColor=ink["text"])
        .configure_view(stroke=None)
    )


def tire_life_table(drivers: list[dict]) -> pd.DataFrame:
    """One row per lap: how many laps the driver's tyres had done on that lap."""
    rows = []
    for driver in drivers:
        for lap in driver["laps"]:
            rows.append({
                "Driver": short_name(driver),
                "Lap": lap["lap_number"],
                "Stint": lap["stint"],
                "Tyre life": lap["tire_life"],
                "Compound": compound_key(lap["tire_compound"]),
            })
    return pd.DataFrame(rows, columns=["Driver", "Lap", "Stint", "Tyre life", "Compound"])


def tire_life_chart(table: pd.DataFrame, color_of: dict[str, str], mode: str) -> alt.LayerChart:
    """Tyre life against lap number, one line per driver. The line drops back down at each
    pit stop (a new set starts again from a low number; a used set starts higher)."""
    ink = CHART_INK[mode]
    names = list(color_of)
    base = alt.Chart(table).encode(
        x=alt.X("Lap:Q", title="Lap", scale=alt.Scale(zero=False, nice=False),
                axis=alt.Axis(tickMinStep=1, format="d")),
        y=alt.Y("Tyre life:Q", title="Tyre life (laps on this set)", scale=alt.Scale(zero=True),
                axis=alt.Axis(tickMinStep=1, format="d")),
        color=alt.Color("Driver:N", title=None, sort=names,
                        scale=alt.Scale(domain=names, range=[color_of[n] for n in names]),
                        legend=alt.Legend(orient="top", symbolType="stroke", symbolStrokeWidth=3)),
        detail="Stint:N",  # a separate line for each set, so the line breaks at a stop
        tooltip=["Driver", "Lap", "Stint", "Compound", "Tyre life"],
    )
    lines = base.mark_line(strokeWidth=2, strokeJoin="round")
    dots = base.mark_point(filled=True, opacity=1, size=40)
    return (
        (lines + dots)
        .properties(height=380)
        .configure_axis(gridColor=ink["grid"], domainColor=ink["axis"], tickColor=ink["axis"],
                        labelColor=ink["text"], titleColor=ink["text"])
        .configure_legend(labelColor=ink["text"])
        .configure_view(stroke=None)
    )


def pit_stops_table(drivers: list[dict]) -> pd.DataFrame:
    """One row per pit stop for the given drivers. Seconds is None when the driver never left the pits."""
    rows = []
    for driver in drivers:
        for stop in driver["pit_stops"]:
            seconds = None if stop["duration_ms"] is None else stop["duration_ms"] / 1000
            rows.append({
                "Driver": short_name(driver),
                "Stop": stop["stop_number"],
                "Lap": stop["lap"],
                "Seconds": seconds,
                "Pit lane time (s)": "—" if seconds is None else format_seconds(stop["duration_ms"]),
                "Fitted": compound_key(stop["fitted_compound"]) if stop["fitted_compound"] else "—",
            })
    return pd.DataFrame(rows, columns=["Driver", "Stop", "Lap", "Seconds", "Pit lane time (s)", "Fitted"])


def pit_stop_chart(stops: pd.DataFrame, names: list[str], mode: str) -> alt.Chart:
    """Pit lane time for every stop, grouped by driver (first stop, second stop...)."""
    ink = CHART_INK[mode]
    stop_numbers = sorted(stops["Stop"].unique())
    colors = [SERIES_COLORS[mode][(number - 1) % MAX_LINES] for number in stop_numbers]
    return (
        alt.Chart(stops)
        .mark_bar()
        .encode(
            x=alt.X("Driver:N", sort=names, title=None, axis=alt.Axis(labelAngle=0)),
            xOffset=alt.XOffset("Stop:N"),
            y=alt.Y("Seconds:Q", title="Pit lane time (s)"),
            color=alt.Color("Stop:N", title="Stop", scale=alt.Scale(domain=stop_numbers, range=colors),
                            legend=alt.Legend(orient="top")),
            tooltip=["Driver", "Stop", "Lap", alt.Tooltip("Pit lane time (s):N"), "Fitted"],
        )
        .properties(height=380)
        .configure_axis(gridColor=ink["grid"], domainColor=ink["axis"], tickColor=ink["axis"],
                        labelColor=ink["text"], titleColor=ink["text"])
        .configure_legend(labelColor=ink["text"], titleColor=ink["text"])
        .configure_view(stroke=None)
    )


st.title("🏎️ Tire & Pit Strategy")

# --- sidebar: season, track ---------------------------------------------------------

try:
    seasons = fetch_seasons()
except requests.RequestException as err:
    show_error(err)
    st.stop()

if not seasons:
    st.info("No race results are loaded yet. Load a season into the database first.")
    st.stop()

season = st.sidebar.selectbox("Season", options=seasons)  # newest first

try:
    races = fetch_races(season)
except requests.RequestException as err:
    show_error(err)
    st.stop()

# Only races whose laps are in the database can be shown.
races_with_laps = [race for race in races if race["has_laps"]]
if not races_with_laps:
    st.info(f"No lap data has been loaded for {season} yet.")
    st.stop()

race_labels = {race["round_num"]: f"{race['round_num']}. {race['race_name']}" for race in races_with_laps}
round_num = st.sidebar.selectbox("Track", options=list(race_labels), format_func=race_labels.get,
                                 index=len(race_labels) - 1)  # the latest race
if len(races_with_laps) < len(races):
    st.sidebar.caption("Races without lap data are not listed.")

try:
    strategy = fetch_strategy(season, round_num)
except requests.RequestException as err:
    show_error(err)
    st.stop()

# --- sidebar: drivers ----------------------------------------------------------------

drivers_by_ref = {driver["driver_ref"]: driver for driver in strategy["drivers"]}  # finishing order
# Streamlit gives a picker a fresh state when its options or default change. Another race
# usually has a different finishing order, so it starts again from the top five finishers.
selected_refs = st.sidebar.multiselect(
    "Drivers",
    options=list(drivers_by_ref),
    format_func=lambda ref: driver_label(drivers_by_ref[ref]),
    default=list(drivers_by_ref)[:5],
)

st.caption(f"{strategy['race_name']} {season}")

if not selected_refs:
    st.info("Pick one or more drivers in the sidebar.")
    st.stop()

mode = theme_mode()
# The picker lists drivers in the order they were clicked. Walking drivers_by_ref instead keeps
# them in finishing order, so the chart rows don't shuffle as drivers are added.
selected = [driver for ref, driver in drivers_by_ref.items() if ref in selected_refs]
names = [short_name(driver) for driver in selected]
tab_strategy, tab_life, tab_pits = st.tabs(["Tire Strategy", "Tire Life", "Pit Stops"])

# --- tab 1: stints ---------------------------------------------------------------------

with tab_strategy:
    st.subheader("Race tire strategy")
    st.caption("Each bar is one set of tyres, from the lap it was fitted to the lap it came off. "
               "Two bars of the same colour in a row mean two separate sets (for example HARD, "
               "then another HARD).")
    stints = stints_table(selected)
    st.altair_chart(strategy_chart(stints, names, strategy["total_laps"], mode), width="stretch")
    with st.expander("Table view"):
        st.dataframe(stints[["Driver", "Stint", "Compound", "Lap range", "Laps", "Tyre life", "Set"]],
                     width="stretch", hide_index=True)

# --- tab 2: tyre life -------------------------------------------------------------------

with tab_life:
    st.subheader("Tire life")
    st.caption("How many laps each set of tyres had done, lap by lap, as FastF1 counts them. The line "
               "drops at a pit stop; it restarts higher than 1 when the new set was already used.")
    life_drivers = selected[:MAX_LINES]
    if len(selected) > MAX_LINES:
        st.caption(f"The chart shows the first {MAX_LINES} selected drivers (every line needs its own "
                   "colour). The table below has all of them.")
    life = tire_life_table(life_drivers)
    if life["Tyre life"].notna().any():
        color_of = {short_name(d): SERIES_COLORS[mode][i] for i, d in enumerate(life_drivers)}
        st.altair_chart(tire_life_chart(life, color_of, mode), width="stretch")
    else:
        st.info("No tyre life figures were recorded for the selected drivers.")
    st.markdown("**Sets of tyres**")
    st.dataframe(stints[["Driver", "Stint", "Compound", "Set", "Lap range", "Laps", "Tyre life"]],
                 width="stretch", hide_index=True)
    st.caption("Tyre life is the number of laps on that set at the stint's first and last lap. "
               "Set says whether the tyres were new (New) or already used (Used) when fitted.")

# --- tab 3: pit stops ----------------------------------------------------------------------

with tab_pits:
    st.subheader("Pit stop duration")
    stops = pit_stops_table(selected)
    if stops.empty:
        st.info("The selected drivers made no pit stops.")
    else:
        st.caption("Pit lane time is the whole time between entering and leaving the pit lane, "
                   "not only the seconds the car is stationary.")
        hide_long = st.checkbox(
            f"Hide stops over {LONG_STOP_SECONDS} s (red flags, repairs)", value=True)
        timed = stops[stops["Seconds"].notna()]
        shown = timed[timed["Seconds"] <= LONG_STOP_SECONDS] if hide_long else timed
        hidden = len(timed) - len(shown)

        if shown.empty:
            st.info("No timed pit stops to show for the selected drivers.")
        else:
            st.altair_chart(pit_stop_chart(shown, names, mode), width="stretch")
            fastest = shown.loc[shown["Seconds"].idxmin()]
            st.caption(f"Fastest: {fastest['Pit lane time (s)']} s ({fastest['Driver']}, lap {fastest['Lap']}) · "
                       f"Average: {shown['Seconds'].mean():.3f} s over {len(shown)} stops")
        if hidden:
            st.caption(f"{hidden} stop(s) over {LONG_STOP_SECONDS} s hidden from the chart.")
        untimed = len(stops) - len(timed)
        if untimed:
            st.caption(f"{untimed} stop(s) have no time because the driver never left the pit lane "
                       "(for example he retired in the pits).")

        with st.expander("Table view"):
            st.dataframe(stops[["Driver", "Stop", "Lap", "Pit lane time (s)", "Fitted"]],
                         width="stretch", hide_index=True)
