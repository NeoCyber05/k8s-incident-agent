from __future__ import annotations

import math

import pytest

from aiops_its.its.assets.geometry import EARTH_RADIUS_M, corridor_area, segment_polygon

NGA_TU_SO = (105.8200, 21.0030)
NGA_TU_VONG = (105.8410, 20.9965)


def haversine_m(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def test_segment_polygon_is_a_closed_ring_buffer_wide_on_each_side():
    polygon = segment_polygon(NGA_TU_SO, NGA_TU_VONG, 150)
    ring = polygon["coordinates"][0]
    assert polygon["type"] == "Polygon"
    assert len(ring) == 5 and ring[0] == ring[-1]
    # Corners 0/3 straddle the start point, 1/2 the end point, each buffer metres away.
    for corner, anchor in ((ring[0], NGA_TU_SO), (ring[3], NGA_TU_SO), (ring[1], NGA_TU_VONG), (ring[2], NGA_TU_VONG)):
        assert haversine_m(tuple(corner), anchor) == pytest.approx(150, rel=0.01)


def test_degenerate_segment_has_no_polygon():
    assert segment_polygon(NGA_TU_SO, NGA_TU_SO, 150) is None


def test_corridor_area_has_a_circle_per_vertex_and_a_polygon_per_segment():
    kim_lien = (105.8415, 21.0068)
    clauses = corridor_area([NGA_TU_SO, NGA_TU_VONG, kim_lien], 150)
    circles = [c for c in clauses if "$centerSphere" in c["location"]["$geoWithin"]]
    polygons = [c for c in clauses if "$geometry" in c["location"]["$geoWithin"]]
    assert len(circles) == 3 and len(polygons) == 2
    center, radius = circles[0]["location"]["$geoWithin"]["$centerSphere"]
    assert center == [NGA_TU_SO[0], NGA_TU_SO[1]]
    assert radius == pytest.approx(150 / EARTH_RADIUS_M)


def test_single_point_corridor_is_just_a_circle():
    clauses = corridor_area([NGA_TU_SO], 100)
    assert len(clauses) == 1
