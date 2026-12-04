from engine.geo_utils import dist_m


def check_sliding_bubble(
    user_lat: float,
    user_lon: float,
    pack_center: list[float],
    pack_radius_m: float,
    trigger_m: float = 2500.0,
) -> dict:
    d = dist_m(user_lat, user_lon, pack_center[0], pack_center[1])
    if d >= pack_radius_m:
        status, refresh = "OUT_OF_BOUNDS", True
    elif d >= trigger_m:
        status, refresh = "REFRESH_TRIGGERED", True
    else:
        status, refresh = "INSIDE_BUBBLE", False
    return {
        "status": status,
        "dist_from_center_m": round(d),
        "remaining_buffer_m": max(0, round(pack_radius_m - d)),
        "should_refresh": refresh,
    }