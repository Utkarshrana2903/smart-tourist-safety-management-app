from datetime import datetime
from engine.geo_utils import dist_m


def build_rolling_risk_zones(
    sos_events: list[dict],
    now_utc: datetime,
    cluster_radius_m: float = 300.0,
    window_hours: float = 24.0,
) -> list[dict]:
    active = [
        e for e in sos_events
        if 0 <= (now_utc - e["ts"]).total_seconds() <= window_hours * 3600.0
    ]

    clusters = []
    for ev in active:
        placed = False
        for c in clusters:
            if dist_m(ev["lat"], ev["lon"], c["lat"], c["lon"]) <= cluster_radius_m:
                c["events"].append(ev)
                c["lat"] = sum(x["lat"] for x in c["events"]) / len(c["events"])
                c["lon"] = sum(x["lon"] for x in c["events"]) / len(c["events"])
                placed = True
                break
        if not placed:
            clusters.append({"lat": ev["lat"], "lon": ev["lon"], "events": [ev]})

    zones = []
    for c in clusters:
        n = len(c["events"])
        if n >= 5:
            tier, radius, weight, color = "RED", 150, 1.0, "#dc2626"
        elif n >= 3:
            tier, radius, weight, color = "YELLOW", 250, 0.75, "#d97706"
        else:
            tier, radius, weight, color = "GREEN", 350, 0.45, "#16a34a"

        newest_ts = max(x["ts"] for x in c["events"])
        zones.append({
            "lat": round(c["lat"], 6),
            "lon": round(c["lon"], 6),
            "count": n,
            "tier": tier,
            "radius_m": radius,
            "weight": weight,
            "color": color,
            "last_sos_utc": newest_ts.isoformat(),
        })
    return zones