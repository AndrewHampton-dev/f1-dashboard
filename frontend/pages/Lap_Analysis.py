import os

import altair as alt
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="F1 Lap & Sector Analysis", layout="wide")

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
def fetch_laps(season: int, round_num: int) -> dict:
    # Every driver's laps in the race, in one call. Picking drivers and laps below
    # filters this, so changing the selection doesn't call the API again.
    return api_get(f"/seasons/{season}/races/{round_num}/laps")


@st.cache_data(ttl=300)
def fetch_sectors(season: int, round_num: int) -> dict:
    return api_get(f"/seasons/{season}/races/{round_num}/sectors")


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


def format_lap_time(ms: float) -> str:
    """92456 -> "1:32.456"."""
    minutes, rest = divmod(round(ms), 60_000)
    return f"{minutes}:{rest / 1000:06.3f}"


def format_sector(ms: float) -> str:
    """27123 -> "27.123" (seconds)."""
    return f"{ms / 1000:.3f}"


# The chart axis holds seconds; this turns a tick like 92.456 into "1:32.456".
# (It runs in the browser, in Vega's expression language.)
TIME_AXIS_LABEL = "floor(datum.value / 60) + ':' + format(datum.value % 60, '06.3f')"

# --- chart colours -------------------------------------------------------------------
# Eight line colours, in a fixed order (light and dark versions of the same eight hues).
# The order matters: neighbours in this list are the pairs that stay easy to tell apart
# for colour-blind readers, so never shuffle it. Checked with a palette validator.
SERIES_COLORS = {
    "light": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    "dark": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
}
# a ninth line would need a colour that looks like another
MAX_DRIVERS = len(SERIES_COLORS["light"])
CHART_INK = {  # axis text, gridlines and the hover line
    "light": {"text": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2"},
    "dark": {"text": "#9c9c9c", "grid": "#303030", "axis": "#474747"},
}


def theme_mode() -> str:
    """"dark" or "light", from the Streamlit theme. Falls back to light when it isn't known
    (Streamlit can report nothing on the very first run; the next click fixes it)."""
    try:
        return "dark" if st.context.theme.type == "dark" else "light"
    except Exception:
        return "light"


def assign_slots(selected: list[str], slots: dict[str, int]) -> dict[str, int]:
    """Give each selected driver a colour slot, and remember it.

    `slots` is what the page remembers from earlier: a colour for every driver picked so
    far this session, selected or not. A driver keeps his colour while others are added or
    removed, and gets it back if he is removed and picked again. A driver with no colour
    yet (or whose colour a driver ahead of him in `selected` is using) gets the lowest
    slot nobody selected is using. Returns the updated memory.
    """
    memory = dict(slots)
    in_use: set[int] = set()
    for ref in selected:
        if memory.get(ref) in in_use or ref not in memory:
            memory.pop(ref, None)  # needs a new slot, below
        else:
            in_use.add(memory[ref])
    for ref in selected:
        if ref not in memory:
            memory[ref] = next(i for i in range(MAX_DRIVERS) if i not in in_use)
            in_use.add(memory[ref])
    return memory


def laps_table(drivers: list[dict], lap_filter) -> pd.DataFrame:
    """One row per lap for the given drivers, keeping the laps lap_filter says yes to."""
    rows = []
    for driver in drivers:
        for lap in driver["laps"]:
            if lap_filter(lap):
                rows.append({
                    "Driver": short_name(driver),
                    "Lap": lap["lap_number"],
                    "Seconds": lap["lap_time_ms"] / 1000,
                    "Lap time": format_lap_time(lap["lap_time_ms"]),
                    "Compound": lap["tire_compound"] or "—",
                })
    return pd.DataFrame(rows, columns=["Driver", "Lap", "Seconds", "Lap time", "Compound"])


def lap_time_chart(table: pd.DataFrame, color_of: dict[str, str], mode: str) -> alt.LayerChart:
    """Lap time against lap number, one line per driver. Faster laps are higher up.

    color_of maps a driver's short name to his colour. Hovering a lap draws a vertical
    line and lists every driver's time on that lap.
    """
    ink = CHART_INK[mode]
    shown = set(table["Driver"])
    names = [name for name in color_of if name in shown]  # drivers with something to plot

    # One row per lap with a text column per driver ("1:32.456"), for the hover tooltip.
    # The columns are called d0, d1, ... so a driver name can't break the field syntax.
    wide = table.pivot(index="Lap", columns="Driver", values="Lap time").reindex(columns=names)
    wide.columns = [f"d{i}" for i in range(len(names))]
    wide = wide.fillna("—").reset_index()
    tooltip = [alt.Tooltip("Lap:Q", title="Lap")] + [
        alt.Tooltip(f"d{i}:N", title=name) for i, name in enumerate(names)
    ]

    hover = alt.selection_point(fields=["Lap"], nearest=True, on="pointerover",
                                clear="pointerout", empty=False)
    x = alt.X("Lap:Q", title="Lap number", scale=alt.Scale(zero=False, nice=False),
              axis=alt.Axis(tickMinStep=1, format="d"))  # whole laps only, even when just one is plotted
    y = alt.Y("Seconds:Q", title="Lap time (M:SS.mmm)", scale=alt.Scale(reverse=True, zero=False),
              axis=alt.Axis(labelExpr=TIME_AXIS_LABEL))
    color = alt.Color("Driver:N", title=None, sort=names,
                      scale=alt.Scale(domain=names, range=[color_of[n] for n in names]),
                      legend=alt.Legend(orient="top", symbolType="stroke", symbolStrokeWidth=3))

    lines = alt.Chart(table).mark_line(strokeWidth=2, strokeJoin="round", strokeCap="round") \
        .encode(x=x, y=y, color=color)
    # 8px dots on every lap; the ones on the hovered lap grow.
    dots = alt.Chart(table).mark_point(filled=True, opacity=1) \
        .encode(x=x, y=y, color=color,
                size=alt.condition(hover, alt.value(130), alt.value(50)))
    # The hover line. It is invisible until the pointer is near a lap, then snaps to it.
    rule = alt.Chart(wide).mark_rule(strokeWidth=1, color=ink["axis"]) \
        .encode(x="Lap:Q", tooltip=tooltip,
                opacity=alt.condition(hover, alt.value(1), alt.value(0))) \
        .add_params(hover)

    return (
        (rule + lines + dots)
        .properties(height=380)
        .configure_axis(gridColor=ink["grid"], domainColor=ink["axis"], tickColor=ink["axis"],
                        labelColor=ink["text"], titleColor=ink["text"], gridDash=[], gridWidth=1)
        .configure_legend(labelColor=ink["text"])
        .configure_view(stroke=None)
    )


def show_lap_chart(table: pd.DataFrame, color_of: dict[str, str], mode: str):
    """The chart, plus its table twin for anyone who prefers numbers (or can't tell the colours apart)."""
    st.altair_chart(lap_time_chart(table, color_of, mode), width="stretch")
    with st.expander("Table view"):
        st.dataframe(table[["Driver", "Lap", "Lap time", "Compound"]],
                     width="stretch", hide_index=True)


st.title("🏎️ Lap & Sector Analysis")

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

# Only races whose laps are in the database can be analysed.
races_with_laps = [race for race in races if race["has_laps"]]
if not races_with_laps:
    st.info(f"No lap data has been loaded for {season} yet.")
    st.stop()

race_labels = {race["round_num"]
    : f"{race['round_num']}. {race['race_name']}" for race in races_with_laps}
round_num = st.sidebar.selectbox("Track", options=list(race_labels), format_func=race_labels.get,
                                 index=len(race_labels) - 1)  # the latest race
if len(races_with_laps) < len(races):
    st.sidebar.caption("Races without lap data are not listed.")

try:
    laps = fetch_laps(season, round_num)
except requests.RequestException as err:
    show_error(err)
    st.stop()

# --- sidebar: drivers and laps -------------------------------------------------------

drivers_by_ref = {driver["driver_ref"]: driver for driver in laps["drivers"]}  # finishing order
# Streamlit gives a picker a fresh state when its options or default change. Another race
# usually has a different finishing order, so it starts again from the defaults (the top
# two finishers, no laps picked).
selected_refs = st.sidebar.multiselect(
    "Drivers",
    options=list(drivers_by_ref),
    format_func=lambda ref: driver_label(drivers_by_ref[ref]),
    default=list(drivers_by_ref)[:2],
    max_selections=MAX_DRIVERS,
    help=f"Up to {MAX_DRIVERS} drivers, so every line has its own colour.",
)
selected_laps = st.sidebar.multiselect(
    "Laps (for the Specific laps chart)",
    options=list(range(1, laps["total_laps"] + 1)),
)

st.caption(f"{laps['race_name']} {season}")

if not selected_refs:
    st.info("Pick one or more drivers in the sidebar.")
    st.stop()

# A driver keeps his colour, whatever else is added or removed.
st.session_state["driver_slots"] = assign_slots(
    selected_refs, st.session_state.get("driver_slots", {}))
mode = theme_mode()
color_of = {short_name(drivers_by_ref[ref]): SERIES_COLORS[mode][st.session_state["driver_slots"][ref]]
            for ref in selected_refs}

selected = [drivers_by_ref[ref] for ref in selected_refs]
tab_laps, tab_sectors = st.tabs(["Lap Analytics", "Sector Analytics"])

# --- tab 1: lap times ----------------------------------------------------------------

with tab_laps:
    st.subheader("Quick laps timeline")
    st.caption("Quick laps are within 107% of the driver's own best, so most pit, safety-car and "
               "opening laps drop out. Faster laps are higher up.")
    quick = laps_table(selected, lambda lap: lap["is_quick"])
    if quick.empty:
        st.info("None of the selected drivers has a quick lap.")
    else:
        show_lap_chart(quick, color_of, mode)

    st.subheader("Specific laps")
    if not selected_laps:
        st.caption("Pick one or more laps in the sidebar to compare them.")
    else:
        wanted = set(selected_laps)
        specific = laps_table(selected, lambda lap: lap["lap_number"] in wanted)
        if specific.empty:
            st.info("The selected drivers have no recorded time for those laps.")
        else:
            show_lap_chart(specific, color_of, mode)

# --- tab 2: sectors ------------------------------------------------------------------

with tab_sectors:
    try:
        sectors = fetch_sectors(season, round_num)
    except requests.RequestException as err:
        show_error(err)
        st.stop()

    sectors_by_ref = {driver["driver_ref"]: driver for driver in sectors["drivers"]}
    table_rows, missing = [], []
    for ref in selected_refs:
        driver = sectors_by_ref[ref]
        best, ideal = driver["best_lap"], driver["ideal"]
        if best is None:
            missing.append(short_name(driver))
            continue
        table_rows.append({
            "Driver": short_name(driver),
            ("Actual Best Lap", "Sector 1"): format_sector(best["sector1_ms"]),
            ("Actual Best Lap", "Sector 2"): format_sector(best["sector2_ms"]),
            ("Actual Best Lap", "Sector 3"): format_sector(best["sector3_ms"]),
            ("Theoretical Ideal", "Sector 1"): format_sector(ideal["sector1_ms"]),
            ("Theoretical Ideal", "Sector 2"): format_sector(ideal["sector2_ms"]),
            ("Theoretical Ideal", "Sector 3"): format_sector(ideal["sector3_ms"]),
            ("Total Lap Time", "Time"): format_lap_time(best["lap_time_ms"]),
        })

    if table_rows:
        st.subheader("Sector Times Comparison")
        sector_table = pd.DataFrame(table_rows).set_index("Driver")
        sector_table.columns = pd.MultiIndex.from_tuples(sector_table.columns)
        st.table(sector_table)
        st.caption("Sector times are in seconds. Actual Best Lap is the driver's quickest lap "
                   "and its sectors. Theoretical Ideal takes the best of each sector across all "
                   "the driver's quick laps (faster than 107% of their best lap), so it can never "
                   "be slower than the actual lap.")
    else:
        st.warning("No sector data is available for the selected drivers.")

    if missing:
        st.warning(f"No sector times found for: **{', '.join(missing)}**. They may have "
                   "retired early, or the timing data had gaps.")
