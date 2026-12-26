"""Distance and nearest-rider lookup.

Two things matter here: a distance that is good enough for a 3km dispatch
radius (haversine on an earth radius of 6371km), and a nearest query that does
not scan every rider. Rider positions live in memory in a grid keyed by
~500m cells, so a lookup touches nine cells instead of the whole city.
"""
from __future__ import annotations

import math
import threading
from typing import Iterable

EARTH_R_M = 6371000.0
CELL_DEG = 0.005  # about 550m at the equator


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_R_M * math.asin(math.sqrt(a))


def _cell(lat: float, lng: float) -> tuple[int, int]:
    return int(math.floor(lat / CELL_DEG)), int(math.floor(lng / CELL_DEG))


class RiderIndex:
    """In-memory grid of rider positions, updated on every location ping."""

    def __init__(self) -> None:
        self._grid: dict[tuple[int, int], set[str]] = {}
        self._pos: dict[str, tuple[float, float, float]] = {}
        self._lock = threading.Lock()

    def upsert(self, rider_id: str, lat: float, lng: float, at: float) -> None:
        with self._lock:
            previous = self._pos.get(rider_id)
            if previous:
                old_cell = _cell(previous[0], previous[1])
                if old_cell in self._grid:
                    self._grid[old_cell].discard(rider_id)
            cell = _cell(lat, lng)
            self._grid.setdefault(cell, set()).add(rider_id)
            self._pos[rider_id] = (lat, lng, at)

    def remove(self, rider_id: str) -> None:
        with self._lock:
            previous = self._pos.pop(rider_id, None)
            if previous:
                cell = _cell(previous[0], previous[1])
                if cell in self._grid:
                    self._grid[cell].discard(rider_id)

    def position(self, rider_id: str) -> tuple[float, float, float] | None:
        with self._lock:
            return self._pos.get(rider_id)

    def near(self, lat: float, lng: float, radius_m: float, candidates: Iterable[str] | None = None) -> list[tuple[str, float]]:
        """Riders within radius, nearest first, optionally restricted to a set."""
        allowed = set(candidates) if candidates is not None else None
        base = _cell(lat, lng)
        span = max(1, int(math.ceil(radius_m / (CELL_DEG * 111000))))
        found: list[tuple[str, float]] = []
        with self._lock:
            for dlat in range(-span, span + 1):
                for dlng in range(-span, span + 1):
                    for rider_id in self._grid.get((base[0] + dlat, base[1] + dlng), ()):  # noqa: E501
                        if allowed is not None and rider_id not in allowed:
                            continue
                        pos = self._pos.get(rider_id)
                        if not pos:
                            continue
                        distance = haversine_m(lat, lng, pos[0], pos[1])
                        if distance <= radius_m:
                            found.append((rider_id, distance))
        found.sort(key=lambda item: item[1])
        return found

    def size(self) -> int:
        with self._lock:
            return len(self._pos)

    def clear(self) -> None:
        with self._lock:
            self._grid.clear()
            self._pos.clear()


rider_index = RiderIndex()
