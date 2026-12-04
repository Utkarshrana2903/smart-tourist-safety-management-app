import heapq
from collections import defaultdict
from engine.caution_scorer import CautionScorer
from engine.geo_utils import compass_dir, dist_m
from engine.voice_guide import build_voice_script


def build_adjacency(edges: list[dict]) -> dict[int, list[dict]]:
    adj = defaultdict(list)
    for e in edges:
        adj[e["u"]].append(e)
    return adj


def astar(adj: dict[int, list[dict]], nodes: list[list[float]], start: int, goal: int, cost_fn) -> list[dict]:
    if start == goal:
        return []
    glat, glon = nodes[goal]
    pq = [(0.0, 0.0, start)]
    best_g = {start: 0.0}
    came_from = {}

    while pq:
        _, g, curr = heapq.heappop(pq)
        if curr == goal:
            path = []
            while curr in came_from:
                prev, e = came_from[curr]
                path.append(e)
                curr = prev
            return list(reversed(path))
        if g > best_g.get(curr, float("inf")):
            continue
        for e in adj[curr]:
            cand = g + cost_fn(e)
            if cand < best_g.get(e["v"], float("inf")):
                best_g[e["v"]] = cand
                came_from[e["v"]] = (curr, e)
                h = dist_m(nodes[e["v"]][0], nodes[e["v"]][1], glat, glon)
                heapq.heappush(pq, (cand + h, cand, e["v"]))
    return []


def make_edge_cost_fn(
    scorer: CautionScorer,
    nodes: list[list[float]],
    pois: list[dict],
    hazards: list[dict],
    is_night: int,
    data_age_hours: float,
    mode: str = "balanced",
    shared_caution_cache: dict | None = None,
):
    cache = shared_caution_cache if shared_caution_cache is not None else {}

    def cost_fn(e: dict) -> float:
        k = (e["u"], e["v"])
        if k not in cache:
            feats, _ = scorer.edge_features(e, nodes, pois, hazards, is_night, data_age_hours)
            cache[k] = scorer.score_features(feats)
        c = cache[k]
        if mode == "urgent":
            # Urgent mode prioritizes quick arrival, avoiding only severe hotspots
            pen = 1.0 + 1.5 * ((c / 100.0) ** 2) + (2.5 if c >= 62.0 else 0.0)
        else:
            # Balanced mode detours cleanly (~300–1200m) without forcing 5+ km loops
            pen = 1.0 + 7.0 * ((c / 100.0) ** 3) + (4.5 if c >= 58.0 else 0.0)
        return e["len"] * pen

    return cost_fn


def summarize_route(
    label: str,
    poi: dict,
    path: list[dict],
    user_pos: tuple[float, float],
    nodes: list[list[float]],
    pois: list[dict],
    hazards: list[dict],
    scorer: CautionScorer,
    is_night: int,
    data_age_hours: float,
    mode: str = "balanced",
) -> dict:
    total_m = sum(e["len"] for e in path)
    w_c, max_c, min_h, unlit_m = 0.0, 0.0, 9999.0, 0.0
    for e in path:
        feats, hd = scorer.edge_features(e, nodes, pois, hazards, is_night, data_age_hours)
        c = scorer.score_features(feats)
        w_c += c * e["len"]
        max_c = max(max_c, c)
        min_h = min(min_h, hd)
        if e["lit"] != 1:
            unlit_m += e["len"]

    avg_c = w_c / max(total_m, 1.0)
    eta_min = max(1, round(total_m / 80.0))

    # Uncapped distance scaling so 60+ min walks never outrank nearby safe havens
    if mode == "urgent":
        composite = 0.25 * avg_c + 0.20 * max_c + 0.55 * (total_m / 25.0)
    else:
        composite = 0.45 * avg_c + 0.25 * max_c + 0.30 * (total_m / 35.0)

    reasons = []
    if min_h < 180:
        reasons.append(f"passes {round(min_h)}m from a cached hazard")
    else:
        reasons.append("avoids cached hazards")
    if is_night and (unlit_m / max(total_m, 1.0)) > 0.6:
        reasons.append("mostly unverified street lighting at night")
    if data_age_hours >= 6:
        reasons.append(f"hazard cache is {data_age_hours:g} hours old")

    return {
        "label": label,
        "poi": poi,
        "edges": path,
        "length_m": round(total_m),
        "eta_min": eta_min,
        "direction": compass_dir(user_pos[0], user_pos[1], poi["lat"], poi["lon"]),
        "avg_caution": round(avg_c, 1),
        "peak_caution": round(max_c, 1),
        "min_haz_m": round(min_h),
        "composite": round(composite, 1),
        "tier": scorer.tier_label(avg_c),
        "reasons": reasons,
    }


def _edges_to_coords(path: list[dict], nodes: list[list[float]]) -> list[list[float]]:
    if not path:
        return []
    return [nodes[path[0]["u"]]] + [nodes[e["v"]] for e in path]


def _pack_mode(summary: dict, edges: list[dict], nodes: list[list[float]]) -> dict:
    return {
        "coords": _edges_to_coords(edges, nodes),
        "length_m": summary["length_m"],
        "eta_min": summary["eta_min"],
        "direction": summary["direction"],
        "avg_caution": summary["avg_caution"],
        "peak_caution": summary["peak_caution"],
        "min_haz_m": summary["min_haz_m"],
        "composite": summary["composite"],
        "tier": summary["tier"],
        "reasons": summary["reasons"],
        "voice_steps": build_voice_script(summary, nodes),
    }


def route_to_all_pois(
    start_node: int,
    user_pos: tuple[float, float],
    adj: dict[int, list[dict]],
    nodes: list[list[float]],
    pois: list[dict],
    hazards: list[dict],
    scorer: CautionScorer,
    is_night: int,
    data_age_hours: float,
) -> list[dict]:
    """Computes Shortest, Balanced Safe, and Urgent Nearest routes for every POI."""
    caution_cache = {}
    bal_cost = make_edge_cost_fn(scorer, nodes, pois, hazards, is_night, data_age_hours, "balanced", caution_cache)
    urg_cost = make_edge_cost_fn(scorer, nodes, pois, hazards, is_night, data_age_hours, "urgent", caution_cache)

    results = []
    for poi in pois:
        short_edges = astar(adj, nodes, start_node, poi["node"], lambda e: e["len"])
        bal_edges = astar(adj, nodes, start_node, poi["node"], bal_cost)
        urg_edges = astar(adj, nodes, start_node, poi["node"], urg_cost)

        short_sum = summarize_route("Shortest", poi, short_edges, user_pos, nodes, pois, hazards, scorer, is_night, data_age_hours, "balanced")
        bal_sum = summarize_route("Balanced Safe", poi, bal_edges, user_pos, nodes, pois, hazards, scorer, is_night, data_age_hours, "balanced")
        urg_sum = summarize_route("Urgent Nearest", poi, urg_edges, user_pos, nodes, pois, hazards, scorer, is_night, data_age_hours, "urgent")

        results.append({
            "name": poi["name"],
            "type": poi["type"],
            "lat": poi["lat"],
            "lon": poi["lon"],
            "phone": poi.get("phone", ""),
            "hours": poi.get("hours", ""),
            "shortest_coords": _edges_to_coords(short_edges, nodes),
            "shortest_length_m": short_sum["length_m"],
            "shortest_peak_caution": short_sum["peak_caution"],
            "balanced": _pack_mode(bal_sum, bal_edges, nodes),
            "urgent": _pack_mode(urg_sum, urg_edges, nodes),
        })

    # Rank best nearby safe havens first
    results.sort(key=lambda r: r["balanced"]["composite"])
    for idx, r in enumerate(results):
        r["id"] = idx
    return results