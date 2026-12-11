from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session
from backend.observability import RequestLogMiddleware, configure_logging, health_router

from backend import (
    Driver_History,
    head_to_head,
    lap_analysis,
    repositories,
    services,
    tire_strategy,
    track_history,
)
from backend.database import get_db
from backend.lap_schemas import RaceLaps, RaceOption, RaceSectors
from backend.schemas import (
    ConstructorStandingRow,
    DriverCareer,
    DriverOption,
    DriverSeasonSummary,
    DriverStandingRow,
    HeadToHead,
    HomeDashResponse,
    TeamDrivers,
)
from backend.tire_schemas import RaceStrategy
from backend.track_schemas import DriverTracks

configure_logging()

# `app` is the object the server runs. Start it from the project root with:
#     uvicorn backend.main:app --reload
# ("backend.main:app" = file backend/main.py, variable `app`. --reload restarts the
# server whenever you save a file.)
# Then open http://127.0.0.1:8000/docs to try the endpoint in your browser.
app = FastAPI(title="F1 Stats API")

app.add_middleware(RequestLogMiddleware)
app.include_router(health_router)

# @app.get(...)  -> this function answers GET requests to that URL.
# {season}       -> a "path parameter": whatever is in that part of the URL is
#                   passed to the function as the argument named `season`.
# response_model -> what the endpoint is allowed to return. FastAPI checks the
#                   return value against this and turns it into JSON.


@app.get("/standings/{season}/drivers", response_model=list[DriverStandingRow])
def driver_standings(season: int, db: Session = Depends(get_db)):

    rows = repositories.get_driver_standings(db, season)
    if not rows:
        # An unknown season isn't a server error. 404 tells the caller
        # "nothing here", and Streamlit can show a friendly message for it.
        raise HTTPException(status_code=404, detail=f"No data for season {season}")
    return rows


# Same shape as the drivers endpoint, different repository function and schema.
@app.get("/standings/{season}/constructors", response_model=list[ConstructorStandingRow])
def constructor_standings(season: int, db: Session = Depends(get_db)):
    rows = repositories.get_constructor_standings(db, season)
    if not rows:
        raise HTTPException(status_code=404, detail=f"No data for season {season}")
    return rows


# One call that returns everything the home page needs (summaries, race info and
# both full standings tables), so Streamlit makes a single request.
@app.get("/home/{season}", response_model=HomeDashResponse)
def home(season: int, db: Session = Depends(get_db)):
    summary = services.get_home_summary(db, season)
    if summary is None:
        raise HTTPException(
            status_code=404, detail=f"Not enough standings data for season {season}")
    return summary


# --- Driver head-to-head page ---------------------------------------------------


@app.get("/seasons", response_model=list[int])
def seasons(db: Session = Depends(get_db)):
    """Seasons that have race results loaded, newest first (fills the season dropdown)."""
    return head_to_head.get_available_seasons(db)


@app.get("/seasons/{season}/teams", response_model=list[TeamDrivers])
def season_teams(season: int, db: Session = Depends(get_db)):
    """Each team and the drivers who raced for it that season (fills the team/driver dropdowns)."""
    teams = head_to_head.get_teams_and_drivers(db, season)
    if not teams:
        raise HTTPException(status_code=404, detail=f"No data for season {season}")
    return teams


# driver1 and driver2 are not in the path, so FastAPI reads them from the query
# string: /seasons/2025/head-to-head?driver1=norris&driver2=piastri
# Leaving one out gets an automatic 422.
@app.get("/seasons/{season}/head-to-head", response_model=HeadToHead)
def driver_head_to_head(season: int, driver1: str, driver2: str, db: Session = Depends(get_db)):
    if driver1 == driver2:
        raise HTTPException(status_code=400, detail="Pick two different drivers")
    try:
        return head_to_head.get_head_to_head(db, season, driver1, driver2)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


# --- Driver history page ---------------------------------------------------------


@app.get("/drivers", response_model=list[DriverOption])
def drivers(db: Session = Depends(get_db)):
    """Every driver who has a race result, by name (fills the Overall tab's dropdown)."""
    return Driver_History.get_all_drivers(db)


# Two path parameters. driver_ref is the id the dropdowns send ("norris", "max_verstappen").
@app.get("/seasons/{season}/drivers/{driver_ref}", response_model=DriverSeasonSummary)
def driver_season(season: int, driver_ref: str, db: Session = Depends(get_db)):
    try:
        return Driver_History.get_driver_season_summary(db, season, driver_ref)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


@app.get("/drivers/{driver_ref}/career", response_model=DriverCareer)
def driver_career(driver_ref: str, db: Session = Depends(get_db)):
    try:
        return Driver_History.get_driver_career(db, driver_ref)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


@app.get("/drivers/{driver_ref}/tracks", response_model=DriverTracks)
def driver_tracks(driver_ref: str, db: Session = Depends(get_db)):
    """The driver's stats at every circuit he has raced at, each with its race weekends."""
    try:
        return track_history.get_driver_tracks(db, driver_ref)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


# --- Lap analysis page -----------------------------------------------------------


@app.get("/seasons/{season}/races", response_model=list[RaceOption])
def season_races(season: int, db: Session = Depends(get_db)):
    """The season's races in round order, and whether each has lap data (fills the Track dropdown)."""
    races = lap_analysis.get_races(db, season)
    if not races:
        raise HTTPException(status_code=404, detail=f"No race results for season {season}")
    return races


# Every driver's laps in one race, each flagged quick or not. One call per race: the page
# then picks drivers and laps from it without asking the API again.
@app.get("/seasons/{season}/races/{round_num}/laps", response_model=RaceLaps)
def race_laps(season: int, round_num: int, db: Session = Depends(get_db)):
    try:
        return lap_analysis.get_race_laps(db, season, round_num)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


@app.get("/seasons/{season}/races/{round_num}/sectors", response_model=RaceSectors)
def race_sectors(season: int, round_num: int, db: Session = Depends(get_db)):
    try:
        return lap_analysis.get_race_sectors(db, season, round_num)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))


# --- Tire & pit strategy page ----------------------------------------------------
# (the Track dropdown uses /seasons/{season}/races above)


# Every driver's stints, tyre life and pit stops in one race, in one call: the page then
# picks drivers from it without asking the API again.
@app.get("/seasons/{season}/races/{round_num}/strategy", response_model=RaceStrategy)
def race_strategy(season: int, round_num: int, db: Session = Depends(get_db)):
    try:
        return tire_strategy.get_race_strategy(db, season, round_num)
    except head_to_head.NoResultsError as err:
        raise HTTPException(status_code=404, detail=str(err))
