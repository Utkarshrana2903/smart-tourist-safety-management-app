import json
import math
import numpy as np
import pandas as pd

from config import ARTIFACTS_DIR, CENTER_LAT, OFFLINE_PACK_PATH

DATASET_PATH = ARTIFACTS_DIR / "segment_dataset.csv"
RNG = np.random.default_rng(42)

# Maps OSM highway tags to baseline structural risk (0 = major road, 1 = isolated path)
HIGHWAY_RISK = {
    "primary": 0.12,
    "primary_link": 0.15,
    "secondary": 0.15,
    "secondary_link": 0.18,
    "trunk": 0.15,
    "trunk_link": 0.18,
    "tertiary": 0.28,
    "tertiary_link": 0.30,
    "residential": 0.38,
    "living_street": 0.35,
    "unclassified": 0.55,
    "service": 0.62,
    "pedestrian": 0.45,
    "footway": 0.72,
    "path": 0.85,
    "track": 0.88,
    "steps": 0.78,
}


def approx_dist_m(lat1, lon1, lat2, lon2):
    """Fast equirectangular distance in meters (accurate within <0.5% over 4 km)."""
    cos_lat = math.cos(math.radians(CENTER_LAT))
    dy = (lat1 - lat2) * 111_320.0
    dx = (lon1 - lon2) * 111_320.0 * cos_lat
    return np.hypot(dx, dy)


def generate_dataset():
    with open(OFFLINE_PACK_PATH, "r", encoding="utf-8") as f:
        pack = json.load(f)

    nodes = np.array(pack["nodes"], dtype=np.float64)  # shape (N, 2) -> [lat, lon]
    edges = pack["edges"]
    pois = pack["pois"]

    poi_lats = np.array([p["lat"] for p in pois], dtype=np.float64)
    poi_lons = np.array([p["lon"] for p in pois], dtype=np.float64)

    # Precompute midpoint and static features for every edge
    u_idx = np.array([e["u"] for e in edges])
    v_idx = np.array([e["v"] for e in edges])
    mid_lats = 0.5 * (nodes[u_idx, 0] + nodes[v_idx, 0])
    mid_lons = 0.5 * (nodes[u_idx, 1] + nodes[v_idx, 1])

    road_risk = np.array([HIGHWAY_RISK.get(e["hw"], 0.55) for e in edges], dtype=np.float64)
    lit_vals = np.array([e["lit"] for e in edges], dtype=np.int32)
    lit_is_yes = (lit_vals == 1).astype(np.float64)
    lit_is_unknown = (lit_vals == -1).astype(np.float64)

    # Distance from each edge midpoint to the nearest safe POI (in meters)
    dists_to_pois = approx_dist_m(
        mid_lats[:, None], mid_lons[:, None], poi_lats[None, :], poi_lons[None, :]
    )
    nearest_poi_m = dists_to_pois.min(axis=1)

    # Simulate 12 realistic offline scenarios (day/night, fresh/stale cache, hazard clusters)
    rows = []
    n_edges = len(edges)
    sample_per_scenario = min(2500, n_edges)

    for scenario_id in range(12):
        is_night = scenario_id % 2  # 6 daytime, 6 nighttime scenarios
        data_age_hours = float(RNG.choice([0.5, 2.0, 6.0, 14.0, 24.0, 48.0]))

        # Pick 8 to 15 random real street points as simulated cached hazards / SOS clusters
        n_hazards = int(RNG.integers(8, 16))
        haz_idx = RNG.choice(n_edges, size=n_hazards, replace=False)
        haz_lats = mid_lats[haz_idx]
        haz_lons = mid_lons[haz_idx]
        # Severity weights: 0.4 = LOW, 0.7 = MEDIUM, 1.0 = HIGH/SOS
        haz_weights = RNG.choice([0.4, 0.7, 1.0], size=n_hazards, p=[0.25, 0.40, 0.35])

        # Sample edges for this scenario
        sel = RNG.choice(n_edges, size=sample_per_scenario, replace=False)
        sel_lats = mid_lats[sel]
        sel_lons = mid_lons[sel]

        # Inverse-distance hazard exposure (peaks near 0m, decays smoothly past 250m)
        d_haz = approx_dist_m(
            sel_lats[:, None], sel_lons[:, None], haz_lats[None, :], haz_lons[None, :]
        )
        exposure_matrix = haz_weights[None, :] * np.exp(-d_haz / 180.0)
        hazard_exposure = np.clip(exposure_matrix.sum(axis=1), 0.0, 1.5)

        poi_norm = np.clip(nearest_poi_m[sel] / 1500.0, 0.0, 1.0)
        age_norm = np.clip(data_age_hours / 48.0, 0.0, 1.0)
        r_risk = road_risk[sel]
        l_yes = lit_is_yes[sel]
        l_unk = lit_is_unknown[sel]

        # Domain rubric with non-linear interactions (e.g., night + unlit alley + hazard)
        # Caution score: 0 (lowest caution) to 100 (highest caution)
        base_caution = (
            38.0 * np.minimum(hazard_exposure, 1.0)
            + 16.0 * r_risk
            + 14.0 * poi_norm
            + 10.0 * age_norm
            + 6.0 * l_unk
        )
        night_interaction = is_night * (
            18.0 * r_risk * (1.0 - l_yes)
            + 10.0 * np.minimum(hazard_exposure, 1.0)
            + 6.0 * l_unk
        )
        noise = RNG.normal(0.0, 2.5, size=sample_per_scenario)
        caution_score = np.clip(base_caution + night_interaction + noise, 0.0, 100.0)

        for i in range(sample_per_scenario):
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "split": "train" if sel_lats[i] >= CENTER_LAT else "test",
                    "hazard_exposure": round(float(hazard_exposure[i]), 4),
                    "nearest_poi_m": round(float(nearest_poi_m[sel[i]]), 1),
                    "road_risk": round(float(r_risk[i]), 3),
                    "lit_is_yes": int(l_yes[i]),
                    "lit_is_unknown": int(l_unk[i]),
                    "is_night": int(is_night),
                    "data_age_hours": data_age_hours,
                    "caution_score": round(float(caution_score[i]), 2),
                }
            )

    df = pd.DataFrame(rows)
    df.to_csv(DATASET_PATH, index=False)

    train_n = (df["split"] == "train").sum()
    test_n = (df["split"] == "test").sum()
    print(f"Saved {DATASET_PATH.name}: {len(df)} rows (train={train_n}, test={test_n})")
    print(df.head(3).to_string(index=False))


if __name__ == "__main__":
    generate_dataset()