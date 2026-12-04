import json
import time
from datetime import datetime, timedelta, timezone
import numpy as np

from config import CENTER_LAT, CENTER_LON, MODEL_ARTIFACT_PATH, OFFLINE_PACK_PATH
from engine.bubble_manager import check_sliding_bubble
from engine.caution_scorer import CautionScorer
from engine.geo_utils import dist_m, snap_to_nearest_node
from engine.risk_zones import build_rolling_risk_zones
from engine.router import astar, build_adjacency, make_edge_cost_fn, summarize_route
from engine.voice_guide import build_voice_script


def run_stress_tests():
    with open(OFFLINE_PACK_PATH, "r", encoding="utf-8") as f:
        pack = json.load(f)

    nodes, edges, pois = pack["nodes"], pack["edges"], pack["pois"]
    adj = build_adjacency(edges)
    scorer = CautionScorer(MODEL_ARTIFACT_PATH)
    now = datetime.now(timezone.utc)
    rng = np.random.default_rng(42)

    print("=== TEST 1: Routing Latency across 50 Random ABESIT Trips ===")
    cost_fn = make_edge_cost_fn(scorer, nodes, pois, [], is_night=1, data_age_hours=2.0, mode="balanced")
    latencies_ms = []
    valid_routes = 0
    for _ in range(50):
        s_node = int(rng.integers(0, len(nodes)))
        target_poi = pois[int(rng.integers(0, len(pois)))]
        t0 = time.perf_counter()
        path = astar(adj, nodes, s_node, target_poi["node"], cost_fn)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(dt_ms)
        if path:
            valid_routes += 1

    print(
        f"  Valid paths: {valid_routes}/50 | Mean: {np.mean(latencies_ms):.1f} ms | "
        f"P95: {np.percentile(latencies_ms, 95):.1f} ms | Max: {np.max(latencies_ms):.1f} ms"
    )
    assert valid_routes == 50, "Disconnected graph component found!"
    assert np.percentile(latencies_ms, 95) < 500.0, "Routing too slow!"

    print("\n=== TEST 2: Day vs. Night & Cache Staleness Progression ===")
    start_node = snap_to_nearest_node(CENTER_LAT, CENTER_LON, nodes)
    hospital = min([p for p in pois if p["type"] == "hospital"], key=lambda p: dist_m(CENTER_LAT, CENTER_LON, p["lat"], p["lon"]))
    for is_night, age_h, label in [
        (0, 1.0, "Daytime + Fresh (1h)"),
        (1, 1.0, "Nighttime + Fresh (1h)"),
        (1, 36.0, "Nighttime + Stale (36h)"),
    ]:
        cf = make_edge_cost_fn(scorer, nodes, pois, [], is_night=is_night, data_age_hours=age_h, mode="balanced")
        pth = astar(adj, nodes, start_node, hospital["node"], cf)
        summary = summarize_route(label, hospital, pth, (CENTER_LAT, CENTER_LON), nodes, pois, [], scorer, is_night, age_h)
        voice_intro = build_voice_script(summary, nodes)[0]
        print(f"  {label:<24} -> Avg Caution: {summary['avg_caution']:>4.1f} ({summary['tier']})")
        if age_h >= 6:
            assert "hours old" in voice_intro, "Stale cache warning missing from voice script!"

    print("\n=== TEST 3: Rolling Risk-Zone Thresholds & 24h Decay ===")
    events = [
        {"lat": 28.6340, "lon": 77.4480, "ts": now - timedelta(hours=1)},  # Cluster A: 1 SOS -> GREEN
        *[{"lat": 28.6380, "lon": 77.4520, "ts": now - timedelta(hours=3)} for _ in range(3)],  # Cluster B: 3 SOS -> YELLOW
        *[{"lat": 28.6300, "lon": 77.4440, "ts": now - timedelta(hours=5)} for _ in range(5)],  # Cluster C: 5 SOS -> RED
        {"lat": 28.6410, "lon": 77.4410, "ts": now - timedelta(hours=25)},  # Expired (>24h)
    ]
    zones = build_rolling_risk_zones(events, now)
    tiers = sorted((z["tier"], z["radius_m"], z["count"]) for z in zones)
    print(f"  Active zones: {tiers}")
    assert tiers == [("GREEN", 350, 1), ("RED", 150, 5), ("YELLOW", 250, 3)]

    print("\n=== TEST 4: Graceful Fallback When Model Artifact Is Missing ===")
    fallback_scorer = CautionScorer(model_path=None)
    assert fallback_scorer.using_fallback is True
    fb_score = fallback_scorer.score_features([0.8, 400.0, 0.72, 0.0, 1.0, 1.0, 12.0])
    print(f"  Fallback deterministic score: {fb_score:.1f}/100 ({fallback_scorer.tier_label(fb_score)})")
    assert 0.0 <= fb_score <= 100.0

    print("\n=== TEST 5: Sliding Bubble Boundaries ===")
    b_ok = check_sliding_bubble(CENTER_LAT, CENTER_LON, [CENTER_LAT, CENTER_LON], 4000)
    b_ref = check_sliding_bubble(CENTER_LAT + 0.025, CENTER_LON, [CENTER_LAT, CENTER_LON], 4000)
    b_oob = check_sliding_bubble(CENTER_LAT + 0.040, CENTER_LON, [CENTER_LAT, CENTER_LON], 4000)
    assert (b_ok["status"], b_ref["status"], b_oob["status"]) == ("INSIDE_BUBBLE", "REFRESH_TRIGGERED", "OUT_OF_BOUNDS")
    print("  Boundary states verified: INSIDE_BUBBLE -> REFRESH_TRIGGERED -> OUT_OF_BOUNDS")

    print("\nALL STRESS TESTS PASSED!")


if __name__ == "__main__":
    run_stress_tests()