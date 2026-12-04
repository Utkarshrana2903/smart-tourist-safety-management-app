import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import networkx as nx
import osmnx as ox

from config import (
    ARTIFACTS_DIR,
    CENTER_LAT,
    CENTER_LON,
    OFFLINE_PACK_PATH,
    POI_CATEGORY_MAP,
    POI_TAGS,
    RADIUS_METERS,
)
from engine.geo_utils import dist_m


def _first_str(val, default=""):
    if isinstance(val, list):
        return str(val[0]) if val else default
    return str(val) if val is not None else default


def _normalize_lit(val) -> int:
    """1 = lit, 0 = explicitly unlit, -1 = unknown (raises uncertainty)."""
    s = _first_str(val).strip().lower()
    if s in {"yes", "24/7", "automatic", "sunset-sunrise"}:
        return 1
    if s in {"no", "disused"}:
        return 0
    return -1


def extract_offline_pack(
    center_lat: float = CENTER_LAT,
    center_lon: float = CENTER_LON,
    radius_m: int = RADIUS_METERS,
    output_path: Path = OFFLINE_PACK_PATH,
    region_name: str = "ABESIT, Ghaziabad",
):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    center = (center_lat, center_lon)

    print(f"[1/3] Downloading walkable road graph ({radius_m}m around {region_name})...")
    G = ox.graph_from_point(center, dist=radius_m, network_type="walk", simplify=True)

    # Keep only the largest connected component so A* never hits dead islands
    G_undir = G.to_undirected()
    largest_cc = max(nx.connected_components(G_undir), key=len)
    G = G.subgraph(largest_cc).copy()

    # Compact integer node indexing for smaller JSON & faster Dart lookups
    osm_to_idx = {osm_id: idx for idx, osm_id in enumerate(G.nodes())}
    nodes = [
        [round(G.nodes[osm_id]["y"], 6), round(G.nodes[osm_id]["x"], 6)]
        for osm_id in G.nodes()
    ]

    # Deduplicate parallel edges (keep shortest length between any u -> v)
    best_edges = {}
    for u, v, data in G.edges(data=True):
        if u == v:
            continue
        length_m = round(float(data.get("length", 1.0)), 1)
        key = (osm_to_idx[u], osm_to_idx[v])
        if key not in best_edges or length_m < best_edges[key]["len"]:
            best_edges[key] = {
                "u": key[0],
                "v": key[1],
                "len": length_m,
                "hw": _first_str(data.get("highway"), "unclassified"),
                "lit": _normalize_lit(data.get("lit")),
                "name": _first_str(data.get("name"), ""),
            }

    edges = list(best_edges.values())
    print(f"      Graph ready: {len(nodes)} nodes, {len(edges)} directed edges.")

    print("[2/3] Downloading POIs (police, hospitals, hotels, petrol pumps)...")
    pois = []
    try:
        gdf = ox.features_from_point(center, tags=POI_TAGS, dist=radius_m)
        lons, lats, raw_pois = [], [], []

        for _, row in gdf.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            pt = geom if geom.geom_type == "Point" else geom.centroid

            if dist_m(center_lat, center_lon, pt.y, pt.x, ref_lat=center_lat) > radius_m:
                continue

            raw_type = (
                row.get("amenity")
                if str(row.get("amenity")) in POI_CATEGORY_MAP
                else row.get("tourism")
            )
            category = POI_CATEGORY_MAP.get(str(raw_type))
            if not category:
                continue

            name = row.get("name")
            clean_name = (
                str(name).strip()
                if isinstance(name, str) and name.strip()
                else f"Unnamed {category.replace('_', ' ').title()}"
            )

            lats.append(round(pt.y, 6))
            lons.append(round(pt.x, 6))
            phone = _first_str(row.get("phone") or row.get("contact:phone"), "")
            hours = _first_str(row.get("opening_hours"), "")
            raw_pois.append(
                {
                    "name": clean_name,
                    "type": category,
                    "lat": round(pt.y, 6),
                    "lon": round(pt.x, 6),
                    "phone": phone if phone and phone.lower() != "nan" else "",
                    "hours": hours if hours and hours.lower() != "nan" else "",
                }
            )

        if raw_pois:
            nearest_osm_ids = ox.distance.nearest_nodes(G, X=lons, Y=lats)
            for poi, osm_id in zip(raw_pois, nearest_osm_ids):
                poi["node"] = osm_to_idx[osm_id]
                pois.append(poi)
    except Exception as e:
        print(f"      Warning while fetching POIs: {e}")

    counts = {}
    for p in pois:
        counts[p["type"]] = counts.get(p["type"], 0) + 1
    print(f"      POIs found: {len(pois)} -> {counts}")

    print(f"[3/3] Writing compact offline pack to {output_path}...")
    pack = {
        "meta": {
            "region": region_name,
            "center": [round(center_lat, 6), round(center_lon, 6)],
            "radius_m": radius_m,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "node_format": "[lat, lon]",
            "lit_legend": {"1": "lit", "0": "unlit", "-1": "unknown"},
        },
        "nodes": nodes,
        "edges": edges,
        "pois": pois,
    }

    tmp_path = output_path.with_suffix(".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(pack, f, separators=(",", ":"))
    tmp_path.replace(output_path)

    size_mb = output_path.stat().st_size / (1024 * 1024)
    print(f"Done! Saved {output_path.name} ({size_mb:.2f} MB).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract offline safety routing pack from OSM")
    parser.add_argument("--lat", type=float, default=CENTER_LAT)
    parser.add_argument("--lon", type=float, default=CENTER_LON)
    parser.add_argument("--radius", type=int, default=RADIUS_METERS)
    parser.add_argument("--out", type=str, default=str(OFFLINE_PACK_PATH))
    parser.add_argument("--region", type=str, default="ABESIT, Ghaziabad")
    args = parser.parse_args()

    extract_offline_pack(
        center_lat=args.lat,
        center_lon=args.lon,
        radius_m=args.radius,
        output_path=Path(args.out),
        region_name=args.region,
    )