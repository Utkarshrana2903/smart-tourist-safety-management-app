from datetime import datetime
from engine.geo_utils import compass_dir, dist_m


def build_where_am_i_card(
    user_lat: float,
    user_lon: float,
    start_node: int,
    adj: dict[int, list[dict]],
    pois: list[dict],
    local_incident_id: str,
    now_utc: datetime,
) -> dict:
    nearest_road = next((e["name"] for e in adj[start_node] if e["name"]), "an unnamed road")
    nearest_poi = min(pois, key=lambda p: dist_m(user_lat, user_lon, p["lat"], p["lon"]))
    d_poi = round(dist_m(user_lat, user_lon, nearest_poi["lat"], nearest_poi["lon"]))
    rel_dir = compass_dir(nearest_poi["lat"], nearest_poi["lon"], user_lat, user_lon)

    summary = f"Near {nearest_road}, {d_poi}m {rel_dir} of {nearest_poi['name']}"
    sms_text = (
        f"MoDoNER SOS | ID: {local_incident_id} | {summary} | "
        f"UTC: {now_utc.strftime('%Y-%m-%d %H:%M')} | "
        f"https://maps.google.com/?q={user_lat:.6f},{user_lon:.6f}"
    )
    return {
        "nearest_road": nearest_road,
        "nearest_landmark": nearest_poi["name"],
        "distance_to_landmark_m": d_poi,
        "summary": summary,
        "sms_prefill": sms_text,
    }


def get_emergency_fallback_card() -> dict:
    return {
        "note": "Offline fallback active. Use cellular voice/SMS if signal returns; no internet required for emergency calls.",
        "helplines_india": {
            "National Emergency": "112",
            "Police": "100",
            "Ambulance": "108",
            "Women Helpline": "1091",
            "Tourist Helpline": "1363",
        },
        "device_tools": ["Screen Flashlight / SOS Strobe", "Audible Whistle / Siren"],
    }