import math
from config import CENTER_LAT

HIGHWAY_RISK = {
    "primary": 0.12, "primary_link": 0.15, "secondary": 0.15, "secondary_link": 0.18,
    "trunk": 0.15, "trunk_link": 0.18, "tertiary": 0.28, "tertiary_link": 0.30,
    "residential": 0.38, "living_street": 0.35, "unclassified": 0.55, "service": 0.62,
    "pedestrian": 0.45, "footway": 0.72, "path": 0.85, "track": 0.88, "steps": 0.78,
}


def dist_m(lat1: float, lon1: float, lat2: float, lon2: float, ref_lat: float = CENTER_LAT) -> float:
    cos_lat = math.cos(math.radians(ref_lat))
    return math.hypot((lon1 - lon2) * 111_320.0 * cos_lat, (lat1 - lat2) * 111_320.0)


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def compass_dir(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    dirs = ["North", "Northeast", "East", "Southeast", "South", "Southwest", "West", "Northwest"]
    ang = (math.degrees(math.atan2(lon2 - lon1, lat2 - lat1)) + 360.0) % 360.0
    return dirs[int((ang + 22.5) // 45) % 8]


def snap_to_nearest_node(lat: float, lon: float, nodes: list[list[float]]) -> int:
    return min(range(len(nodes)), key=lambda i: dist_m(lat, lon, nodes[i][0], nodes[i][1]))

# Add this function to the bottom of engine/geo_utils.py
def point_to_segment_dist_m(
    plat: float, plon: float,
    lat1: float, lon1: float,
    lat2: float, lon2: float,
    ref_lat: float = CENTER_LAT,
) -> float:
    """Shortest distance in meters from point P to line segment AB."""
    cos_lat = math.cos(math.radians(ref_lat))
    ax, ay = lon1 * 111_320.0 * cos_lat, lat1 * 111_320.0
    bx, by = lon2 * 111_320.0 * cos_lat, lat2 * 111_320.0
    px, py = plon * 111_320.0 * cos_lat, plat * 111_320.0

    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(px - ax, py - ay)

    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x, proj_y = ax + t * dx, ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)