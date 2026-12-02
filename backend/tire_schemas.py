"""Shapes of the JSON the Tire & Pit Strategy endpoint returns (what Streamlit receives).

Times are in milliseconds, tyre life in laps, as stored in the database.
"""
from pydantic import BaseModel


class StrategyLap(BaseModel):
    """One lap, with just what the tyre-age chart needs."""

    lap_number: int
    stint: int
    tire_compound: str | None = None
    tire_life: int | None = None  # laps on this set of tyres, as FastF1 counts them


class StintRow(BaseModel):
    """One set of tyres: from the lap it was fitted to the lap it came off."""

    stint: int  # 1 = the first set, 2 = the second... A HARD -> HARD stop is two stints.
    compound: str | None = None  # the first compound recorded in the stint
    start_lap: int
    end_lap: int
    laps: int  # how many laps of the stint have data (end_lap - start_lap + 1 unless some are missing)
    start_tire_life: int | None = None  # tyre life on the stint's first lap (not 0: see the page note)
    end_tire_life: int | None = None
    fresh_tire: bool | None = None  # True: new when fitted. False: a used set. None: unknown.


class PitStopRow(BaseModel):
    stop_number: int  # 1 = first stop
    lap: int  # the lap the driver came into the pits (the in-lap)
    in_time_ms: float  # session clock when he entered the pit lane
    out_time_ms: float | None = None  # when he left it (None: he never did, e.g. retired in the pits)
    duration_ms: float | None = None  # out - in: the whole time in the pit lane, not just the stationary part
    fitted_compound: str | None = None  # the compound on the lap after the stop


class DriverStrategy(BaseModel):
    driver_ref: str
    code: str | None = None
    full_name: str
    stints: list[StintRow]
    pit_stops: list[PitStopRow]
    laps: list[StrategyLap]  # every lap with stint data, in lap order


class RaceStrategy(BaseModel):
    season: int
    round_num: int
    race_name: str
    total_laps: int  # the highest lap number any driver has
    drivers: list[DriverStrategy]  # drivers with tyre data, in finishing order
