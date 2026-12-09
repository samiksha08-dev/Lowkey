"""Train/evaluate LOWKEY's supervised genuine-vs-impostor SVM candidate.

Evaluation design
-----------------
Genuine training: original owner chronological TRAIN split only (1,159 windows).
Impostor training: old friend dataset only (41 eligible windows).
Threshold calibration: original owner VALIDATION split only (310 windows).
Final evaluation: original owner HOLDOUT (1,127) + newer friend's two sessions
(46 eligible windows). The newer friend is never used for fitting or threshold
selection.

This is an exploratory person-held-out pilot, not proof of generalization to all
unknown impostors. It assumes the old friend and new friend are different people.
It does not change or overwrite the production Isolation Forest or Android files.

Run from the LOWKEY project root:
    python train_model_b_supervised_svm.py
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

BASE = Path(__file__).resolve().parent
MODEL_DIR = BASE / "LOWKEY_PROCESSED" / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

DATASETS = {
    "owner_all": BASE / "LOWKEY_PROCESSED" / "enhanced_features" / "enhanced_ml_features.csv",
    "old_friend_train": BASE / "friend_test_2026-11-12" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_1": BASE / "friend_test_new" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_2": BASE / "friend_test_new" / "session_2" / "enhanced_features" / "enhanced_ml_features.csv",
}

# These are the 18 non-constant features retained by the enhanced OC-SVM
# training run. Keep the feature contract fixed for reproducible comparison.
FEATURES = [
    "tap_count",
    "scroll_count",
    "magnitude_mean",
    "magnitude_std",
    "magnitude_min",
    "magnitude_max",
    "magnitude_rms",
    "tap_intertap_mean_ms",
    "tap_intertap_cv",
    "tap_spatial_dispersion_px",
    "scroll_displacement_mean_px",
    "scroll_displacement_std_px",
    "scroll_vertical_ratio_mean",
    "x_std",
    "y_std",
    "z_std",
    "dynamic_accel_rms",
    "acc_jerk_rms",
]

BASELINE_FEATURES = [
    "tap_count",
    "scroll_count",
    "magnitude_mean",
    "magnitude_std",
    "magnitude_min",
    "magnitude_max",
    "magnitude_rms",
]

EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
MIN_ACCEL_SAMPLES = 30
OWNER_REJECTION_TARGET = 0.05

# Conservative, fixed RBF SVM baseline. Do not search over parameters on the
# tiny impostor test set.
SVM_C = 1.0
SVM_GAMMA = "scale"
RANDOM_STATE = 42


def parse_boolean(series: pd.Series, label: str) -> pd.Series:
    if series.dtype == bool:
        return series
    parsed = series.astype(str).str.strip().str.lower().map(
        {"true": True, "false": False, "1": True, "0": False}
    )
    if parsed.isna().any():
        raise ValueError(f"{label} has unrecognized is_eligible values")
    return parsed.astype(bool)


def load_features(label: str, path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing {label} enhanced features: {path}")
    frame = pd.read_csv(path)
    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *FEATURES}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")

    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} contains invalid timestamp_ist values")
    frame["is_eligible"] = parse_boolean(frame["is_eligible"], label)

    for column in FEATURES + ["acc_sample_count"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")

    frame = frame.sort_values("timestamp_ist").reset_index(drop=True)
    if frame["timestamp_ist"].duplicated().any():
        raise ValueError(f"{label} contains duplicate window timestamps")

    eligible = frame.loc[frame["is_eligible"]]
    matrix = eligible[FEATURES].to_numpy(dtype=np.float64)
    if len(eligible) and not np.isfinite(matrix).all():
        raise ValueError(f"{label} has non-finite feature values in eligible rows")
    if len(eligible) and (eligible["acc_sample_count"] < MIN_ACCEL_SAMPLES).any():
        raise ValueError(f"{label} has eligible windows with fewer than {MIN_ACCEL_SAMPLES} accelerometer samples")
    return frame


def split_owner(owner: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    eligible = owner.loc[owner["is_eligible"]].copy()
    eligible["_date"] = eligible["timestamp_ist"].dt.date
    day28 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-28").date()]
    day29 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-29").date()].sort_values("timestamp_ist")
    day30 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-30").date()]
    cut = int(len(day29) * 0.70)
    train = pd.concat([day28, day29.iloc[:cut]], ignore_index=True)
    validation = day29.iloc[cut:].copy()
    holdout = day30.copy()
    return train, validation, holdout


def evaluate_scores(
    dataset: str,
    scores: np.ndarray,
    threshold: float,
    expected_class: str,
) -> dict:
    # SVC decision score is positive toward class 1 (IMPOSTOR).
    predicted_impostor = scores > threshold
    count = int(len(scores))
    detected = int(predicted_impostor.sum())
    accepted = count - detected
    result = {
        "dataset": dataset,
        "expected_class": expected_class,
        "windows": count,
        "predicted_impostor": detected,
        "predicted_genuine": accepted,
        "impostor_score_threshold": float(threshold),
        "predicted_impostor_rate_percent": round(100.0 * detected / count, 4) if count else None,
    }
    if expected_class == "GENUINE":
        result["genuine_false_rejection_percent"] = result["predicted_impostor_rate_percent"]
    elif expected_class == "IMPOSTOR":
        result["impostor_detection_percent"] = result["predicted_impostor_rate_percent"]
        result["impostor_false_acceptance_percent"] = round(100.0 * accepted / count, 4) if count else None
    return result


def main() -> None:
    print("[1/7] Loading enhanced feature datasets...")
    frames = {name: load_features(name, path) for name, path in DATASETS.items()}

    owner_train, owner_val, owner_holdout = split_owner(frames["owner_all"])
    split_counts = {
        "train": int(len(owner_train)),
        "validation": int(len(owner_val)),
        "holdout": int(len(owner_holdout)),
    }
    print("Owner chronological split:", split_counts)
    if split_counts != EXPECTED_SPLIT:
        raise ValueError(
            f"Owner split mismatch. Expected {EXPECTED_SPLIT}; found {split_counts}. "
            "Stopping to preserve the established evaluation protocol."
        )

    old_friend = frames["old_friend_train"].loc[frames["old_friend_train"]["is_eligible"]].copy()
    new_friend_1 = frames["new_friend_session_1"].loc[frames["new_friend_session_1"]["is_eligible"]].copy()
    new_friend_2 = frames["new_friend_session_2"].loc[frames["new_friend_session_2"]["is_eligible"]].copy()
    new_friend_test = pd.concat([new_friend_1, new_friend_2], ignore_index=True)

    if len(old_friend) < 20:
        raise ValueError(f"Only {len(old_friend)} old-friend windows; refusing a supervised pilot below 20 windows.")
    if len(new_friend_test) == 0 or len(owner_holdout) == 0:
        raise ValueError("The held-out test datasets must not be empty.")

    # Confirm all selected columns carry information in genuine training data.
    constant = [name for name in FEATURES if owner_train[name].nunique(dropna=False) <= 1]
    if constant:
        raise ValueError(
            "The fixed feature contract has owner-training constant features: "
            + ", ".join(constant)
            + ". Re-audit features before training rather than changing the contract silently."
        )

    print(f"Genuine training windows : {len(owner_train)}")
    print(f"Impostor training windows: {len(old_friend)} (old friend)")
    print(f"Genuine validation       : {len(owner_val)}")
    print(f"Genuine final holdout    : {len(owner_holdout)}")
    print(f"Impostor final test      : {len(new_friend_test)} (new friend sessions)")
    print("Using features:", ", ".join(FEATURES))
    print("\nNOTE: The new friend must be a different participant from the old friend for this to be a person-held-out test.")

    # Fit the scaler and classifier only on owner train + old-friend train.
    # Owner validation, owner holdout and new friend are held out from fitting.
    X_train = pd.concat(
        [owner_train[FEATURES], old_friend[FEATURES]], ignore_index=True
    )
    y_train = np.concatenate([
        np.zeros(len(owner_train), dtype=np.int64),
        np.ones(len(old_friend), dtype=np.int64),
    ])

    print("\n[2/7] Fitting StandardScaler + class-balanced RBF SVM...")
    pipeline = Pipeline([
        ("scaler", StandardScaler()),
        ("classifier", SVC(
            kernel="rbf",
            C=SVM_C,
            gamma=SVM_GAMMA,
            class_weight="balanced",
            probability=False,
            random_state=RANDOM_STATE,
            cache_size=512,
        )),
    ])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        pipeline.fit(X_train, y_train)
        for item in caught:
            print("TRAINING WARNING:", str(item.message))

    classifier = pipeline.named_steps["classifier"]
    if list(classifier.classes_) != [0, 1]:
        raise RuntimeError(f"Unexpected class order from SVC: {classifier.classes_}")

    print("[3/7] Calibrating impostor-score threshold on owner validation only...")
    val_scores = pipeline.decision_function(owner_val[FEATURES]).reshape(-1)
    # Larger SVC decision scores lean toward class 1 (IMPOSTOR). Setting the
    # threshold at the 95th percentile of genuine validation aims for 5% FRR.
    threshold = float(np.percentile(val_scores, (1.0 - OWNER_REJECTION_TARGET) * 100.0))

    print("[4/7] Evaluating on the untouched owner holdout and new friend sessions...")
    owner_holdout_scores = pipeline.decision_function(owner_holdout[FEATURES]).reshape(-1)
    friend_old_train_scores = pipeline.decision_function(old_friend[FEATURES]).reshape(-1)
    friend_1_scores = pipeline.decision_function(new_friend_1[FEATURES]).reshape(-1)
    friend_2_scores = pipeline.decision_function(new_friend_2[FEATURES]).reshape(-1)
    friend_combined_scores = pipeline.decision_function(new_friend_test[FEATURES]).reshape(-1)

    results = [
        evaluate_scores("owner_validation_calibration", val_scores, threshold, "GENUINE"),
        evaluate_scores("owner_holdout", owner_holdout_scores, threshold, "GENUINE"),
        evaluate_scores("new_friend_session_1", friend_1_scores, threshold, "IMPOSTOR"),
        evaluate_scores("new_friend_session_2", friend_2_scores, threshold, "IMPOSTOR"),
        evaluate_scores("new_friend_sessions_combined", friend_combined_scores, threshold, "IMPOSTOR"),
    ]

    # Window-level metrics on the predefined final evaluation set. Windows are
    # correlated, so these are descriptive for this pilot only.
    y_test = np.concatenate([
        np.zeros(len(owner_holdout), dtype=np.int64),
        np.ones(len(new_friend_test), dtype=np.int64),
    ])
    test_scores = np.concatenate([owner_holdout_scores, friend_combined_scores])
    test_predictions = (test_scores > threshold).astype(np.int64)
    tn = int(((y_test == 0) & (test_predictions == 0)).sum())
    fp = int(((y_test == 0) & (test_predictions == 1)).sum())
    fn = int(((y_test == 1) & (test_predictions == 0)).sum())
    tp = int(((y_test == 1) & (test_predictions == 1)).sum())
    try:
        auc = float(roc_auc_score(y_test, test_scores))
    except ValueError:
        auc = None
    balanced_acc = float(balanced_accuracy_score(y_test, test_predictions))

    print("\n========== SUPERVISED RBF SVM RESULTS ==========")
    print("Threshold (95th percentile of genuine validation scores):", threshold)
    for item in results:
        print(
            f"{item['dataset']:34s} windows={item['windows']:4d} "
            f"predicted_impostor={item['predicted_impostor']:4d} "
            f"rate={item['predicted_impostor_rate_percent']:7.2f}%"
        )
    print("\n========== FINAL HELD-OUT EVALUATION ==========")
    print(f"TP (impostor correctly detected): {tp}")
    print(f"FN (impostor accepted as genuine): {fn}")
    print(f"FP (genuine owner rejected): {fp}")
    print(f"TN (genuine owner accepted): {tn}")
    print("Owner holdout false-rejection rate:", round(100.0 * fp / (fp + tn), 2), "%")
    print("New-friend false-acceptance rate:", round(100.0 * fn / (fn + tp), 2), "%")
    print("Balanced accuracy:", round(100.0 * balanced_acc, 2), "%")
    print("ROC-AUC (descriptive window-level):", round(auc, 4) if auc is not None else "N/A")

    # Compare the same evaluation windows with current production Isolation Forest.
    print("\n[5/7] Comparing the same held-out rows with production Isolation Forest...")
    baseline_path = MODEL_DIR / "lowkey_model_b_magnitude.joblib"
    if not baseline_path.exists():
        raise FileNotFoundError(f"Production baseline bundle not found: {baseline_path}")
    baseline = joblib.load(baseline_path)
    required_keys = {"model", "scaler", "feature_names", "anomaly_threshold"}
    if not isinstance(baseline, dict) or not required_keys.issubset(baseline):
        raise ValueError("Production Isolation Forest bundle has an unexpected structure")

    def baseline_scores(frame: pd.DataFrame) -> np.ndarray:
        # Keep a DataFrame here because the original scaler was fitted with
        # feature names; this also avoids sklearn's feature-name warning.
        base_x = frame[list(baseline["feature_names"])].astype("float64")
        base_scaled = baseline["scaler"].transform(base_x)
        return baseline["model"].score_samples(base_scaled).reshape(-1)

    base_owner_scores = baseline_scores(owner_holdout)
    base_friend_scores = baseline_scores(new_friend_test)
    base_threshold = float(baseline["anomaly_threshold"])
    base_owner_flags = base_owner_scores < base_threshold
    base_friend_flags = base_friend_scores < base_threshold
    base_owner_frr = float(base_owner_flags.mean() * 100.0)
    base_friend_detection = float(base_friend_flags.mean() * 100.0)
    print("Isolation Forest owner holdout FRR:", round(base_owner_frr, 2), "%")
    print("Isolation Forest new-friend detection:", round(base_friend_detection, 2), "%")
    print("Supervised SVM owner holdout FRR:", round(100.0 * fp / (fp + tn), 2), "%")
    print("Supervised SVM new-friend detection:", round(100.0 * tp / (tp + fn), 2), "%")

    print("\n[6/7] Saving separate candidate files...")
    score_parts = []
    for name, frame, scores, expected in [
        ("owner_validation_calibration", owner_val, val_scores, "GENUINE"),
        ("owner_holdout", owner_holdout, owner_holdout_scores, "GENUINE"),
        ("old_friend_training_resubstitution_NOT_EVALUATION", old_friend, friend_old_train_scores, "IMPOSTOR_TRAINING"),
        ("new_friend_session_1", new_friend_1, friend_1_scores, "IMPOSTOR"),
        ("new_friend_session_2", new_friend_2, friend_2_scores, "IMPOSTOR"),
    ]:
        flags = scores > threshold
        score_parts.append(pd.DataFrame({
            "dataset": name,
            "timestamp_ist": frame["timestamp_ist"].astype(str).to_numpy(),
            "expected_label": expected,
            "impostor_decision_score": scores,
            "predicted_label": np.where(flags, "IMPOSTOR", "GENUINE"),
            "predicted_impostor": flags,
            "threshold": threshold,
        }))
    scored_path = MODEL_DIR / "model_b_supervised_svm_candidate_scores.csv"
    pd.concat(score_parts, ignore_index=True).to_csv(scored_path, index=False)

    candidate = {
        "pipeline": pipeline,
        "feature_names": FEATURES,
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "impostor_score_threshold": threshold,
        "score_rule": "decision_function > threshold means IMPOSTOR",
        "algorithm": "Supervised RBF SVM",
        "parameters": {
            "kernel": "rbf",
            "C": SVM_C,
            "gamma": SVM_GAMMA,
            "class_weight": "balanced",
            "probability": False,
        },
        "training_counts": {
            "genuine_owner_windows": int(len(owner_train)),
            "impostor_old_friend_windows": int(len(old_friend)),
        },
        "owner_split_counts": split_counts,
        "threshold_calibration": "95th percentile of genuine-owner validation decision_function scores",
        "window_seconds": 10,
        "minimum_accelerometer_samples": MIN_ACCEL_SAMPLES,
        "not_production": True,
    }
    candidate_path = MODEL_DIR / "model_b_supervised_svm_candidate.joblib"
    joblib.dump(candidate, candidate_path)

    summary = {
        "algorithm": "Supervised RBF SVM",
        "features": FEATURES,
        "parameters": candidate["parameters"],
        "class_mapping": candidate["class_mapping"],
        "training_counts": candidate["training_counts"],
        "owner_split_counts": split_counts,
        "threshold": threshold,
        "threshold_calibration": candidate["threshold_calibration"],
        "results": results,
        "final_holdout_confusion_matrix": {"TP": tp, "FN": fn, "FP": fp, "TN": tn},
        "final_holdout_metrics": {
            "owner_false_rejection_rate_percent": 100.0 * fp / (fp + tn),
            "new_friend_false_acceptance_rate_percent": 100.0 * fn / (fn + tp),
            "balanced_accuracy_percent": 100.0 * balanced_acc,
            "roc_auc_window_level_descriptive": auc,
        },
        "baseline_isolation_forest": {
            "owner_holdout_false_rejection_rate_percent": base_owner_frr,
            "new_friend_detection_rate_percent": base_friend_detection,
        },
        "limitations": [
            "Only one old friend is used as impostor training data and only one new friend is used in the held-out pilot test.",
            "The new friend must be a different person from the old friend for this to assess participant holdout.",
            "10-second windows within a session are temporally correlated and are not independent trials.",
            "The old friend training data contains very few TAP events; the classifier may learn that participant's activity mix rather than general identity characteristics.",
            "A strong result on this pilot would not establish performance against arbitrary unknown impostors.",
            "The threshold is calibrated only from genuine owner validation windows; no friend test windows are used for threshold selection.",
            "This candidate is not exported to ONNX and is not deployed to Android.",
        ],
    }
    summary_path = MODEL_DIR / "model_b_supervised_svm_candidate_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")

    print("[7/7] Candidate saved; production Isolation Forest untouched.")
    print("Candidate joblib:", candidate_path)
    print("Score CSV:", scored_path)
    print("Summary JSON:", summary_path)
    print("\nDo NOT integrate unless the held-out results are convincingly better and review is complete.")


if __name__ == "__main__":
    main()
