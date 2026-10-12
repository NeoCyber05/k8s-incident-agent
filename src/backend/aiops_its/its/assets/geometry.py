"""Corridor buffer as MongoDB ``$geoWithin`` clauses (no geometry library needed).

Points are (lon, lat). Segment rectangles use a local equirectangular projection
around the segment's mid latitude: exact enough for city corridors of a few km.
"""

from __future__ import annotations

from collections.abc import Sequence
import math
from typing import Any

# MongoDB converts $centerSphere radians with this equatorial radius.
EARTH_RADIUS_M = 6_378_100.0
METERS_PER_DEGREE_LAT = 111_320.0

Point = tuple[float, float]


def segment_polygon(a: Point, b: Point, buffer_m: float) -> dict[str, Any] | None:
    """Rectangle ``buffer_m`` either side of segment a→b, or None when a == b."""
    mid_lat = math.radians((a[1] + b[1]) / 2)
    meters_per_degree_lon = METERS_PER_DEGREE_LAT * math.cos(mid_lat)
    dx = (b[0] - a[0]) * meters_per_degree_lon
    dy = (b[1] - a[1]) * METERS_PER_DEGREE_LAT
    length = math.hypot(dx, dy)
    if length == 0:
        return None
    # Unit normal scaled to the buffer, converted back to degrees.
    east = -dy / length * buffer_m / meters_per_degree_lon
    north = dx / length * buffer_m / METERS_PER_DEGREE_LAT
    corners = [
        [a[0] + east, a[1] + north],
        [b[0] + east, b[1] + north],
        [b[0] - east, b[1] - north],
        [a[0] - east, a[1] - north],
    ]
    return {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}


def corridor_area(points: Sequence[Point], buffer_m: float) -> list[dict[str, Any]]:
    """``$or`` clauses whose union is the ``buffer_m`` buffer around the polyline."""
    clauses: list[dict[str, Any]] = [
        {"location": {"$geoWithin": {"$centerSphere": [[lon, lat], buffer_m / EARTH_RADIUS_M]}}}
        for lon, lat in points
    ]
    for a, b in zip(points, points[1:]):
        polygon = segment_polygon(a, b, buffer_m)
        if polygon is not None:
            clauses.append({"location": {"$geoWithin": {"$geometry": polygon}}})
    return clauses
