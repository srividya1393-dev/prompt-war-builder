"""Geospatial calculations for distance, bearings, danger avoidance, and routes."""

from __future__ import annotations

import math
from typing import List, Tuple

from app.models import CandidateRoute, DangerZone, RiskLevel, RoutePoint


EARTH_RADIUS_KM = 6371.0

REGION_NEIGHBORS: dict[str, tuple[str, ...]] = {
    "North": ("West", "East", "South", "North-East"),
    "West": ("North", "South", "East", "North-East"),
    "South": ("West", "East", "North", "North-East"),
    "East": ("North-East", "North", "South", "West"),
    "North-East": ("East", "North", "West", "South"),
}


def region_priority_rank(origin_region: str, candidate_region: str) -> int:
    """Return 0 for same region, 1..4 for neighbouring distance order."""
    if origin_region == candidate_region:
        return 0
    neighbors = REGION_NEIGHBORS.get(origin_region, ())
    if candidate_region in neighbors:
        return 1 + neighbors.index(candidate_region)
    return 99


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two coordinates."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(EARTH_RADIUS_KM * c, 2)


def bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate compass bearing (0-360 degrees) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_lambda = math.radians(lon2 - lon1)
    y = math.sin(d_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(d_lambda)
    theta = math.degrees(math.atan2(y, x))
    return round((theta + 360.0) % 360.0, 1)


def _to_local_xy(lat: float, lon: float, ref_lat: float, ref_lon: float) -> Tuple[float, float]:
    """Approximate local tangent plane projection in kilometers."""
    x = (lon - ref_lon) * 111.32 * math.cos(math.radians(ref_lat))
    y = (lat - ref_lat) * 110.57
    return x, y


def point_to_segment_distance_km(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    """Minimum distance in km from point P to segment AB using local projection."""
    ref_lat = (ax + bx + px) / 3.0
    ref_lon = (ay + by + py) / 3.0
    p_x, p_y = _to_local_xy(px, py, ref_lat, ref_lon)
    a_x, a_y = _to_local_xy(ax, ay, ref_lat, ref_lon)
    b_x, b_y = _to_local_xy(bx, by, ref_lat, ref_lon)

    abx = b_x - a_x
    aby = b_y - a_y
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq == 0:
        return math.hypot(p_x - a_x, p_y - a_y)
    t = max(0.0, min(1.0, ((p_x - a_x) * abx + (p_y - a_y) * aby) / ab_len_sq))
    proj_x = a_x + t * abx
    proj_y = a_y + t * aby
    return math.hypot(p_x - proj_x, p_y - proj_y)


def polyline_length_km(waypoints: List[RoutePoint]) -> float:
    """Total distance in km along a sequence of RoutePoints."""
    total = 0.0
    for idx in range(len(waypoints) - 1):
        total += haversine_km(
            waypoints[idx].lat,
            waypoints[idx].lon,
            waypoints[idx + 1].lat,
            waypoints[idx + 1].lon,
        )
    return round(total, 2)


def evaluate_route_risk(
    waypoints: List[RoutePoint], danger_zones: List[DangerZone]
) -> Tuple[int, RiskLevel, float]:
    """Count danger zone intersections, highest risk encountered, and safety score."""
    intersections = 0
    max_risk = RiskLevel.LOW
    risk_penalty = 0.0
    risk_rank = {RiskLevel.LOW: 1, RiskLevel.MEDIUM: 2, RiskLevel.HIGH: 3}

    for zone in danger_zones:
        hit = False
        for idx in range(len(waypoints) - 1):
            dist = point_to_segment_distance_km(
                zone.lat,
                zone.lon,
                waypoints[idx].lat,
                waypoints[idx].lon,
                waypoints[idx + 1].lat,
                waypoints[idx + 1].lon,
            )
            if dist <= zone.radius_km + 1.5:
                hit = True
                break
        if hit:
            intersections += 1
            if risk_rank[zone.risk_level] > risk_rank[max_risk]:
                max_risk = zone.risk_level
            risk_penalty += 45.0 if zone.risk_level == RiskLevel.HIGH else (
                25.0 if zone.risk_level == RiskLevel.MEDIUM else 10.0
            )

    distance_km = polyline_length_km(waypoints)
    safety_score = round(max(5.0, 100.0 - risk_penalty - (distance_km * 0.025)), 1)
    return intersections, max_risk, safety_score


def build_candidate_routes(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    danger_zones: List[DangerZone],
    speed_kmh: float = 50.0,
) -> List[CandidateRoute]:
    """Generate 3 candidate corridors (Direct, North/East Detour, South/West Detour)."""
    d_lat = dest_lat - origin_lat
    d_lon = dest_lon - origin_lon
    length = math.hypot(d_lat, d_lon) or 0.05
    # Perpendicular unit vector
    perp_lat = -d_lon / length
    perp_lon = d_lat / length
    offset = max(0.08, min(1.8, length * 0.28))

    mid_lat = (origin_lat + dest_lat) / 2.0
    mid_lon = (origin_lon + dest_lon) / 2.0

    # Slight curve on direct route for realistic polyline interpolation
    direct_wps = [
        RoutePoint(lat=round(origin_lat, 5), lon=round(origin_lon, 5)),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.33 + perp_lat * 0.012, 5),
            lon=round(origin_lon + d_lon * 0.33 + perp_lon * 0.012, 5),
        ),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.67 - perp_lat * 0.01, 5),
            lon=round(origin_lon + d_lon * 0.67 - perp_lon * 0.01, 5),
        ),
        RoutePoint(lat=round(dest_lat, 5), lon=round(dest_lon, 5)),
    ]

    detour_a_wps = [
        RoutePoint(lat=round(origin_lat, 5), lon=round(origin_lon, 5)),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.28 + perp_lat * offset * 0.85, 5),
            lon=round(origin_lon + d_lon * 0.28 + perp_lon * offset * 0.85, 5),
        ),
        RoutePoint(
            lat=round(mid_lat + perp_lat * offset, 5),
            lon=round(mid_lon + perp_lon * offset, 5),
        ),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.72 + perp_lat * offset * 0.85, 5),
            lon=round(origin_lon + d_lon * 0.72 + perp_lon * offset * 0.85, 5),
        ),
        RoutePoint(lat=round(dest_lat, 5), lon=round(dest_lon, 5)),
    ]

    detour_b_wps = [
        RoutePoint(lat=round(origin_lat, 5), lon=round(origin_lon, 5)),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.28 - perp_lat * offset * 0.85, 5),
            lon=round(origin_lon + d_lon * 0.28 - perp_lon * offset * 0.85, 5),
        ),
        RoutePoint(
            lat=round(mid_lat - perp_lat * offset, 5),
            lon=round(mid_lon - perp_lon * offset, 5),
        ),
        RoutePoint(
            lat=round(origin_lat + d_lat * 0.72 - perp_lat * offset * 0.85, 5),
            lon=round(origin_lon + d_lon * 0.72 - perp_lon * offset * 0.85, 5),
        ),
        RoutePoint(lat=round(dest_lat, 5), lon=round(dest_lon, 5)),
    ]

    candidates_raw = [
        ("route-direct", "Direct Express Corridor", direct_wps),
        ("route-detour-alpha", "Northern Bypass Corridor", detour_a_wps),
        ("route-detour-beta", "Southern Bypass Corridor", detour_b_wps),
    ]

    routes: List[CandidateRoute] = []
    for route_id, name, wps in candidates_raw:
        dist_km = polyline_length_km(wps)
        intersections, max_risk, safety_score = evaluate_route_risk(wps, danger_zones)
        est_minutes = round((dist_km / max(15.0, speed_kmh)) * 60.0, 1)
        routes.append(
            CandidateRoute(
                route_id=route_id,
                name=name,
                waypoints=wps,
                distance_km=dist_km,
                estimated_minutes=est_minutes,
                danger_intersections=intersections,
                max_risk=max_risk,
                safety_score=safety_score,
                selected=False,
            )
        )

    # Sort primarily by fewest danger intersections, then highest safety score, then shortest distance
    routes.sort(key=lambda r: (r.danger_intersections, -r.safety_score, r.distance_km))
    routes[0].selected = True
    return routes
