"""Shapes of the JSON the lap endpoints return (what Streamlit receives).

All times are in milliseconds, exactly as stored in the database. The page turns them
into seconds or M:SS.mmm for display.
"""
from pydantic import BaseModel


class RaceOption(BaseModel):
    """One race in a season, for the Track dropdown."""

    round_num: int
    race_name: str
    has_laps: bool  # False when only the results are loaded, not the laps


class LapRow(BaseModel):
    lap_number: int
    lap_time_ms: float
    is_quick: bool  # faster than 107% of this driver's best lap in the race
    tire_compound: str | None = None


class DriverLaps(BaseModel):
    driver_ref: str
    code: str | None = None
    full_name: str
    laps: list[LapRow]  # in lap order; laps with no recorded time are not included


class RaceLaps(BaseModel):
    season: int
    round_num: int
    race_name: str
    total_laps: int  # the highest lap number any driver completed
    drivers: list[DriverLaps]  # drivers who have laps, in finishing order


class SectorTimes(BaseModel):
    sector1_ms: float
    sector2_ms: float
    sector3_ms: float


class BestLap(SectorTimes):
    lap_number: int
    lap_time_ms: float


class DriverSectors(BaseModel):
    driver_ref: str
    code: str | None = None
    full_name: str
    # Both are None when the driver has no lap with all three sector times recorded.
    best_lap: BestLap | None = None  # the driver's quickest lap and its sectors
    ideal: SectorTimes | None = None  # the best of each sector over the driver's quick laps


class RaceSectors(BaseModel):
    season: int
    round_num: int
    race_name: str
    drivers: list[DriverSectors]  # same drivers, same order as the laps endpoint
