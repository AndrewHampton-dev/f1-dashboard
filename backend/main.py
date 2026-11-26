from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session

from backend import head_to_head, repositories, services
from backend.database import get_db
from backend.schemas import (
    ConstructorStandingRow,
    DriverStandingRow,
    HeadToHead,
    HomeDashResponse,
    TeamDrivers,
)

# `app` is the object the server runs. Start it from the project root with:
#     uvicorn backend.main:app --reload
# ("backend.main:app" = file backend/main.py, variable `app`. --reload restarts the
# server whenever you save a file.)
# Then open http://127.0.0.1:8000/docs to try the endpoint in your browser.
app = FastAPI(title="F1 Stats API")


# @app.get(...)  -> this function answers GET requests to that URL.
# {season}       -> a "path parameter": whatever is in that part of the URL is
#                   passed to the function as the argument named `season`.
# response_model -> what the endpoint is allowed to return. FastAPI checks the
#                   return value against this and turns it into JSON.
@app.get("/standings/{season}/drivers", response_model=list[DriverStandingRow])
def driver_standings(season: int, db: Session = Depends(get_db)):
    # `season: int` is the validation. A request to /standings/abc/drivers gets a
    # 422 error from FastAPI before this function is ever called.
    #
    # `Depends(get_db)` means "run get_db() for this request and give me the
    # session it yields". That's the same session your repository functions take.
    #
    # This is a plain `def`, not `async def`, on purpose: the database calls
    # underneath are synchronous, and FastAPI runs plain `def` endpoints in a
    # thread pool so they don't block the server.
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
