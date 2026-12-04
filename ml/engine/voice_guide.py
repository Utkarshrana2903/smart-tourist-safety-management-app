from engine.geo_utils import bearing_deg


def spoken_poi_name(poi: dict) -> str:
    if poi["name"].startswith("Unnamed "):
        return f"the nearest {poi['type'].replace('_', ' ')}"
    return poi["name"]


def build_voice_script(route_info: dict, nodes: list[list[float]]) -> list[str]:
    edges = route_info["edges"]
    dest_name = spoken_poi_name(route_info["poi"])
    if not edges:
        return [f"No offline walking route found to {dest_name}."]

    # Punchy 2-sentence intro instead of a long paragraph
    primary_reason = route_info["reasons"][0] if route_info["reasons"] else "uses cached roads"
    steps = [
        f"Offline mode. Guiding you {route_info['length_m']} meters ({route_info['eta_min']} minutes) "
        f"{route_info['direction']} to {dest_name}. "
        f"{route_info['tier']}, {primary_reason}; no live dispatch offline."
    ]

    accum_dist = 0.0
    prev_bearing = None
    curr_road = edges[0]["name"]

    for e in edges:
        b = bearing_deg(nodes[e["u"]][0], nodes[e["u"]][1], nodes[e["v"]][0], nodes[e["v"]][1])
        next_road = e["name"]

        if prev_bearing is not None:
            delta = (b - prev_bearing + 540.0) % 360.0 - 180.0
            same_road = bool(curr_road and next_road and curr_road == next_road)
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