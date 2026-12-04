import json
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.tree import DecisionTreeRegressor

from config import ARTIFACTS_DIR, MODEL_ARTIFACT_PATH

DATASET_PATH = ARTIFACTS_DIR / "segment_dataset.csv"
FEATURES = [
    "hazard_exposure",
    "nearest_poi_m",
    "road_risk",
    "lit_is_yes",
    "lit_is_unknown",
    "is_night",
    "data_age_hours",
]


def deterministic_baseline(df: pd.DataFrame) -> np.ndarray:
    """Phase 1 fixed-weight rule baseline (no ML training)."""
    haz = np.clip(df["hazard_exposure"].values, 0.0, 1.0)
    poi = np.clip(df["nearest_poi_m"].values / 1500.0, 0.0, 1.0)
    road = df["road_risk"].values
    unlit = 1.0 - df["lit_is_yes"].values
    age = np.clip(df["data_age_hours"].values / 48.0, 0.0, 1.0)
    return np.clip(100.0 * (0.35 * haz + 0.25 * poi + 0.20 * road + 0.10 * unlit + 0.10 * age), 0.0, 100.0)


def pairwise_ranking_accuracy(y_true: np.ndarray, y_pred: np.ndarray, n_pairs: int = 5000) -> float:
    """Checks how often the model ranks the genuinely higher-caution street above the safer one."""
    rng = np.random.default_rng(7)
    i = rng.integers(0, len(y_true), size=n_pairs)
    j = rng.integers(0, len(y_true), size=n_pairs)
    mask = np.abs(y_true[i] - y_true[j]) >= 5.0
    i, j = i[mask], j[mask]
    correct = ((y_true[i] > y_true[j]) == (y_pred[i] > y_pred[j])).mean()
    return float(correct)


def export_tree_node(tree, node_id: int) -> dict:
    """Recursively converts an sklearn tree into a compact JSON node."""
    left = int(tree.children_left[node_id])
    right = int(tree.children_right[node_id])
    if left == -1 and right == -1:
        return {"v": round(float(tree.value[node_id][0][0]), 6)}
    return {
        "f": int(tree.feature[node_id]),
        "t": round(float(tree.threshold[node_id]), 6),
        "l": export_tree_node(tree, left),
        "r": export_tree_node(tree, right),
    }


def predict_from_json_artifact(artifact: dict, x_row: list[float]) -> float:
    """Pure Python reference scorer (exact logic we will copy into Dart)."""
    score = artifact["init_score"]
    lr = artifact["learning_rate"]
    for tree in artifact["trees"]:
        node = tree
        while "v" not in node:
            node = node["l"] if x_row[node["f"]] <= node["t"] else node["r"]
        score += lr * node["v"]
    return max(0.0, min(100.0, score))


def main():
    df = pd.read_csv(DATASET_PATH)
    train_df = df[df["split"] == "train"]
    test_df = df[df["split"] == "test"]

    X_train, y_train = train_df[FEATURES].values, train_df["caution_score"].values
    X_test, y_test = test_df[FEATURES].values, test_df["caution_score"].values

    models = {
        "Deterministic Baseline": None,
        "Linear Regression": LinearRegression(),
        "Shallow Tree (d=5)": DecisionTreeRegressor(max_depth=5, random_state=42),
        "Tiny GBDT (15x d=3)": GradientBoostingRegressor(
            n_estimators=15, max_depth=3, learning_rate=0.18, random_state=42
        ),
    }

    print(f"\n{'Model':<24} | {'MAE':>6} | {'RMSE':>6} | {'R2':>6} | {'Rank Acc':>8}")
    print("-" * 62)

    trained = {}
    for name, model in models.items():
        if model is None:
            preds = deterministic_baseline(test_df)
        else:
            model.fit(X_train, y_train)
            preds = np.clip(model.predict(X_test), 0.0, 100.0)
            trained[name] = model

        mae = mean_absolute_error(y_test, preds)
        rmse = root_mean_squared_error(y_test, preds)
        r2 = r2_score(y_test, preds)
        rank_acc = pairwise_ranking_accuracy(y_test, preds)
        print(f"{name:<24} | {mae:6.2f} | {rmse:6.2f} | {r2:6.3f} | {rank_acc * 100:7.2f}%")

    # Export Tiny GBDT to pure JSON for offline Flutter inference
    gbdt = trained["Tiny GBDT (15x d=3)"]
    artifact = {
        "model_type": "tiny_gbdt_regressor",
        "version": "1.0",
        "features": FEATURES,
        "init_score": round(float(gbdt.init_.constant_[0][0]), 6),
        "learning_rate": float(gbdt.learning_rate),
        "tier_thresholds": {"lower_caution_max": 35.0, "uncertain_max": 60.0},
        "trees": [export_tree_node(est[0].tree_, 0) for est in gbdt.estimators_],
    }

    with open(MODEL_ARTIFACT_PATH, "w", encoding="utf-8") as f:
        json.dump(artifact, f, separators=(",", ":"))

    size_kb = MODEL_ARTIFACT_PATH.stat().st_size / 1024.0
    print(f"\nExported {MODEL_ARTIFACT_PATH.name} ({size_kb:.2f} KB)")

    # Parity check: exported JSON vs scikit-learn
    sample_X = X_test[:500]
    sk_preds = np.clip(gbdt.predict(sample_X), 0.0, 100.0)
    json_preds = np.array([predict_from_json_artifact(artifact, row.tolist()) for row in sample_X])
    max_diff = float(np.max(np.abs(sk_preds - json_preds)))
    print(f"Parity check (500 held-out segments): max diff = {max_diff:.6f}")
    assert max_diff < 1e-3, "Parity check failed!"
    print("Parity check PASSED — ready for Flutter/Dart offline engine.")


if __name__ == "__main__":
    main()