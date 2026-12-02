from pydantic import BaseModel, ConfigDict
from typing import List, Optional
import datetime


class ConstructorStandingRow(BaseModel):
    position: int
    team: str
    points: float
    wins: int


class DriverStandingRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    position: int
    name: str
    team: str
    points: float
    wins: int


class LeaderChallengerSummary(BaseModel):
    leader_name: str
    leader_points: float
    leader_points_gap: float

    second_challenger_name: str
    second_challenger_points: float
    second_challenger_points_gap: float

    third_challenger_name: str
    third_challenger_points: float
    third_challenger_points_gap: float


class RaceInfoSummary(BaseModel):
    race_remaining: int
    next_race: Optional[str] = None
    next_race_date: Optional[datetime.date] = None


class HeadToHead(BaseModel):
    first_driver_name: str
    first_driver_team: str
    first_driver_races: int
    first_driver_points: float
    first_driver_wins: int
    first_driver_poles: int
    first_driver_dnf: int
    first_driver_avg_qualifying_position: Optional[float] = None
    first_driver_avg_grid_position: Optional[float] = None
    first_driver_avg_finish_position: Optional[float] = None

    second_driver_name: str
    second_driver_team: str
    second_driver_races: int
    second_driver_points: float
    second_driver_wins: int
    second_driver_poles: int
    second_driver_dnf: int
    second_driver_avg_qualifying_position: Optional[float] = None
    second_driver_avg_grid_position: Optional[float] = None
    second_driver_avg_finish_position: Optional[float] = None


class DriverOption(BaseModel):
    driver_ref: str
    code: Optional[str] = None
    full_name: str


class TeamDrivers(BaseModel):
    team: str
    drivers: List[DriverOption]


class StatLine(BaseModel):
    """One driver's numbers over some set of races (a season, or a whole career)."""
    races: int
    points: float
    wins: int
    poles: int
    dnfs: int
    avg_qualifying: Optional[float] = None
    avg_grid: Optional[float] = None  # None when there is nothing to average
    avg_finish: Optional[float] = None


class SeasonStatsRow(StatLine):
    season: int
    teams: List[str]  # in the order they raced for them, e.g. ["Red Bull", "Racing Bulls"]


class DriverSeasonSummary(SeasonStatsRow):
    driver_ref: str
    name: str
    code: Optional[str] = None


class Driver(BaseModel):
    driver_name: str
    driver_team: str
    driver_wins: int
    driver_points: int

    driver_poles: int
    driver_dnf: int
    driver_avg_grid_position: float
    driver_avg_finish_position: float


class DriverCareer(BaseModel):
    driver_ref: str
    name: str
    code: Optional[str] = None
    nationality: Optional[str] = None
    teams: List[str]  # every team, oldest first
    totals: StatLine  # across all seasons, not an average of the season averages
    seasons: List[SeasonStatsRow]  # oldest first


class LapSectorAnalysis(BaseModel):
    quick_lap_time: Optional[int] = None
    quick_lap_lap_number: Optional[int] = None

    specific_lap_time: Optional[int] = None
    specific_lap_lap_number: Optional[int] = None


class HomeDashResponse(BaseModel):
    constructor_summary: LeaderChallengerSummary
    driver_summary: LeaderChallengerSummary
    race_info: RaceInfoSummary

    constructor_standings: List[ConstructorStandingRow]
    driver_standings: List[DriverStandingRow]
