import heapq
import json
import math
from collections import defaultdict

from config import CENTER_LAT, CENTER_LON, MODEL_ARTIFACT_PATH, OFFLINE_PACK_PATH

HIGHWAY_RISK = {
    "primary": 0.12, "primary_link": 0.15, "secondary": 0.15, "secondary_link": 0.18,
    "trunk": 0.15, "trunk_link": 0.18, "tertiary": 0.28, "tertiary_link": 0.30,
    "residential": 0.38, "living_street": 0.35, "unclassified": 0.55, "service": 0.62,
    "pedestrian": 0.45, "footway": 0.72, "path": 0.85, "track": 0.88, "steps": 0.78,
}


def dist_m(lat1, lon1, lat2, lon2):
    cos_lat = math.cos(math.radians(CENTER_LAT))
    return math.hypot((lon1 - lon2) * 111_320.0 * cos_lat, (lat1 - lat2) * 111_320.0)


def bearing_deg(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def score_edge_from_json(artifact, features):
    score = artifact["init_score"]
    lr = artifact["learning_rate"]
    for tree in artifact["trees"]:
        node = tree
        while "v" not in node:
            node = node["l"] if features[node["f"]] <= node["t"] else node["r"]
        score += lr * node["v"]
    return max(0.0, min(100.0, score))


def tier_label(score, thresholds):
    if score <= thresholds["lower_caution_max"]:
        return "Lower Caution"
    if score <= thresholds["uncertain_max"]:
        return "Uncertain"
    return "Higher Caution"


def spoken_poi_name(poi):
    if poi["name"].startswith("Unnamed "):
        return f"the nearest {poi['type'].replace('_', ' ')}"
    return poi["name"]


def edge_features(edge, nodes, pois, hazards, is_night, data_age_hours):
    u_lat, u_lon = nodes[edge["u"]]
    v_lat, v_lon = nodes[edge["v"]]
    mlat, mlon = 0.5 * (u_lat + v_lat), 0.5 * (u_lon + v_lon)

    hazard_exp = 0.0
    min_haz_dist = 9999.0
    for h in hazards:
        d = dist_m(mlat, mlon, h["lat"], h["lon"])
        min_haz_dist = min(min_haz_dist, d)
        hazard_exp += h["weight"] * math.exp(-d / 180.0)
    hazard_exp = min(hazard_exp, 1.5)

    nearest_poi = min(dist_m(mlat, mlon, p["lat"], p["lon"]) for p in pois)
    road_risk = HIGHWAY_RISK.get(edge["hw"], 0.55)
    lit_yes = 1.0 if edge["lit"] == 1 else 0.0
    lit_unk = 1.0 if edge["lit"] == -1 else 0.0

    feats = [hazard_exp, nearest_poi, road_risk, lit_yes, lit_unk, float(is_night), float(data_age_hours)]
    return feats, min_haz_dist


def astar_route(adj, nodes, start, goal, edge_cost_fn):
    g_lat, g_lon = nodes[goal]
    pq = [(0.0, 0.0, start)]
    came_from = {}
    best_g = {start: 0.0}

    while pq:
        _, g_cost, curr = heapq.heappop(pq)
        if curr == goal:
            path_edges = []
            while curr in came_from:
                prev, edge = came_from[curr]
                path_edges.append(edge)
                curr = prev
            return list(reversed(path_edges))
        if g_cost > best_g.get(curr, float("inf")):
            continue

        for edge in adj[curr]:
            nxt = edge["v"]
            step = edge_cost_fn(edge)
            cand_g = g_cost + step
            if cand_g < best_g.get(nxt, float("inf")):
                best_g[nxt] = cand_g
                came_from[nxt] = (curr, edge)
                n_lat, n_lon = nodes[nxt]
                h = dist_m(n_lat, n_lon, g_lat, g_lon)
                heapq.heappush(pq, (cand_g + h, cand_g, nxt))
    return []


def summarize_route(label, poi, path_edges, nodes, pois, hazards, model, is_night, data_age_hours):
    total_len = sum(e["len"] for e in path_edges)
    weighted_caution = 0.0
    max_caution = 0.0
    min_haz_m = 9999.0
    unlit_len = 0.0

    for e in path_edges:
        feats, h_dist = edge_features(e, nodes, pois, hazards, is_night, data_age_hours)
        c = score_edge_from_json(model, feats)
        weighted_caution += c * e["len"]
        max_caution = max(max_caution, c)
        min_haz_m = min(min_haz_m, h_dist)
        if e["lit"] != 1:
            unlit_len += e["len"]

    avg_caution = weighted_caution / max(total_len, 1.0)
    # Combined rank score balances average caution + worst-segment peak caution
    rank_score = 0.65 * avg_caution + 0.35 * max_caution

    reasons = []
    if min_haz_m < 180:
        reasons.append(f"passes {int(min_haz_m)}m from a cached hazard")
    else:
        reasons.append("avoids cached hazards")
    if is_night and (unlit_len / max(total_len, 1.0)) > 0.6:
        reasons.append("mostly unverified street lighting at night")
    if data_age_hours >= 6:
        reasons.append(f"hazard cache is {data_age_hours:g} hours old")

    return {
        "label": label,
        "poi": poi,
        "edges": path_edges,
        "length_m": round(total_len),
        "avg_caution": round(avg_caution, 1),
        "peak_caution": round(max_caution, 1),
        "rank_score": round(rank_score, 1),
        "tier": tier_label(avg_caution, model["tier_thresholds"]),
        "reasons": reasons,
    }


def build_voice_script(route_info, nodes):
    edges = route_info["edges"]
    dest_name = spoken_poi_name(route_info["poi"])
    if not edges:
        return [f"No offline walking route found to {dest_name}."]

    steps = [
        f"Offline guidance active. Leading you {route_info['length_m']} meters to {dest_name}. "
        f"Caution level is {route_info['tier']} because this route {', '.join(route_info['reasons'])}. "
        f"Note: no live dispatch offline, and place hours are unverified."
    ]

    accum_dist = 0.0
    prev_bearing = None
    curr_road = edges[0]["name"]

    for e in edges:
        u_lat, u_lon = nodes[e["u"]]
        v_lat, v_lon = nodes[e["v"]]
        b = bearing_deg(u_lat, u_lon, v_lat, v_lon)
        next_road = e["name"]

        if prev_bearing is not None:
            delta = (b - prev_bearing + 540.0) % 360.0 - 180.0
            same_road = bool(curr_road and next_road and curr_road == next_road)
            # Require a sharper angle (65 deg) to announce a turn if staying on the same named road
            turn_thresh = 65.0 if same_road else 42.0

            if abs(delta) >= turn_thresh and accum_dist >= 25.0:
                turn = "right" if delta > 0 else "left"
                rounded_m = int(round(accum_dist / 10) * 10)
                walk_part = f"Walk {rounded_m} meters on {curr_road}" if curr_road else f"Walk {rounded_m} meters"
                if next_road and not same_road:
                    steps.append(f"{walk_part}, then turn {turn} onto {next_road}.")
                else:
                    steps.append(f"{walk_part}, then turn {turn}.")
                accum_dist = 0.0
                curr_road = next_road or curr_road

        accum_dist += e["len"]
        prev_bearing = b

    if accum_dist > 0:
        rounded_m = int(round(accum_dist / 10) * 10)
        steps.append(f"Continue {rounded_m} meters to arrive at {dest_name}.")
    return steps


def main():
    with open(OFFLINE_PACK_PATH, "r", encoding="utf-8") as f:
        pack = json.load(f)
    with open(MODEL_ARTIFACT_PATH, "r", encoding="utf-8") as f:
        model = json.load(f)

    nodes, edges, pois = pack["nodes"], pack["edges"], pack["pois"]
    adj = defaultdict(list)
    for e in edges:
        adj[e["u"]].append(e)

    start_node = min(range(len(nodes)), key=lambda i: dist_m(CENTER_LAT, CENTER_LON, nodes[i][0], nodes[i][1]))

    # Find nearest POI of each safe category
    nearest_by_cat = {}
    for cat in ["petrol_pump", "police", "hospital", "hotel"]:
        cat_pois = [p for p in pois if p["type"] == cat]
        if cat_pois:
            nearest_by_cat[cat] = min(cat_pois, key=lambda p: dist_m(CENTER_LAT, CENTER_LON, p["lat"], p["lon"]))

    # Simulate a HIGH hazard on the shortest path to the nearest petrol pump at 10:30 PM
    primary_poi = nearest_by_cat["petrol_pump"]
    shortest_edges = astar_route(adj, nodes, start_node, primary_poi["node"], lambda e: e["len"])
    mid_edge = shortest_edges[len(shortest_edges) // 2]
    h_lat = 0.5 * (nodes[mid_edge["u"]][0] + nodes[mid_edge["v"]][0])
    h_lon = 0.5 * (nodes[mid_edge["u"]][1] + nodes[mid_edge["v"]][1])
    simulated_hazards = [{"lat": h_lat, "lon": h_lon, "weight": 1.0, "severity": "HIGH"}]
    is_night = 1
    data_age_hours = 6.0

    # Stronger ML-driven cost function so A* actively avoids high-caution segments
    caution_cache = {}
    def ml_edge_cost(e):
        key = (e["u"], e["v"])
        if key not in caution_cache:
            feats, _ = edge_features(e, nodes, pois, simulated_hazards, is_night, data_age_hours)
            caution_cache[key] = score_edge_from_json(model, feats)
        c = caution_cache[key]
        penalty = 1.0 + 18.0 * ((c / 100.0) ** 3)
        if c >= 55.0:
            penalty += 12.0  # Strong deterrent against walking straight into a HIGH hazard zone
        return e["len"] * penalty

    # 1. Compare shortest vs ML-detour to the primary POI
    ml_primary_edges = astar_route(adj, nodes, start_node, primary_poi["node"], ml_edge_cost)
    candidates = [
        summarize_route("Shortest (Petrol Pump)", primary_poi, shortest_edges, nodes, pois, simulated_hazards, model, is_night, data_age_hours),
        summarize_route("ML Detour (Petrol Pump)", primary_poi, ml_primary_edges, nodes, pois, simulated_hazards, model, is_night, data_age_hours),
    ]

    # 2. Also evaluate ML-guided routes to other nearest safe-haven categories
    for cat in ["police", "hotel", "hospital"]:
        if cat in nearest_by_cat:
            alt_poi = nearest_by_cat[cat]
            alt_edges = astar_route(adj, nodes, start_node, alt_poi["node"], ml_edge_cost)
            if alt_edges:
                candidates.append(
                    summarize_route(f"ML Route ({cat.title()})", alt_poi, alt_edges, nodes, pois, simulated_hazards, model, is_night, data_age_hours)
                )

    ranked = sorted(candidates, key=lambda r: (r["rank_score"], r["length_m"]))
    print("\n--- Offline Safe-Haven Route Ranking (10:30 PM, 6h cache) ---")
    for rank, r in enumerate(ranked, 1):
        print(
            f"  #{rank} {r['label']:<25} | {r['length_m']:>4}m | "
            f"Avg: {r['avg_caution']:>4.1f} | Peak: {r['peak_caution']:>4.1f} | {r['tier']}"
        )
        print(f"     Target: {r['poi']['name']} | Factors: {', '.join(r['reasons'])}")

    print("\n--- Recommended Offline Voice Script (Rank #1) ---")
    for idx, line in enumerate(build_voice_script(ranked[0], nodes), 1):
        print(f"  [{idx}] {line}")


if __name__ == "__main__":
    main()