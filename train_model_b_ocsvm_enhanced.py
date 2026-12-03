"""Train and evaluate LOWKEY's enhanced RBF One-Class SVM candidate.

This script:
- Uses ONLY genuine-owner chronological training rows to fit StandardScaler + RBF OneClassSVM.
- Uses the existing genuine-owner validation split to calibrate a 5th-percentile threshold.
- Evaluates once on the untouched genuine-owner holdout and existing friend datasets.
- Scores the exact same rows with the existing IsolationForest bundle as a baseline.
- Saves a separate candidate artifact and reports; it never overwrites the deployed Model B.

Run from the Lowkey project root:
    python train_model_b_ocsvm_enhanced.py
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

BASE = Path(__file__).resolve().parent
FEATURE_DIR = BASE / "LOWKEY_PROCESSED" / "enhanced_features"
MODEL_DIR = BASE / "LOWKEY_PROCESSED" / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

DATASETS = {
    "owner_all": FEATURE_DIR / "enhanced_ml_features.csv",
    "old_friend": BASE / "friend_test_2026-11-12" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_1": BASE / "friend_test_new" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_2": BASE / "friend_test_new" / "session_2" / "enhanced_features" / "enhanced_ml_features.csv",
}

# Retain the original seven Model B features and new touch/scroll/motion features.
# acc_magnitude_diff_abs_mean is intentionally excluded: it is an un-normalized
# per-sample difference and can change with sensor sampling frequency. The audit
# showed different median accelerometer sample counts (owner 89; friends 62-63).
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
    "tap_duration_mean_ms",
    "tap_spatial_dispersion_px",
    "scroll_duration_mean_ms",
    "scroll_displacement_mean_px",
    "scroll_displacement_std_px",
    "scroll_speed_mean_px_s",
    "scroll_vertical_ratio_mean",
    "x_std",
    "y_std",
    "z_std",
    "dynamic_accel_rms",
    "acc_jerk_rms",
]
EXCLUDED_FEATURES = {
    "acc_magnitude_diff_abs_mean": (
        "Per-sample magnitude difference is not normalized by elapsed time and may be "
        "sensitive to differences in accelerometer sampling frequency."
    )
}

EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
MIN_ACCEL_SAMPLES = 30
CONTAMINATION_TARGET = 0.05
OCSVM_NU = 0.05
OCSVM_GAMMA = "scale"


def load_features(label: str, path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing {label} feature file: {path}")
    frame = pd.read_csv(path)
    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *FEATURES}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} missing required columns: {missing}")

    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} contains invalid timestamps")

    eligible = frame["is_eligible"]
    if eligible.dtype == object:
        eligible = eligible.astype(str).str.strip().str.lower().map(
            {"true": True, "false": False, "1": True, "0": False}
        )
    if eligible.isna().any():
        raise ValueError(f"{label} contains unrecognized is_eligible values")
    frame["is_eligible"] = eligible.astype(bool)

    for col in FEATURES + ["acc_sample_count"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")

    frame = frame.sort_values("timestamp_ist").reset_index(drop=True)
    if frame["timestamp_ist"].duplicated().any():
        raise ValueError(f"{label} contains duplicate window timestamps")

    good = frame.loc[frame["is_eligible"]]
    matrix = good[FEATURES].to_numpy(dtype=float)
    if len(good) and not np.isfinite(matrix).all():
        raise ValueError(f"{label} has non-finite model features in eligible rows")
    if len(good) and (good["acc_sample_count"] < MIN_ACCEL_SAMPLES).any():
        raise ValueError(f"{label} has eligible rows below minimum accelerometer samples")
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


def select_nonconstant_features(train: pd.DataFrame) -> list[str]:
    # This filter only uses owner training data, never validation, holdout or friends.
    kept = [name for name in FEATURES if train[name].nunique(dropna=False) > 1]
    removed = [name for name in FEATURES if name not in kept]
    if removed:
        print("Training-constant features excluded:", ", ".join(removed))
    if len(kept) < 5:
        raise ValueError(f"Only {len(kept)} non-constant features remain; refusing to train.")
    return kept


def score_metrics(label: str, scores: np.ndarray, threshold: float, role: str) -> dict:
    flags = scores < threshold
    anomaly_rate = float(flags.mean()) if len(flags) else float("nan")
    result = {
        "dataset": label,
        "role": role,
        "windows": int(len(scores)),
        "anomalous_windows": int(flags.sum()),
        "anomaly_rate_percent": round(anomaly_rate * 100, 4),
    }
    if role == "genuine":
        result["genuine_rejection_rate_percent"] = round(anomaly_rate * 100, 4)
    elif role == "impostor_pilot":
        result["impostor_detection_rate_percent"] = round(anomaly_rate * 100, 4)
        result["false_acceptance_rate_percent"] = round((1.0 - anomaly_rate) * 100, 4)
    return result


def main() -> None:
    print("[1/6] Loading enhanced feature datasets...")
    frames = {name: load_features(name, path) for name, path in DATASETS.items()}
    owner_train, owner_val, owner_holdout = split_owner(frames["owner_all"])

    split_counts = {
        "train": len(owner_train),
        "validation": len(owner_val),
        "holdout": len(owner_holdout),
    }
    print("Owner chronological split:", split_counts)
    if split_counts != EXPECTED_SPLIT:
        raise ValueError(
            f"Owner split mismatch. Expected {EXPECTED_SPLIT}, found {split_counts}. "
            "Stopping rather than changing the established evaluation split."
        )

    feature_names = select_nonconstant_features(owner_train)
    print(f"Using {len(feature_names)} enhanced features:")
    print(", ".join(feature_names))

    X_train = owner_train[feature_names].to_numpy(dtype=np.float64)
    X_val = owner_val[feature_names].to_numpy(dtype=np.float64)
    X_holdout = owner_holdout[feature_names].to_numpy(dtype=np.float64)

    print("\n[2/6] Fitting scaler on owner training data only...")
    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_val_scaled = scaler.transform(X_val)
    X_holdout_scaled = scaler.transform(X_holdout)

    print("[3/6] Training RBF One-Class SVM...")
    model = OneClassSVM(
        kernel="rbf",
        nu=OCSVM_NU,
        gamma=OCSVM_GAMMA,
        cache_size=512,
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model.fit(X_train_scaled)
        for warning in caught:
            print("MODEL WARNING:", str(warning.message))
    if getattr(model, "fit_status_", 0) != 0:
        raise RuntimeError("One-Class SVM did not converge cleanly (fit_status_ != 0).")

    print("[4/6] Calibrating threshold on genuine validation data...")
    val_scores = model.decision_function(X_val_scaled).reshape(-1)
    threshold = float(np.percentile(val_scores, CONTAMINATION_TARGET * 100))
    holdout_scores = model.decision_function(X_holdout_scaled).reshape(-1)

    # Score existing datasets using exactly the same candidate feature columns.
    all_results: list[dict] = []
    candidate_score_frames: list[pd.DataFrame] = []

    def add_candidate_scores(name: str, source: pd.DataFrame, role: str) -> None:
        eligible = source.loc[source["is_eligible"]].copy()
        x = eligible[feature_names].to_numpy(dtype=np.float64)
        x_scaled = scaler.transform(x)
        scores = model.decision_function(x_scaled).reshape(-1)
        metrics = score_metrics(name, scores, threshold, role)
        all_results.append(metrics)
        scored = pd.DataFrame({
            "dataset": name,
            "timestamp_ist": eligible["timestamp_ist"].astype(str),
            "ocsvm_decision_score": scores,
            "ocsvm_predicted_anomaly": scores < threshold,
            "is_eligible": True,
        })
        candidate_score_frames.append(scored)

    # Validation and holdout are separately scored against the fixed threshold.
    add_candidate_scores("owner_validation", owner_val, "genuine")
    add_candidate_scores("owner_holdout", owner_holdout, "genuine")
    for friend_name in ["old_friend", "new_friend_session_1", "new_friend_session_2"]:
        add_candidate_scores(friend_name, frames[friend_name], "impostor_pilot")

    new_friend = pd.concat([
        frames["new_friend_session_1"].loc[frames["new_friend_session_1"]["is_eligible"]],
        frames["new_friend_session_2"].loc[frames["new_friend_session_2"]["is_eligible"]],
    ], ignore_index=True)
    add_candidate_scores("new_friend_sessions_combined", new_friend, "impostor_pilot")

    # Direct baseline: score the same eligible rows with the existing Model B bundle.
    print("[5/6] Scoring the same windows with existing Isolation Forest baseline...")
    baseline_path = MODEL_DIR / "lowkey_model_b_magnitude.joblib"
    if not baseline_path.exists():
        raise FileNotFoundError(f"Existing Isolation Forest bundle not found: {baseline_path}")
    baseline = joblib.load(baseline_path)
    required_baseline_keys = {"model", "scaler", "feature_names", "anomaly_threshold"}
    if not isinstance(baseline, dict) or not required_baseline_keys.issubset(baseline):
        raise ValueError("Existing Model B bundle has an unexpected structure.")

    baseline_metrics: list[dict] = []
    baseline_score_frames: list[pd.DataFrame] = []
    for name, source, role in [
        ("owner_validation", owner_val, "genuine"),
        ("owner_holdout", owner_holdout, "genuine"),
        ("old_friend", frames["old_friend"], "impostor_pilot"),
        ("new_friend_session_1", frames["new_friend_session_1"], "impostor_pilot"),
        ("new_friend_session_2", frames["new_friend_session_2"], "impostor_pilot"),
        ("new_friend_sessions_combined", new_friend, "impostor_pilot"),
    ]:
        eligible = source.loc[source["is_eligible"]].copy()
        base_features = list(baseline["feature_names"])
        missing_base = sorted(set(base_features) - set(eligible.columns))
        if missing_base:
            raise ValueError(f"{name} missing baseline features: {missing_base}")
        base_x = eligible[base_features].to_numpy(dtype=np.float64)
        base_scores = baseline["model"].score_samples(
            baseline["scaler"].transform(base_x)
        ).reshape(-1)
        item = score_metrics(name, base_scores, float(baseline["anomaly_threshold"]), role)
        item["model"] = "existing_isolation_forest"
        baseline_metrics.append(item)
        scored = pd.DataFrame({
            "dataset": name,
            "timestamp_ist": eligible["timestamp_ist"].astype(str),
            "isolation_forest_score": base_scores,
            "isolation_forest_predicted_anomaly": base_scores < float(baseline["anomaly_threshold"]),
        })
        # Merge on dataset and timestamp; scores are produced for the same rows.
        baseline_score_frames.append(scored)

    print("\n========== CANDIDATE RESULTS: RBF ONE-CLASS SVM ==========")
    print("Threshold (5th percentile of genuine validation):", threshold)
    for item in all_results:
        print(
            f"{item['dataset']:32s} windows={item['windows']:4d} "
            f"anomalous={item['anomalous_windows']:4d} "
            f"rate={item['anomaly_rate_percent']:7.2f}%"
        )

    print("\n========== BASELINE RESULTS: EXISTING ISOLATION FOREST ==========")
    for item in baseline_metrics:
        print(
            f"{item['dataset']:32s} windows={item['windows']:4d} "
            f"anomalous={item['anomalous_windows']:4d} "
            f"rate={item['anomaly_rate_percent']:7.2f}%"
        )

    # Candidate bundle is separate from the current production Model B files.
    candidate_bundle = {
        "model": model,
        "scaler": scaler,
        "feature_names": feature_names,
        "anomaly_threshold": threshold,
        "score_rule": "decision_function < threshold means anomalous",
        "algorithm": "RBF One-Class SVM",
        "kernel": "rbf",
        "nu": OCSVM_NU,
        "gamma": OCSVM_GAMMA,
        "window_seconds": 10,
        "minimum_accelerometer_samples": MIN_ACCEL_SAMPLES,
        "threshold_calibration": "5th percentile of genuine-owner validation decision_function scores",
        "excluded_features": EXCLUDED_FEATURES,
    }
    candidate_path = MODEL_DIR / "model_b_ocsvm_enhanced_candidate.joblib"
    joblib.dump(candidate_bundle, candidate_path)

    metrics_frame = pd.DataFrame(all_results)
    baseline_frame = pd.DataFrame(baseline_metrics)
    candidate_scores = pd.concat(candidate_score_frames, ignore_index=True, sort=False)
    baseline_scores = pd.concat(baseline_score_frames, ignore_index=True, sort=False)
    output_scores = candidate_scores.merge(
        baseline_scores, on=["dataset", "timestamp_ist"], how="outer", validate="one_to_one"
    )
    scores_path = MODEL_DIR / "model_b_ocsvm_enhanced_candidate_scores.csv"
    output_scores.to_csv(scores_path, index=False)

    summary = {
        "algorithm": "RBF One-Class SVM",
        "features": feature_names,
        "excluded_features": EXCLUDED_FEATURES,
        "parameters": {"kernel": "rbf", "nu": OCSVM_NU, "gamma": OCSVM_GAMMA},
        "training_validation_holdout_split": split_counts,
        "threshold": threshold,
        "threshold_rule": "decision_function < threshold means anomalous",
        "threshold_calibration": "5th percentile of genuine-owner validation scores",
        "candidate_metrics": all_results,
        "baseline_metrics": baseline_metrics,
        "limitations": [
            "Friend datasets represent only two short collections from a very small number of impostor participants.",
            "Adjacent 10-second windows are temporally correlated and are not independent trials.",
            "Validation and holdout owner distributions show behavioural drift relative to training.",
            "These results are exploratory and do not establish population-level authentication performance.",
            "The candidate is not deployed to Android by this script.",
        ],
    }
    summary_path = MODEL_DIR / "model_b_ocsvm_enhanced_candidate_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n[6/6] Candidate saved without changing production Model B.")
    print("Candidate joblib:", candidate_path)
    print("Score CSV:", scores_path)
    print("Summary JSON:", summary_path)
    print("\nDo NOT integrate this candidate into Android until results and ONNX parity are reviewed.")


if __name__ == "__main__":
    main()
