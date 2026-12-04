import json
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import CENTER_LAT, CENTER_LON, MODEL_ARTIFACT_PATH, OFFLINE_PACK_PATH
from engine.bubble_manager import check_sliding_bubble
from engine.caution_scorer import CautionScorer
from engine.geo_utils import dist_m, snap_to_nearest_node
from engine.location_card import build_where_am_i_card, get_emergency_fallback_card
from engine.risk_zones import build_rolling_risk_zones
from engine.router import astar, build_adjacency, make_edge_cost_fn, summarize_route
from engine.voice_guide import build_voice_script

HOST = "127.0.0.1"
PORT = 8765
HTML_PATH = Path(__file__).parent / "playground.html"

with open(OFFLINE_PACK_PATH, "r", encoding="utf-8") as f:
    PACK = json.load(f)

NODES, EDGES, POIS = PACK["nodes"], PACK["edges"], PACK["pois"]
ADJ = build_adjacency(EDGES)
ML_SCORER = CautionScorer(MODEL_ARTIFACT_PATH)
FALLBACK_SCORER = CautionScorer(model_path=None)

# Default active RED SOS cluster on NH-24 near ABESIT
_init_start = snap_to_nearest_node(CENTER_LAT, CENTER_LON, NODES)
_petrol = min([p for p in POIS if p["type"] == "petrol_pump"], key=lambda p: dist_m(CENTER_LAT, CENTER_LON, p["lat"], p["lon"]))
_sample_path = astar(ADJ, NODES, _init_start, _petrol["node"], lambda e: e["len"])
_mid_e = _sample_path[len(_sample_path) // 2]
_h_lat = 0.5 * (NODES[_mid_e["u"]][0] + NODES[_mid_e["v"]][0])
_h_lon = 0.5 * (NODES[_mid_e["u"]][1] + NODES[_mid_e["v"]][1])
_now_init = datetime.now(timezone.utc)
DEFAULT_ZONES = build_rolling_risk_zones(
    [{"lat": _h_lat + i * 0.0001, "lon": _h_lon, "ts": _now_init - timedelta(hours=2)} for i in range(5)],
    _now_init,
)
DEFAULT_SIGNAL_PT = [round(CENTER_LAT + 0.007, 6), round(CENTER_LON - 0.006, 6)]


def _edges_to_coords(path: list[dict]) -> list[list[float]]:
    if not path:
        return []
    return [NODES[path[0]["u"]]] + [NODES[e["v"]] for e in path]


def _segment_heatmap_and_breakdown(
    path: list[dict], hazards: list[dict], scorer: CautionScorer, is_night: int, data_age: float
) -> tuple[list[dict], dict, float]:
    """Builds per-segment caution colors, 4-factor breakdown bars, and rule-baseline avg."""
    segments = []
    total_len = 0.0
    w_haz, w_road, w_unlit, w_base = 0.0, 0.0, 0.0, 0.0

    for e in path:
        feats, _ = scorer.edge_features(e, NODES, POIS, hazards, is_night, data_age)
        c = scorer.score_features(feats)
        base_c = FALLBACK_SCORER.score_features(feats)
        ln = e["len"]

        total_len += ln
        w_haz += min(feats[0], 1.0) * 100.0 * ln
        w_road += min(100.0, (feats[2] * 70.0) + (30.0 * is_night * feats[2])) * ln
        w_unlit += (0.0 if feats[3] == 1.0 else (100.0 if is_night else 45.0)) * ln
        w_base += base_c * ln

        segments.append({
            "coords": [NODES[e["u"]], NODES[e["v"]]],
            "caution": round(c, 1),
            "tier": scorer.tier_label(c),
        })

    denom = max(total_len, 1.0)
    breakdown = {
        "hazard_risk": round(w_haz / denom),
        "road_night_risk": round(w_road / denom),
        "lighting_gap": round(w_unlit / denom),
        "cache_staleness": round(min(100.0, (data_age / 48.0) * 100.0)),
    }
    return segments, breakdown, round(w_base / denom, 1)


def evaluate_state(payload: dict) -> dict:
    t0 = time.perf_counter()
    now = datetime.now(timezone.utc)

    user_lat = float(payload.get("user_lat", CENTER_LAT))
    user_lon = float(payload.get("user_lon", CENTER_LON))
    signal_lat = float(payload.get("signal_lat", DEFAULT_SIGNAL_PT[0]))
    signal_lon = float(payload.get("signal_lon", DEFAULT_SIGNAL_PT[1]))
    is_night = 1 if payload.get("is_night", True) else 0
    data_age = float(payload.get("data_age_hours", 6.0))
    mode = payload.get("mode", "balanced")
    use_fallback = bool(payload.get("use_fallback", False))
    gps_state = payload.get("gps_state", "live")  # "live" | "cached" | "none"
    selected_poi_idx = int(payload.get("selected_poi_idx", 0))
    avoid_pins = payload.get("avoid_pins", [])

    scorer = FALLBACK_SCORER if use_fallback else ML_SCORER
    bubble = check_sliding_bubble(user_lat, user_lon, PACK["meta"]["center"], PACK["meta"]["radius_m"])
    emergency_card = get_emergency_fallback_card()

    if gps_state == "none" or bubble["status"] == "OUT_OF_BOUNDS":
        reason = "No usable GNSS/GPS fix available." if gps_state == "none" else "Moved outside the cached 4 km offline map boundary."
        return {
            "degraded": True,
            "degraded_reason": reason,
            "gps_state": gps_state,
            "bubble": bubble,
            "scorer_label": "Deterministic Fallback" if scorer.using_fallback else "ML GBDT (4.8 KB)",
            "emergency_card": emergency_card,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    start_node = snap_to_nearest_node(user_lat, user_lon, NODES)
    where_am_i = build_where_am_i_card(
        user_lat, user_lon, start_node, ADJ, POIS, f"T01-{int(now.timestamp())}", now
    )

    hazards = [{"lat": z["lat"], "lon": z["lon"], "weight": z["weight"]} for z in DEFAULT_ZONES]
    for p in avoid_pins:
        hazards.append({"lat": float(p["lat"]), "lon": float(p["lon"]), "weight": 1.0})

    caution_cache = {}
    cost_fn = make_edge_cost_fn(scorer, NODES, POIS, hazards, is_night, data_age, mode=mode, shared_caution_cache=caution_cache)

    if selected_poi_idx == -1:
        sig_node = snap_to_nearest_node(signal_lat, signal_lon, NODES)
        target_poi = {
            "name": "Last Known Signal Point",
            "type": "signal_point",
            "lat": NODES[sig_node][0],
            "lon": NODES[sig_node][1],
            "node": sig_node,
            "phone": "",
            "hours": "Return here to sync queued SOS",
        }
    else:
        target_poi = POIS[max(0, min(selected_poi_idx, len(POIS) - 1))]

    short_edges = astar(ADJ, NODES, start_node, target_poi["node"], lambda e: e["len"])
    ml_edges = astar(ADJ, NODES, start_node, target_poi["node"], cost_fn)

    short_sum = summarize_route("Shortest", target_poi, short_edges, (user_lat, user_lon), NODES, POIS, hazards, scorer, is_night, data_age, mode)
    ml_sum = summarize_route(mode.title(), target_poi, ml_edges, (user_lat, user_lon), NODES, POIS, hazards, scorer, is_night, data_age, mode)
    voice_steps = build_voice_script(ml_sum, NODES)
    segments, breakdown, baseline_avg = _segment_heatmap_and_breakdown(ml_edges, hazards, scorer, is_night, data_age)

    quick_recs = []
    for cat in ["petrol_pump", "police", "hospital", "hotel"]:
        cat_indices = [i for i, p in enumerate(POIS) if p["type"] == cat]
        if not cat_indices:
            continue
        best_i = min(cat_indices, key=lambda i: dist_m(user_lat, user_lon, POIS[i]["lat"], POIS[i]["lon"]))
        p = POIS[best_i]
        pth = astar(ADJ, NODES, start_node, p["node"], cost_fn)
        if not pth:
            continue
        sm = summarize_route(cat, p, pth, (user_lat, user_lon), NODES, POIS, hazards, scorer, is_night, data_age, mode)
        quick_recs.append({
            "idx": best_i, "name": p["name"], "type": cat,
            "length_m": sm["length_m"], "eta_min": sm["eta_min"],
            "tier": sm["tier"], "avg_caution": sm["avg_caution"], "composite": sm["composite"],
        })
    quick_recs.sort(key=lambda x: x["composite"])

    return {
        "degraded": False,
        "gps_state": gps_state,
        "bubble": bubble,
        "scorer_label": "Deterministic Fallback" if scorer.using_fallback else "ML GBDT (4.8 KB)",
        "where_am_i": where_am_i,
        "emergency_card": emergency_card,
        "quick_recs": quick_recs,
        "selected_poi_idx": selected_poi_idx,
        "route": {
            "name": target_poi["name"],
            "type": target_poi["type"],
            "lat": target_poi["lat"],
            "lon": target_poi["lon"],
            "phone": target_poi.get("phone", ""),
            "hours": target_poi.get("hours", ""),
            "ml_coords": _edges_to_coords(ml_edges),
            "ml_segments": segments,
            "shortest_coords": _edges_to_coords(short_edges),
            "length_m": ml_sum["length_m"],
            "eta_min": ml_sum["eta_min"],
            "direction": ml_sum["direction"],
            "avg_caution": ml_sum["avg_caution"],
            "baseline_avg_caution": baseline_avg,
            "peak_caution": ml_sum["peak_caution"],
            "tier": ml_sum["tier"],
            "reasons": ml_sum["reasons"],
            "breakdown": breakdown,
            "shortest_length_m": short_sum["length_m"],
            "shortest_peak_caution": short_sum["peak_caution"],
            "voice_steps": voice_steps,
        },
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


class PlaygroundHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            html = HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
        elif self.path == "/api/init":
            self._send_json({
                "center": PACK["meta"]["center"],
                "radius_m": PACK["meta"]["radius_m"],
                "trigger_m": 2500,
                "default_signal": DEFAULT_SIGNAL_PT,
                "risk_zones": DEFAULT_ZONES,
                "pois": [
                    {
                        "idx": i, "name": p["name"], "type": p["type"],
                        "lat": p["lat"], "lon": p["lon"],
                        "phone": p.get("phone", ""), "hours": p.get("hours", ""),
                    }
                    for i, p in enumerate(POIS)
                ],
            })
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/evaluate":
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self._send_json(evaluate_state(payload))
        else:
            self.send_error(404)


if __name__ == "__main__":
    url = f"http://{HOST}:{PORT}"
    print(f"MoDoNER Live Offline Playground running at {url}")
    print("Press Ctrl+C to stop.")
    webbrowser.open(url)
    ThreadingHTTPServer((HOST, PORT), PlaygroundHandler).serve_forever()