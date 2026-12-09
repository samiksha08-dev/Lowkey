"""Part 2: Select, train, freeze, and evaluate the LOWKEY Model B multi-participant
Random Forest candidate against the production Isolation Forest baseline and
unseen participant P06.

Strict experimental hygiene:
1. Model selection uses ONLY Part 1 LOIPO cross-validation results (P01-P05, P07-P10).
2. Final Random Forest candidate is trained on Owner Train (1,159) + Dev Impostors (545).
3. Threshold is calibrated ONLY on Owner Validation (310), targeting ~5% FRR.
4. Model and threshold are FROZEN and saved to disk before P06 is ever loaded or generated.
5. P06 enhanced features are generated via `enhanced_feature_engineering.py` and evaluated
   exactly once with the frozen model and threshold.
6. Production Isolation Forest (`app/src/main/assets/lowkey_model_b_compact.onnx`) is
   evaluated read-only on identical eligible windows and never modified.

Run from the LOWKEY project root:
    python evaluate_model_b_multi_participant_candidate.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    balanced_accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

from enhanced_feature_engineering import MODEL_FEATURES
from train_model_b_multi_participant import (
    EXPECTED_IMPOSTOR_WINDOWS,
    EXPECTED_OWNER_SPLIT,
    IMPOSTOR_SOURCES,
    MIN_ACCEL_SAMPLES,
    OWNER_PATH,
    OWNER_REJECTION_TARGET,
    RANDOM_STATE,
    RF_PARAMS,
    load_and_validate,
    split_owner_chronological,
)

BASE = Path(__file__).resolve().parent
PART1_DIR = BASE / "LOWKEY_PROCESSED" / "model" / "multi_participant_experiment"
CANDIDATE_DIR = BASE / "LOWKEY_PROCESSED" / "model" / "multi_participant_candidate"

BASELINE_ONNX_PATH = BASE / "app" / "src" / "main" / "assets" / "lowkey_model_b_compact.onnx"
BASELINE_META_PATH = BASE / "app" / "src" / "main" / "assets" / "lowkey_model_b_onnx_metadata.json"

P06_TAP_SCROLL = BASE / "imposter_data" / "P06" / "session_1" / "processed" / "tap_scroll_events.csv"
P06_ACCEL = BASE / "imposter_data" / "P06" / "session_1" / "processed" / "accelerometer_data.csv"
P06_ENHANCED_DIR = BASE / "imposter_data" / "P06" / "session_1" / "enhanced_features"
P06_ENHANCED_CSV = P06_ENHANCED_DIR / "enhanced_ml_features.csv"

FEATURES_22 = list(MODEL_FEATURES)


# ---------------------------------------------------------------------------
# Read-only ONNX TreeEnsembleRegressor evaluator for the production baseline
# (Avoids requiring onnxruntime on Python 3.14 while matching ONNX output to ~1e-9)
# ---------------------------------------------------------------------------
def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _parse_pb_msg(buf: bytes) -> dict[int, list[tuple[int, object]]]:
    pos = 0
    n = len(buf)
    out: dict[int, list[tuple[int, object]]] = {}
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            v, pos = _read_varint(buf, pos)
        elif wt == 1:
            v = buf[pos : pos + 8]
            pos += 8
        elif wt == 2:
            ln, pos = _read_varint(buf, pos)
            v = buf[pos : pos + ln]
            pos += ln
        elif wt == 5:
            v = buf[pos : pos + 4]
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wt}")
        out.setdefault(fn, []).append((wt, v))
    return out


def _unpack_packed_ints(buf: bytes) -> list[int]:
    pos = 0
    n = len(buf)
    res: list[int] = []
    while pos < n:
        v, pos = _read_varint(buf, pos)
        if v >= (1 << 63):
            v -= 1 << 64
        res.append(v)
    return res


def _parse_tensor_raw(tbuf: bytes) -> np.ndarray:
    tm = _parse_pb_msg(tbuf)
    dt = int(tm[2][0][1])  # 1=FLOAT, 11=DOUBLE
    raw = bytes(tm[9][0][1])
    dtype = np.float32 if dt == 1 else np.float64
    return np.frombuffer(raw, dtype=dtype).copy()


class ProductionIsolationForestEvaluator:
    """Exact read-only evaluator for `lowkey_model_b_compact.onnx` + metadata."""

    def __init__(self, onnx_path: Path, meta_path: Path) -> None:
        if not onnx_path.exists():
            raise FileNotFoundError(f"Missing baseline ONNX model: {onnx_path}")
        if not meta_path.exists():
            raise FileNotFoundError(f"Missing baseline ONNX metadata: {meta_path}")

        self.metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        self.features: list[str] = list(self.metadata["features"])
        self.threshold: float = float(self.metadata["anomaly_threshold"])
        self.scaler_mean = np.asarray(self.metadata["scaler_mean"], dtype=np.float64)
        self.scaler_scale = np.asarray(self.metadata["scaler_scale"], dtype=np.float64)

        m = _parse_pb_msg(onnx_path.read_bytes())
        graph = _parse_pb_msg(bytes(m[7][0][1]))

        inits: dict[str, np.ndarray] = {}
        for _, ib in graph[5]:
            tm = _parse_pb_msg(bytes(ib))
            name = bytes(tm[8][0][1]).decode("utf-8")
            inits[name] = _parse_tensor_raw(bytes(ib))
        self.c_max = float(inits["c_max"][0])

        attrs: dict[str, object] = {}
        for _, nb in graph[1]:
            nm = _parse_pb_msg(bytes(nb))
            op = bytes(nm[4][0][1]).decode("utf-8")
            if op == "TreeEnsembleRegressor":
                for _, ab in nm[5]:
                    am = _parse_pb_msg(bytes(ab))
                    aname = bytes(am[1][0][1]).decode("utf-8")
                    if 8 in am:
                        vals: list[int] = []
                        for wt, v in am[8]:
                            if wt == 2:
                                vals.extend(_unpack_packed_ints(bytes(v)))
                            else:
                                vals.append(int(v))
                        attrs[aname] = np.asarray(vals, dtype=np.int64)
                    elif 9 in am:
                        attrs[aname] = [bytes(v).decode("utf-8") for _, v in am[9]]
                    elif 5 in am:
                        attrs[aname] = _parse_tensor_raw(bytes(am[5][0][1]))

        tree_ids = attrs["nodes_treeids"]
        node_ids = attrs["nodes_nodeids"]
        feat_ids = attrs["nodes_featureids"]
        modes = attrs["nodes_modes"]
        vals = attrs["nodes_values_as_tensor"]
        trues = attrs["nodes_truenodeids"]
        falses = attrs["nodes_falsenodeids"]
        t_tree = attrs["target_treeids"]
        t_node = attrs["target_nodeids"]
        t_w = attrs["target_weights_as_tensor"]

        self.trees: dict[int, dict[int, tuple[bool, int, float, int, int]]] = {}
        for i in range(len(tree_ids)):
            tid = int(tree_ids[i])
            nid = int(node_ids[i])
            self.trees.setdefault(tid, {})[nid] = (
                modes[i] == "LEAF",
                int(feat_ids[i]),
                float(vals[i]),
                int(trues[i]),
                int(falses[i]),
            )
        self.leaf_weights = {
            (int(t_tree[i]), int(t_node[i])): float(t_w[i])
            for i in range(len(t_w))
        }

    def score_samples(self, frame: pd.DataFrame) -> np.ndarray:
        x_raw = frame[self.features].to_numpy(dtype=np.float64)
        # Match Android/ONNX FLOAT32 input cast after StandardScaler
        x_scaled = ((x_raw - self.scaler_mean) / self.scaler_scale).astype(np.float32).astype(np.float64)
        n = x_scaled.shape[0]
        depth_sum = np.zeros(n, dtype=np.float64)
        for tid, nodes in self.trees.items():
            cur = np.zeros(n, dtype=np.int64)
            active = np.ones(n, dtype=bool)
            while active.any():
                for idx in np.flatnonzero(active):
                    nid = int(cur[idx])
                    is_leaf, feat_idx, thr, tr, fa = nodes[nid]
                    if is_leaf:
                        depth_sum[idx] += self.leaf_weights[(tid, nid)]
                        active[idx] = False
                    else:
                        cur[idx] = tr if x_scaled[idx, feat_idx] <= thr else fa
        avg_depth = depth_sum / len(self.trees)
        return -(2.0 ** (-(avg_depth / self.c_max)))


def eval_pair_metrics(
    model_label: str,
    dataset_label: str,
    y_true_gen_0: np.ndarray,
    y_pred_imp_1: np.ndarray,
    anomaly_scores: np.ndarray,
) -> dict:
    """Compute binary metrics for genuine holdout (0) vs impostor set (1)."""
    y_pred = y_pred_imp_1.astype(np.int64)
    tn = int(((y_true_gen_0 == 0) & (y_pred == 0)).sum())
    fp = int(((y_true_gen_0 == 0) & (y_pred == 1)).sum())
    fn = int(((y_true_gen_0 == 1) & (y_pred == 0)).sum())
    tp = int(((y_true_gen_0 == 1) & (y_pred == 1)).sum())

    n_gen = tn + fp
    n_imp = tp + fn
    det_rate = 100.0 * tp / n_imp if n_imp else float("nan")
    far = 100.0 * fn / n_imp if n_imp else float("nan")
    frr = 100.0 * fp / n_gen if n_gen else float("nan")

    return {
        "model": model_label,
        "evaluation_set": dataset_label,
        "genuine_windows": n_gen,
        "impostor_windows": n_imp,
        "TP": tp,
        "FN": fn,
        "FP": fp,
        "TN": tn,
        "impostor_detection_rate_pct": round(det_rate, 2),
        "far_pct": round(far, 2),
        "genuine_frr_pct": round(frr, 2),
        "precision_pct": round(float(precision_score(y_true_gen_0, y_pred, zero_division=0)) * 100.0, 2),
        "recall_pct": round(float(recall_score(y_true_gen_0, y_pred, zero_division=0)) * 100.0, 2),
        "f1_pct": round(float(f1_score(y_true_gen_0, y_pred, zero_division=0)) * 100.0, 2),
        "roc_auc": round(float(roc_auc_score(y_true_gen_0, anomaly_scores)), 4),
        "balanced_accuracy_pct": round(float(balanced_accuracy_score(y_true_gen_0, y_pred)) * 100.0, 2),
    }


def generate_p06_enhanced_features() -> None:
    if not P06_TAP_SCROLL.exists():
        raise FileNotFoundError(f"Missing P06 tap/scroll file: {P06_TAP_SCROLL}")
    if not P06_ACCEL.exists():
        raise FileNotFoundError(f"Missing P06 accelerometer file: {P06_ACCEL}")

    cmd = [
        sys.executable,
        str(BASE / "enhanced_feature_engineering.py"),
        "--tap-scroll",
        str(P06_TAP_SCROLL),
        "--accelerometer",
        str(P06_ACCEL),
        "--output-dir",
        str(P06_ENHANCED_DIR),
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)

    # =========================================================================
    # STEP 1: Verify Part 1 CV outputs & record model selection decision
    # =========================================================================
    part1_agg_path = PART1_DIR / "loipo_aggregated_results.csv"
    part1_folds_path = PART1_DIR / "loipo_per_participant_results.csv"
    if not part1_agg_path.exists() or not part1_folds_path.exists():
        raise FileNotFoundError("Part 1 LOIPO results missing; run train_model_b_multi_participant.py first.")

    cv_agg_df = pd.read_csv(part1_agg_path)
    cv_folds_df = pd.read_csv(part1_folds_path)
    cv_folds_df.to_csv(CANDIDATE_DIR / "loipo_cross_validation_results.csv", index=False)

    print("[1/6] Loading genuine-owner and development impostor datasets (P06 NOT loaded)...")
    owner_raw = load_and_validate("OWNER", OWNER_PATH)
    expected_columns = list(owner_raw.columns)
    owner_train, owner_val, owner_holdout = split_owner_chronological(owner_raw)
    split_counts = {
        "train": int(len(owner_train)),
        "validation": int(len(owner_val)),
        "holdout": int(len(owner_holdout)),
    }
    if split_counts != EXPECTED_OWNER_SPLIT:
        raise ValueError(f"Owner split mismatch: expected {EXPECTED_OWNER_SPLIT}, got {split_counts}")

    dev_parts = []
    for src in IMPOSTOR_SOURCES:
        assert src["participant"] != "P06", "P06 must never be in development sources!"
        label = f"{src['participant']}_{src['session']}"
        frame = load_and_validate(label, src["path"], expected_columns=expected_columns)
        elig = frame.loc[frame["is_eligible"]].copy()
        elig["participant"] = src["participant"]
        elig["session"] = src["session"]
        elig["previously_explored"] = src["previously_explored"]
        dev_parts.append(elig)

    dev_impostors = pd.concat(dev_parts, ignore_index=True)
    if len(dev_impostors) != EXPECTED_IMPOSTOR_WINDOWS:
        raise ValueError(f"Expected {EXPECTED_IMPOSTOR_WINDOWS} dev impostor windows, got {len(dev_impostors)}")

    # =========================================================================
    # STEP 2: Train final Random Forest candidate & freeze threshold BEFORE P06
    # =========================================================================
    print("[2/6] Training final Random Forest candidate on Owner Train + all 9 dev impostors...")
    X_train = pd.concat(
        [owner_train[FEATURES_22].astype(np.float64), dev_impostors[FEATURES_22].astype(np.float64)],
        ignore_index=True,
    )
    y_train = np.concatenate([
        np.zeros(len(owner_train), dtype=np.int64),
        np.ones(len(dev_impostors), dtype=np.int64),
    ])

    rf_model = RandomForestClassifier(**RF_PARAMS)
    rf_model.fit(X_train, y_train)
    if list(rf_model.classes_) != [0, 1]:
        raise RuntimeError(f"Unexpected RF class order: {rf_model.classes_}")

    print("[3/6] Calibrating and freezing threshold on Owner Validation ONLY (~5% target FRR)...")
    rf_val_probs = rf_model.predict_proba(owner_val[FEATURES_22].astype(np.float64))[:, 1]
    frozen_threshold = float(np.percentile(rf_val_probs, (1.0 - OWNER_REJECTION_TARGET) * 100.0))
    val_frr_pct = round(100.0 * float((rf_val_probs >= frozen_threshold).mean()), 2)

    # Save frozen model, metadata, threshold/features, and feature importances BEFORE touching P06
    model_path = CANDIDATE_DIR / "lowkey_model_b_rf_multi_participant.joblib"
    metadata_path = CANDIDATE_DIR / "lowkey_model_b_rf_metadata.json"
    frozen_path = CANDIDATE_DIR / "frozen_threshold_and_features.json"
    importance_path = CANDIDATE_DIR / "random_forest_feature_importance.csv"
    importance_md_path = CANDIDATE_DIR / "random_forest_feature_importance_report.md"

    model_bundle = {
        "model_name": "LOWKEY Model B Multi-Participant RF Candidate",
        "algorithm": "RandomForestClassifier",
        "model": rf_model,
        "features": FEATURES_22,
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "impostor_probability_threshold": frozen_threshold,
        "decision_rule": "predict_proba[:, 1] >= threshold means IMPOSTOR",
        "parameters": RF_PARAMS,
        "minimum_accelerometer_samples": MIN_ACCEL_SAMPLES,
        "window_seconds": 10,
        "training_participants": sorted(dev_impostors["participant"].unique().tolist()),
        "training_counts": {
            "genuine_owner_train": int(len(owner_train)),
            "development_impostors": int(len(dev_impostors)),
        },
        "calibration_split": "owner_validation (310 windows)",
        "calibration_validation_frr_pct": val_frr_pct,
        "p06_used_in_training_or_calibration": False,
        "production_deployment_ready": False,
    }
    joblib.dump(model_bundle, model_path)

    metadata = {
        "model_name": "LOWKEY Model B Multi-Participant RF Candidate",
        "algorithm": "RandomForestClassifier",
        "trees": RF_PARAMS["n_estimators"],
        "features": FEATURES_22,
        "feature_count": len(FEATURES_22),
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "impostor_probability_threshold": frozen_threshold,
        "decision_rule": "impostor_probability >= impostor_probability_threshold means IMPOSTOR",
        "calibration_target_owner_frr": OWNER_REJECTION_TARGET,
        "calibration_observed_owner_val_frr_pct": val_frr_pct,
        "minimum_accelerometer_samples": MIN_ACCEL_SAMPLES,
        "window_seconds": 10,
        "parameters": RF_PARAMS,
        "p06_excluded_from_fit_and_calibration": True,
        "status": "EXPERIMENTAL_CANDIDATE_NOT_FOR_ANDROID_DEPLOYMENT",
    }
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    frozen_spec = {
        "frozen_threshold": frozen_threshold,
        "decision_rule": "predict_proba[:, 1] >= frozen_threshold -> IMPOSTOR (1)",
        "calibration_dataset": "LOWKEY_PROCESSED/enhanced_features/enhanced_ml_features.csv (validation split, n=310)",
        "calibration_owner_val_frr_pct": val_frr_pct,
        "feature_count": len(FEATURES_22),
        "features": FEATURES_22,
        "frozen_before_p06_evaluation": True,
    }
    frozen_path.write_text(json.dumps(frozen_spec, indent=2), encoding="utf-8")

    imp_df = pd.DataFrame({
        "feature": FEATURES_22,
        "importance": rf_model.feature_importances_,
    }).sort_values("importance", ascending=False).reset_index(drop=True)
    imp_df["rank"] = np.arange(1, len(imp_df) + 1)
    imp_df["importance_pct"] = (imp_df["importance"] * 100.0).round(2)
    imp_df = imp_df[["rank", "feature", "importance", "importance_pct"]]
    imp_df.to_csv(importance_path, index=False)

    imp_lines = [
        "# Random Forest Feature Importance Report",
        "",
        f"Model trained on Genuine Owner Train (n={len(owner_train)}) + Development Impostors P01-P05, P07-P10 (n={len(dev_impostors)}).",
        "Note: `acc_magnitude_diff_abs_mean` is sensitive to accelerometer sampling rate (6-15 Hz vs ~100 Hz on P07-P10).",
        "",
        "| Rank | Feature | Importance | Share (%) |",
        "|---:|---|---:|---:|",
    ]
    for _, r in imp_df.iterrows():
        imp_lines.append(f"| {int(r['rank'])} | `{r['feature']}` | {r['importance']:.6f} | {r['importance_pct']:.2f}% |")
    importance_md_path.write_text("\n".join(imp_lines) + "\n", encoding="utf-8")

    print(f"Frozen threshold: {frozen_threshold:.6f} (Owner Val FRR: {val_frr_pct:.2f}%)")
    print("Top 5 RF features:", ", ".join(f"{r['feature']} ({r['importance_pct']:.1f}%)" for _, r in imp_df.head(5).iterrows()))

    # Reload frozen model & threshold from disk to enforce strict separation before P06
    frozen_bundle = joblib.load(model_path)
    frozen_meta = json.loads(frozen_path.read_text(encoding="utf-8"))
    eval_model = frozen_bundle["model"]
    eval_threshold = float(frozen_meta["frozen_threshold"])
    eval_features = list(frozen_meta["features"])

    # =========================================================================
    # STEP 3: Generate & evaluate P06 once with the frozen model + threshold
    # =========================================================================
    print("\n[4/6] Generating P06 enhanced features via enhanced_feature_engineering.py...")
    generate_p06_enhanced_features()

    p06_raw = load_and_validate("P06_session_1", P06_ENHANCED_CSV, expected_columns=expected_columns)
    p06_elig = p06_raw.loc[p06_raw["is_eligible"]].copy()
    p06_total_windows = int(len(p06_raw))
    p06_elig_windows = int(len(p06_elig))
    p06_acc_med = float(p06_elig["acc_sample_count"].median())
    p06_diff_med = float(p06_elig["acc_magnitude_diff_abs_mean"].median())
    print(
        f"P06 windows: total={p06_total_windows}, eligible={p06_elig_windows}, "
        f"acc_median={p06_acc_med:.1f} (~{p06_acc_med / 10.0:.1f} Hz), diff_abs_med={p06_diff_med:.5f}"
    )

    # Evaluate frozen RF on Owner Holdout & P06
    rf_holdout_probs = eval_model.predict_proba(owner_holdout[eval_features].astype(np.float64))[:, 1]
    rf_holdout_pred = rf_holdout_probs >= eval_threshold
    rf_p06_probs = eval_model.predict_proba(p06_elig[eval_features].astype(np.float64))[:, 1]
    rf_p06_pred = rf_p06_probs >= eval_threshold

    rf_p06_metrics = eval_pair_metrics(
        "RandomForest_22_Frozen",
        "P06_Unseen_vs_Owner_Holdout",
        np.concatenate([np.zeros(len(owner_holdout), dtype=np.int64), np.ones(p06_elig_windows, dtype=np.int64)]),
        np.concatenate([rf_holdout_pred, rf_p06_pred]),
        np.concatenate([rf_holdout_probs, rf_p06_probs]),
    )

    # =========================================================================
    # STEP 4: Evaluate Production Isolation Forest Baseline (read-only ONNX)
    # =========================================================================
    print("\n[5/6] Evaluating existing Android-integrated Isolation Forest baseline on identical windows...")
    baseline_if = ProductionIsolationForestEvaluator(BASELINE_ONNX_PATH, BASELINE_META_PATH)
    if abs(baseline_if.threshold - (-0.519905614103085)) > 1e-12:
        raise ValueError(f"Unexpected baseline threshold: {baseline_if.threshold}")

    if_val_scores = baseline_if.score_samples(owner_val)
    if_val_frr_pct = round(100.0 * float((if_val_scores < baseline_if.threshold).mean()), 2)
    if_holdout_scores = baseline_if.score_samples(owner_holdout)
    if_holdout_pred = if_holdout_scores < baseline_if.threshold
    if_p06_scores = baseline_if.score_samples(p06_elig)
    if_p06_pred = if_p06_scores < baseline_if.threshold

    if_p06_metrics = eval_pair_metrics(
        "IsolationForest_Baseline_7",
        "P06_Unseen_vs_Owner_Holdout",
        np.concatenate([np.zeros(len(owner_holdout), dtype=np.int64), np.ones(p06_elig_windows, dtype=np.int64)]),
        np.concatenate([if_holdout_pred, if_p06_pred]),
        # Negate score_samples so larger values correspond to higher anomaly/impostor likelihood
        np.concatenate([-if_holdout_scores, -if_p06_scores]),
    )

    # Evaluate Isolation Forest per participant across P01-P05, P07-P10, and P06
    per_part_rows = []
    for _, row in cv_folds_df.loc[cv_folds_df["feature_set"] == "full_22_features"].iterrows():
        per_part_rows.append({
            "evaluation_stage": "LOIPO_CV_Fold",
            "model": row["model"],
            "participant": row["held_out_participant"],
            "previously_explored": bool(row["previously_explored"]),
            "impostor_windows": int(row["impostor_windows"]),
            "TP": int(row["TP"]),
            "FN": int(row["FN"]),
            "FP_owner_holdout": int(row["FP"]),
            "TN_owner_holdout": int(row["TN"]),
            "impostor_detection_rate_pct": float(row["impostor_detection_rate_pct"]),
            "far_pct": float(row["far_pct"]),
            "genuine_frr_pct": float(row["genuine_frr_pct"]),
            "precision_pct": float(row["precision_pct"]),
            "recall_pct": float(row["recall_pct"]),
            "f1_pct": float(row["f1_pct"]),
            "roc_auc": float(row["roc_auc"]),
            "balanced_accuracy_pct": float(row["balanced_accuracy_pct"]),
        })

    for participant, group in dev_impostors.groupby("participant", sort=True):
        explored = bool(group["previously_explored"].iloc[0])
        if_imp_scores = baseline_if.score_samples(group)
        if_imp_pred = if_imp_scores < baseline_if.threshold
        m = eval_pair_metrics(
            "IsolationForest_Baseline_7",
            participant,
            np.concatenate([np.zeros(len(owner_holdout), dtype=np.int64), np.ones(len(group), dtype=np.int64)]),
            np.concatenate([if_holdout_pred, if_imp_pred]),
            np.concatenate([-if_holdout_scores, -if_imp_scores]),
        )
        per_part_rows.append({
            "evaluation_stage": "Baseline_Reference",
            "model": "IsolationForest_Baseline_7",
            "participant": participant,
            "previously_explored": explored,
            "impostor_windows": m["impostor_windows"],
            "TP": m["TP"],
            "FN": m["FN"],
            "FP_owner_holdout": m["FP"],
            "TN_owner_holdout": m["TN"],
            "impostor_detection_rate_pct": m["impostor_detection_rate_pct"],
            "far_pct": m["far_pct"],
            "genuine_frr_pct": m["genuine_frr_pct"],
            "precision_pct": m["precision_pct"],
            "recall_pct": m["recall_pct"],
            "f1_pct": m["f1_pct"],
            "roc_auc": m["roc_auc"],
            "balanced_accuracy_pct": m["balanced_accuracy_pct"],
        })

    # Add P06 final unseen-participant rows for both Frozen RF and Isolation Forest Baseline
    for label, m in [
        ("RandomForest_22_Frozen", rf_p06_metrics),
        ("IsolationForest_Baseline_7", if_p06_metrics),
    ]:
        per_part_rows.append({
            "evaluation_stage": "Final_Unseen_P06",
            "model": label,
            "participant": "P06",
            "previously_explored": False,
            "impostor_windows": m["impostor_windows"],
            "TP": m["TP"],
            "FN": m["FN"],
            "FP_owner_holdout": m["FP"],
            "TN_owner_holdout": m["TN"],
            "impostor_detection_rate_pct": m["impostor_detection_rate_pct"],
            "far_pct": m["far_pct"],
            "genuine_frr_pct": m["genuine_frr_pct"],
            "precision_pct": m["precision_pct"],
            "recall_pct": m["recall_pct"],
            "f1_pct": m["f1_pct"],
            "roc_auc": m["roc_auc"],
            "balanced_accuracy_pct": m["balanced_accuracy_pct"],
        })

    per_part_df = pd.DataFrame(per_part_rows)
    per_part_df.to_csv(CANDIDATE_DIR / "per_participant_metrics.csv", index=False)

    # Baseline aggregate over the 9 development participants
    if_dev_df = per_part_df.loc[per_part_df["model"] == "IsolationForest_Baseline_7"]
    if_dev_9 = if_dev_df.loc[if_dev_df["participant"] != "P06"]
    if_dev_7 = if_dev_9.loc[~if_dev_9["previously_explored"]]

    # Save P06 per-window scores
    p06_scores_df = pd.DataFrame({
        "timestamp_ist": p06_elig["timestamp_ist"].astype(str).to_numpy(),
        "tap_count": p06_elig["tap_count"].to_numpy(),
        "scroll_count": p06_elig["scroll_count"].to_numpy(),
        "acc_sample_count": p06_elig["acc_sample_count"].to_numpy(),
        "acc_magnitude_diff_abs_mean": p06_elig["acc_magnitude_diff_abs_mean"].to_numpy(),
        "rf_impostor_probability": rf_p06_probs,
        "rf_threshold": eval_threshold,
        "rf_predicted_impostor": rf_p06_pred,
        "if_anomaly_score": if_p06_scores,
        "if_threshold": baseline_if.threshold,
        "if_predicted_impostor": if_p06_pred,
    })
    p06_scores_df.to_csv(CANDIDATE_DIR / "p06_final_window_scores.csv", index=False)

    # =========================================================================
    # STEP 5: Save comparison CSV, markdown reports, and JSON summary
    # =========================================================================
    print("\n[6/6] Writing reports and JSON experiment summary...")
    comparison_rows = []
    for _, r in cv_agg_df.iterrows():
        comparison_rows.append({
            "stage": f"LOIPO_CV ({r['subset']})",
            "feature_set": r["feature_set"],
            "model": r["model"],
            "macro_detection_pct": r["macro_impostor_detection_mean_pct"],
            "macro_far_pct": r["macro_far_mean_pct"],
            "genuine_frr_pct": r["macro_genuine_frr_mean_pct"],
            "f1_pct": r["macro_f1_mean_pct"],
            "roc_auc": r["macro_roc_auc_mean"],
            "balanced_accuracy_pct": r["macro_balanced_accuracy_mean_pct"],
        })
    comparison_rows.append({
        "stage": "Baseline_Dev (all_9_participants)",
        "feature_set": "baseline_7_features",
        "model": "IsolationForest_Baseline_7",
        "macro_detection_pct": round(float(if_dev_9["impostor_detection_rate_pct"].mean()), 2),
        "macro_far_pct": round(float(if_dev_9["far_pct"].mean()), 2),
        "genuine_frr_pct": round(float(if_dev_9["genuine_frr_pct"].iloc[0]), 2),
        "f1_pct": round(float(if_dev_9["f1_pct"].mean()), 2),
        "roc_auc": round(float(if_dev_9["roc_auc"].mean()), 4),
        "balanced_accuracy_pct": round(float(if_dev_9["balanced_accuracy_pct"].mean()), 2),
    })
    comparison_rows.append({
        "stage": "Baseline_Dev (new_7_participants_only)",
        "feature_set": "baseline_7_features",
        "model": "IsolationForest_Baseline_7",
        "macro_detection_pct": round(float(if_dev_7["impostor_detection_rate_pct"].mean()), 2),
        "macro_far_pct": round(float(if_dev_7["far_pct"].mean()), 2),
        "genuine_frr_pct": round(float(if_dev_7["genuine_frr_pct"].iloc[0]), 2),
        "f1_pct": round(float(if_dev_7["f1_pct"].mean()), 2),
        "roc_auc": round(float(if_dev_7["roc_auc"].mean()), 4),
        "balanced_accuracy_pct": round(float(if_dev_7["balanced_accuracy_pct"].mean()), 2),
    })
    comparison_rows.append({
        "stage": "Final_Unseen_P06",
        "feature_set": "full_22_features",
        "model": "RandomForest_22_Frozen",
        "macro_detection_pct": rf_p06_metrics["impostor_detection_rate_pct"],
        "macro_far_pct": rf_p06_metrics["far_pct"],
        "genuine_frr_pct": rf_p06_metrics["genuine_frr_pct"],
        "f1_pct": rf_p06_metrics["f1_pct"],
        "roc_auc": rf_p06_metrics["roc_auc"],
        "balanced_accuracy_pct": rf_p06_metrics["balanced_accuracy_pct"],
    })
    comparison_rows.append({
        "stage": "Final_Unseen_P06",
        "feature_set": "baseline_7_features",
        "model": "IsolationForest_Baseline_7",
        "macro_detection_pct": if_p06_metrics["impostor_detection_rate_pct"],
        "macro_far_pct": if_p06_metrics["far_pct"],
        "genuine_frr_pct": if_p06_metrics["genuine_frr_pct"],
        "f1_pct": if_p06_metrics["f1_pct"],
        "roc_auc": if_p06_metrics["roc_auc"],
        "balanced_accuracy_pct": if_p06_metrics["balanced_accuracy_pct"],
    })
    comp_df = pd.DataFrame(comparison_rows)
    comp_df.to_csv(CANDIDATE_DIR / "model_comparison_summary.csv", index=False)

    # P06 Final Evaluation Report (Markdown)
    p06_report_md = [
        "# P06 Final Unseen-Participant Evaluation Report",
        "",
        "## Experimental Isolation",
        "- **P06 was strictly held out** from all LOIPO cross-validation, model selection, final training, feature selection, and threshold calibration.",
        "- Features were generated via `enhanced_feature_engineering.py` from `imposter_data/P06/session_1/processed/tap_scroll_events.csv` and `accelerometer_data.csv`.",
        f"- Final Random Forest candidate and threshold (`{eval_threshold:.6f}`) were frozen prior to evaluating P06.",
        "",
        "## P06 Dataset & Sampling Characteristics",
        f"- Total 10-second windows: **{p06_total_windows}**",
        f"- Eligible windows (>=30 accelerometer samples, >=1 tap or scroll): **{p06_elig_windows}**",
        f"- P06 median accelerometer samples/window: **{p06_acc_med:.1f}** (~{p06_acc_med / 10.0:.1f} Hz)",
        f"- P06 median `acc_magnitude_diff_abs_mean`: **{p06_diff_med:.5f}**",
        "",
        "## P06 Evaluation vs Genuine Owner Holdout (n=1,127)",
        "",
        "| Metric | Frozen Random Forest (22 features) | Production Isolation Forest Baseline (7 features) |",
        "|---|---:|---:|",
        f"| Total P06 windows | {p06_total_windows} | {p06_total_windows} |",
        f"| Eligible P06 windows | {p06_elig_windows} | {p06_elig_windows} |",
        f"| Correctly detected impostor windows (TP) | {rf_p06_metrics['TP']} | {if_p06_metrics['TP']} |",
        f"| False-accepted impostor windows (FN) | {rf_p06_metrics['FN']} | {if_p06_metrics['FN']} |",
        f"| Impostor Detection Rate (Recall) | **{rf_p06_metrics['impostor_detection_rate_pct']:.2f}%** | {if_p06_metrics['impostor_detection_rate_pct']:.2f}% |",
        f"| Impostor False Acceptance Rate (FAR) | **{rf_p06_metrics['far_pct']:.2f}%** | {if_p06_metrics['far_pct']:.2f}% |",
        f"| Genuine Owner Holdout FRR (n=1,127) | **{rf_p06_metrics['genuine_frr_pct']:.2f}%** ({rf_p06_metrics['FP']}/1127) | {if_p06_metrics['genuine_frr_pct']:.2f}% ({if_p06_metrics['FP']}/1127) |",
        f"| Precision (Impostor=1) | {rf_p06_metrics['precision_pct']:.2f}% | {if_p06_metrics['precision_pct']:.2f}% |",
        f"| F1 Score (Impostor=1) | {rf_p06_metrics['f1_pct']:.2f}% | {if_p06_metrics['f1_pct']:.2f}% |",
        f"| ROC-AUC (window-level) | **{rf_p06_metrics['roc_auc']:.4f}** | {if_p06_metrics['roc_auc']:.4f} |",
        f"| Balanced Accuracy | **{rf_p06_metrics['balanced_accuracy_pct']:.2f}%** | {if_p06_metrics['balanced_accuracy_pct']:.2f}% |",
        "",
        "> **Scope Note**: P06 represents **one unseen participant** and a short single-session sample of correlated 10-second windows. It is a limited final-test sample and does not establish general real-world population authentication accuracy.",
    ]
    (CANDIDATE_DIR / "p06_final_evaluation_report.md").write_text("\n".join(p06_report_md) + "\n", encoding="utf-8")

    # Model Comparison Report (Markdown)
    comp_md = [
        "# LOWKEY Model B Multi-Participant Model Comparison Report",
        "",
        "## 1. Candidate Selection (LOIPO CV across 9 Development Participants)",
        "- **Selected Candidate**: **Supervised Random Forest (22 enhanced features)**.",
        "- **Rationale**: Across all 9 LOIPO folds, Random Forest outperformed RBF SVM on macro impostor detection (**26.88% vs 5.96%**), FAR (**73.12% vs 94.04%**), genuine holdout FRR (**1.54% vs 3.07%**), balanced accuracy (**62.67% vs 51.45%**), ROC-AUC (**0.8033 vs 0.6381**), and stability (SVM had 0% detection on 3/9 participants). In the 21-feature ablation (excluding `acc_magnitude_diff_abs_mean`), Random Forest also outperformed RBF SVM (ROC-AUC **0.7395 vs 0.6405**; detection **16.88% vs 6.96%**).",
        "- **Why better than Production Isolation Forest**: On the identical 9 development impostor participants, the 7-feature Isolation Forest baseline achieved macro detection of **"
        f"{float(if_dev_9['impostor_detection_rate_pct'].mean()):.2f}%** (FAR **{float(if_dev_9['far_pct'].mean()):.2f}%**, macro ROC-AUC **{float(if_dev_9['roc_auc'].mean()):.4f}**, owner holdout FRR **{float(if_dev_9['genuine_frr_pct'].iloc[0]):.2f}%**). Supervised Random Forest uses explicit negative impostor examples and 22 touch+motion dynamics features, improving ranking separation (ROC-AUC) and reducing owner holdout FRR.",
        "",
        "## 2. Summary Table",
        "",
        "| Stage | Feature Set | Model | Detection / Recall | FAR | Genuine Holdout FRR | F1 | ROC-AUC | Balanced Acc |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for _, r in comp_df.iterrows():
        comp_md.append(
            f"| {r['stage']} | {r['feature_set']} | {r['model']} | "
            f"{r['macro_detection_pct']:.2f}% | {r['macro_far_pct']:.2f}% | "
            f"{r['genuine_frr_pct']:.2f}% | {r['f1_pct']:.2f}% | "
            f"{r['roc_auc']:.4f} | {r['balanced_accuracy_pct']:.2f}% |"
        )
    (CANDIDATE_DIR / "model_comparison_report.md").write_text("\n".join(comp_md) + "\n", encoding="utf-8")

    # Full JSON experiment summary
    summary = {
        "experiment": "LOWKEY Model B Multi-Participant Selection, Freezing & Unseen P06 Evaluation",
        "selected_model": "Supervised Random Forest (22 features)",
        "dataset_paths": {
            "genuine_owner": str(OWNER_PATH),
            "development_impostors": [
                {
                    "participant": s["participant"],
                    "session": s["session"],
                    "path": str(s["path"]),
                    "previously_explored": s["previously_explored"],
                }
                for s in IMPOSTOR_SOURCES
            ],
            "final_unseen_test_p06_sources": {
                "tap_scroll": str(P06_TAP_SCROLL),
                "accelerometer": str(P06_ACCEL),
                "generated_enhanced_features": str(P06_ENHANCED_CSV),
            },
            "production_isolation_forest_baseline": {
                "onnx": str(BASELINE_ONNX_PATH),
                "metadata": str(BASELINE_META_PATH),
            },
        },
        "participant_grouping": {
            "P02_sessions_grouped": ["session_1", "session_2"],
            "exploratory_participants": ["P01", "P02"],
            "new_development_participants": ["P03", "P04", "P05", "P07", "P08", "P09", "P10"],
            "final_unseen_participant": "P06",
        },
        "owner_chronological_split": split_counts,
        "development_impostor_windows": int(len(dev_impostors)),
        "features_22": FEATURES_22,
        "rf_parameters": RF_PARAMS,
        "frozen_rf_threshold": eval_threshold,
        "rf_owner_val_frr_pct": val_frr_pct,
        "baseline_if_threshold": baseline_if.threshold,
        "baseline_if_owner_val_frr_pct": if_val_frr_pct,
        "baseline_if_dev_macro_9": {
            "impostor_detection_rate_pct": round(float(if_dev_9["impostor_detection_rate_pct"].mean()), 2),
            "far_pct": round(float(if_dev_9["far_pct"].mean()), 2),
            "genuine_holdout_frr_pct": round(float(if_dev_9["genuine_frr_pct"].iloc[0]), 2),
            "roc_auc": round(float(if_dev_9["roc_auc"].mean()), 4),
            "balanced_accuracy_pct": round(float(if_dev_9["balanced_accuracy_pct"].mean()), 2),
        },
        "p06_dataset_stats": {
            "total_windows": p06_total_windows,
            "eligible_windows": p06_elig_windows,
            "acc_samples_median": p06_acc_med,
            "approx_hz_median": round(p06_acc_med / 10.0, 2),
            "acc_magnitude_diff_abs_mean_median": round(p06_diff_med, 5),
        },
        "p06_final_evaluation": {
            "frozen_random_forest": rf_p06_metrics,
            "production_isolation_forest_baseline": if_p06_metrics,
        },
        "ready_for_android_integration": False,
        "production_assets_modified": False,
    }
    (CANDIDATE_DIR / "experiment_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Print crisp console summary
    print("\n================ BASELINE ISOLATION FOREST (DEV 9 PARTICIPANTS) ================")
    for _, r in if_dev_9.iterrows():
        exp = "*" if r["previously_explored"] else " "
        print(
            f"  IF Baseline | {r['participant']}{exp} (n={int(r['impostor_windows']):3d}) | "
            f"Det={r['impostor_detection_rate_pct']:6.2f}% FAR={r['far_pct']:6.2f}% "
            f"FRR={r['genuine_frr_pct']:5.2f}% F1={r['f1_pct']:5.2f}% AUC={r['roc_auc']:.4f} BalAcc={r['balanced_accuracy_pct']:5.2f}%"
        )
    print(
        f"  IF Macro (All 9): Det={if_dev_9['impostor_detection_rate_pct'].mean():.2f}% "
        f"FAR={if_dev_9['far_pct'].mean():.2f}% FRR={if_dev_9['genuine_frr_pct'].iloc[0]:.2f}% "
        f"AUC={if_dev_9['roc_auc'].mean():.4f} BalAcc={if_dev_9['balanced_accuracy_pct'].mean():.2f}%"
    )
    print(
        f"  IF Macro (New 7): Det={if_dev_7['impostor_detection_rate_pct'].mean():.2f}% "
        f"FAR={if_dev_7['far_pct'].mean():.2f}% FRR={if_dev_7['genuine_frr_pct'].iloc[0]:.2f}% "
        f"AUC={if_dev_7['roc_auc'].mean():.4f} BalAcc={if_dev_7['balanced_accuracy_pct'].mean():.2f}%"
    )

    print("\n================ FINAL UNSEEN P06 EVALUATION ================")
    print("Frozen RF  :", rf_p06_metrics)
    print("Baseline IF:", if_p06_metrics)
    print("\nSaved all outputs to:", CANDIDATE_DIR)


if __name__ == "__main__":
    main()
