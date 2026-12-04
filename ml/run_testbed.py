import json
import time
from datetime import datetime, timedelta, timezone

from config import ARTIFACTS_DIR, CENTER_LAT, CENTER_LON, MODEL_ARTIFACT_PATH, OFFLINE_PACK_PATH
from engine.caution_scorer import CautionScorer
from engine.geo_utils import dist_m, snap_to_nearest_node
from engine.risk_zones import build_rolling_risk_zones
from engine.router import astar, build_adjacency, route_to_all_pois
from engine.visualizer import render_debug_map

DEBUG_MAP_PATH = ARTIFACTS_DIR / "abesit_offline_debug.html"


def main():
    with open(OFFLINE_PACK_PATH, "r", encoding="utf-8") as f:
        pack = json.load(f)

    nodes, edges, pois = pack["nodes"], pack["edges"], pack["pois"]
    adj = build_adjacency(edges)
    scorer = CautionScorer(MODEL_ARTIFACT_PATH)
    now = datetime.now(timezone.utc)
    user_pos = (CENTER_LAT, CENTER_LON)
    start_node = snap_to_nearest_node(CENTER_LAT, CENTER_LON, nodes)

    # Simulate an active RED SOS cluster on NH-24 + a local "Avoid Ahead" pin
    petrol_poi = min([p for p in pois if p["type"] == "petrol_pump"], key=lambda p: dist_m(CENTER_LAT, CENTER_LON, p["lat"], p["lon"]))
    shortest_sample = astar(adj, nodes, start_node, petrol_poi["node"], lambda e: e["len"])
    mid_e = shortest_sample[len(shortest_sample) // 2]
    h_lat = 0.5 * (nodes[mid_e["u"]][0] + nodes[mid_e["v"]][0])
    h_lon = 0.5 * (nodes[mid_e["u"]][1] + nodes[mid_e["v"]][1])

    sos_events = [{"lat": h_lat + i * 0.0001, "lon": h_lon, "ts": now - timedelta(hours=2)} for i in range(5)]
    zones = build_rolling_risk_zones(sos_events, now)
    avoid_pin = {"lat": h_lat + 0.0012, "lon": h_lon - 0.0008, "weight": 1.0, "label": "User 'Avoid Ahead' Pin"}
    all_hazards = [{"lat": z["lat"], "lon": z["lon"], "weight": z["weight"]} for z in zones] + [avoid_pin]

    t0 = time.perf_counter()
    poi_routes = route_to_all_pois(
        start_node=start_node,
        user_pos=user_pos,
        adj=adj,
        nodes=nodes,
        pois=pois,
        hazards=all_hazards,
        scorer=scorer,
        is_night=1,
        data_age_hours=6.0,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    print(f"Computed Shortest + ML Safe routes for all {len(poi_routes)} POIs in {elapsed_ms:.0f} ms.")
    render_debug_map(
        output_path=DEBUG_MAP_PATH,
        center=[CENTER_LAT, CENTER_LON],
        radius_m=pack["meta"]["radius_m"],
        risk_zones=zones,
        avoid_pin=avoid_pin,
        poi_routes=poi_routes,
    )
    print(f"Open interactive map -> {DEBUG_MAP_PATH}")


if __name__ == "__main__":
    main()