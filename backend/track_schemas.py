"""Shapes of the JSON the driver-by-track endpoint returns (what Streamlit receives)."""
from typing import Literal, Optional

from pydantic import BaseModel

from backend.schemas import StatLine


class TrackVisit(BaseModel):
    """One race weekend the driver took part in at a circuit."""

    season: int
    round_num: int
    race_name: str
    team: str  # the team on his Race result
    qualifying_position: Optional[int] = None  # None: no Qualifying result with a position
    grid_position: Optional[int] = None  # as stored: 0 is a pit-lane start, None is unknown
    finish_position: Optional[int] = None  # the Race result as stored (a DNF keeps the place he was given)
    # How the race ended for him, by the same rules as the DNF and Avg Finish stats:
    #   finished  a classified finish        dnf  started, did not finish
    #   nc        not classified (a finish by status, but the official classification says R / N)
    #   dns       did not start
    outcome: Literal["finished", "dnf", "nc", "dns"]
    status: str  # the Race status as FastF1 reports it ("Finished", "+1 Lap", "Engine", ...)
    points: float  # Race and Sprint points of the weekend together, as in the Points stat


class TrackRow(StatLine):
    """One circuit: the usual stat line over every weekend he raced there, then those weekends."""

    circuit: str
    visits: list[TrackVisit]  # oldest first


class DriverTracks(BaseModel):
    driver_ref: str
    name: str
    code: Optional[str] = None
    tracks: list[TrackRow]  # most visited first, then by circuit name
