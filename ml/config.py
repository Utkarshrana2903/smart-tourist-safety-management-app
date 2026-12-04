from pathlib import Path

# Center: ABESIT, NH-24 Bypass, Chipiyana Buzurg, Ghaziabad
CENTER_LAT = 28.6336
CENTER_LON = 77.4479
RADIUS_METERS = 4000  # Change to 5000 for 5 km

ARTIFACTS_DIR = Path(__file__).parent / "artifacts"
OFFLINE_PACK_PATH = ARTIFACTS_DIR / "abesit_offline_pack.json"
MODEL_ARTIFACT_PATH = ARTIFACTS_DIR / "caution_model.json"

# OpenStreetMap tags for safe-haven POIs
POI_TAGS = {
    "amenity": ["police", "hospital", "clinic", "fuel"],
    "tourism": ["hotel", "guest_house"],
}

# Map raw OSM tags to clean app categories
POI_CATEGORY_MAP = {
    "police": "police",
    "hospital": "hospital",
    "clinic": "hospital",
    "fuel": "petrol_pump",
    "hotel": "hotel",
    "guest_house": "hotel",
}