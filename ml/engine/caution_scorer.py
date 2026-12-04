import json
import math
from pathlib import Path
from engine.geo_utils import HIGHWAY_RISK, dist_m, point_to_segment_dist_m


class CautionScorer:
    def __init__(self, model_path: Path | None = None):
        self.model = None
        self.using_fallback = True
        self.thresholds = {"lower_caution_max": 35.0, "uncertain_max": 60.0}

        if model_path and model_path.exists():
            try:
                with open(model_path, "r", encoding="utf-8") as f:
                    self.model = json.load(f)
                self.thresholds = self.model.get("tier_thresholds", self.thresholds)
                self.using_fallback = False
            except Exception:
                self.using_fallback = True

    def edge_features(
        self,
        edge: dict,
        nodes: list[list[float]],
        pois: list[dict],
        hazards: list[dict],
        is_night: int,
        data_age_hours: float,
    ) -> tuple[list[float], float]:
        u_lat, u_lon = nodes[edge["u"]]
        v_lat, v_lon = nodes[edge["v"]]
        mlat = 0.5 * (u_lat + v_lat)
        mlon = 0.5 * (u_lon + v_lon)

        haz_exp, min_haz = 0.0, 9999.0
        for h in hazards:
            d = point_to_segment_dist_m(h["lat"], h["lon"], u_lat, u_lon, v_lat, v_lon)
            if d < min_haz:
                min_haz = d
            haz_exp += h["weight"] * math.exp(-d / 180.0)

        nearest_poi = min(dist_m(mlat, mlon, p["lat"], p["lon"]) for p in pois) if pois else 1500.0
        feats = [
            min(haz_exp, 1.5),
            nearest_poi,
            HIGHWAY_RISK.get(edge["hw"], 0.55),
            1.0 if edge["lit"] == 1 else 0.0,
            1.0 if edge["lit"] == -1 else 0.0,
            float(is_night),
            float(data_age_hours),
        ]
        return feats, min_haz

    def score_features(self, feats: list[float]) -> float:
        if self.using_fallback or self.model is None:
            haz = min(feats[0], 1.0)
            poi = min(feats[1] / 1500.0, 1.0)
            road = feats[2]
            unlit = 1.0 - feats[3]
            age = min(feats[6] / 48.0, 1.0)
            return max(0.0, min(100.0, 100.0 * (0.35 * haz + 0.25 * poi + 0.20 * road + 0.10 * unlit + 0.10 * age)))

        s = self.model["init_score"]
        lr = self.model["learning_rate"]
        for tree in self.model["trees"]:
            node = tree
            while "v" not in node:
                node = node["l"] if feats[node["f"]] <= node["t"] else node["r"]
            s += lr * node["v"]
        return max(0.0, min(100.0, s))

    def tier_label(self, score: float) -> str:
        if score <= self.thresholds["lower_caution_max"]:
            return "Lower Caution"
        if score <= self.thresholds["uncertain_max"]:
            return "Uncertain"
        return "Higher Caution"