"""Train/evaluate LOWKEY supervised Random Forest candidate.

Purpose
-------
Test a supervised Genuine-vs-Impostor classifier as a separate candidate.
The production Isolation Forest and Android assets are never overwritten.

Evaluation design
-----------------
Genuine training: existing chronological owner TRAIN split only (expected 1,159).
Impostor training: November 12 old-friend dataset only (currently 41 eligible windows).
Threshold calibration: owner VALIDATION split only (expected 310 windows), targeting
approximately 5% genuine-owner rejection.
Final evaluation: owner HOLDOUT (expected 1,127) and two newer friend sessions
(currently 23 + 23 eligible windows).

IMPORTANT
---------
This is a small exploratory pilot. It assumes the old friend used for training and
new friend used for testing are different people. The script asks for confirmation.
If they are the same person or the identity relationship is unknown, the results are
NOT a person-held-out generalization test. Adjacent windows are correlated; window
metrics are descriptive, not independent-sample population estimates.

Run from the LOWKEY project root:
    python train_model_b_random_forest.py
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, roc_auc_score

BASE = Path(__file__).resolve().parent
MODEL_DIR = BASE / "LOWKEY_PROCESSED" / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

DATASETS = {
    "owner_all": BASE / "LOWKEY_PROCESSED" / "enhanced_features" / "enhanced_ml_features.csv",
    "old_friend_train": BASE / "friend_test_2026-11-12" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_1": BASE / "friend_test_new" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
    "new_friend_session_2": BASE / "friend_test_new" / "session_2" / "enhanced_features" / "enhanced_ml_features.csv",
}

# All enhanced features are considered initially. Features constant across the
# combined training data are removed. A feature constant only for the owner but
# varying for the impostor is retained because that difference may be informative.
ALL_FEATURES = [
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
    "acc_magnitude_diff_abs_mean",
    "acc_jerk_rms",
]

EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
MIN_ACCEL_SAMPLES = 30
OWNER_REJECTION_TARGET = 0.05
RANDOM_STATE = 42

# Deliberately constrained forest to reduce memorization on the small impostor
# training set. Balanced subsampling compensates for class-count imbalance.
RF_PARAMS = {
    "n_estimators": 500,
    "criterion": "gini",
    "max_depth": 8,
    "min_samples_leaf": 3,
    "max_features": "sqrt",
    "class_weight": "balanced_subsample",
    "bootstrap": True,
    "random_state": RANDOM_STATE,
    "n_jobs": -1,
}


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
    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *ALL_FEATURES}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")

    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} contains invalid timestamp_ist values")
    frame["is_eligible"] = parse_boolean(frame["is_eligible"], label)

    for column in ALL_FEATURES + ["acc_sample_count"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")

    frame = frame.sort_values("timestamp_ist").reset_index(drop=True)
    if frame["timestamp_ist"].duplicated().any():
        raise ValueError(f"{label} contains duplicate window timestamps")

    eligible = frame.loc[frame["is_eligible"]]
    if len(eligible):
        values = eligible[ALL_FEATURES].to_numpy(dtype=np.float64)
        if not np.isfinite(values).all():
            raise ValueError(f"{label} has non-finite feature values in eligible rows")
        if (eligible["acc_sample_count"] < MIN_ACCEL_SAMPLES).any():
            raise ValueError(
                f"{label} has eligible windows with fewer than {MIN_ACCEL_SAMPLES} accelerometer samples"
            )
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


def metric_row(name: str, probabilities: np.ndarray, threshold: float, expected: str) -> dict:
    predicted_impostor = probabilities >= threshold
    count = int(len(probabilities))
    detected = int(predicted_impostor.sum())
    accepted = count - detected
    rate = 100.0 * detected / count if count else float("nan")
    row = {
        "dataset": name,
        "expected_class": expected,
        "windows": count,
        "predicted_impostor": detected,
        "predicted_genuine": accepted,
        "impostor_probability_threshold": float(threshold),
        "predicted_impostor_rate_percent": round(rate, 4) if count else None,
    }
    if expected == "GENUINE":
        row["genuine_false_rejection_percent"] = round(rate, 4) if count else None
    elif expected == "IMPOSTOR":
        row["impostor_detection_percent"] = round(rate, 4) if count else None
        row["impostor_false_acceptance_percent"] = round(100.0 * accepted / count, 4) if count else None
    return row


def score_baseline(frame: pd.DataFrame, bundle: dict) -> np.ndarray:
    names = list(bundle["feature_names"])
    missing = sorted(set(names) - set(frame.columns))
    if missing:
        raise ValueError(f"Enhanced data is missing baseline Isolation Forest features: {missing}")
    base_x = frame[names].astype("float64")
    scaled = bundle["scaler"].transform(base_x)
    return bundle["model"].score_samples(scaled).reshape(-1)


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
    friend_1 = frames["new_friend_session_1"].loc[frames["new_friend_session_1"]["is_eligible"]].copy()
    friend_2 = frames["new_friend_session_2"].loc[frames["new_friend_session_2"]["is_eligible"]].copy()
    friend_test = pd.concat([friend_1, friend_2], ignore_index=True)

    if len(old_friend) < 20:
        raise ValueError(f"Only {len(old_friend)} old-friend windows; refusing a supervised pilot below 20 windows.")
    if len(friend_test) == 0 or len(owner_holdout) == 0 or len(owner_val) == 0:
        raise ValueError("Validation and final test datasets must not be empty.")

    print(f"Genuine training windows : {len(owner_train)}")
    print(f"Impostor training windows: {len(old_friend)} (old friend)")
    print(f"Genuine validation       : {len(owner_val)}")
    print(f"Genuine final holdout    : {len(owner_holdout)}")
    print(f"Impostor final test      : {len(friend_test)} (new friend sessions)")

    identity_answer = input(
        "Are the Nov 12 old friend and Nov 19-20 new friend DIFFERENT people? Type YES or NO: "
    ).strip().upper()
    if identity_answer not in {"YES", "NO"}:
        raise ValueError("Please answer YES or NO so the evaluation can be labelled correctly.")
    person_separated = identity_answer == "YES"
    if person_separated:
        print("Identity check: different participants confirmed; new friend is person-held-out from fitting.")
    else:
        print("IDENTITY WARNING: participants are the same; friend results are NOT unseen-person generalization results.")

    # Training includes only owner TRAIN + old-friend training windows.
    X_train = pd.concat([owner_train[ALL_FEATURES], old_friend[ALL_FEATURES]], ignore_index=True)
    y_train = np.concatenate([
        np.zeros(len(owner_train), dtype=np.int64),
        np.ones(len(old_friend), dtype=np.int64),
    ])

    # Drop features constant across the combined supervised training rows only.
    # This preserves a feature if it is useful for separating the two classes.
    feature_variance = X_train.nunique(dropna=False)
    features = [name for name in ALL_FEATURES if feature_variance[name] > 1]
    removed = [name for name in ALL_FEATURES if name not in features]
    if len(features) < 5:
        raise ValueError(f"Only {len(features)} non-constant training features remain; refusing to train.")
    X_train = X_train[features].astype(np.float64)

    if not np.isfinite(X_train.to_numpy()).all():
        raise ValueError("Training matrix contains non-finite values.")
    if set(np.unique(y_train)) != {0, 1}:
        raise ValueError("Both Genuine (0) and Impostor (1) classes must be present.")

    print("\n[2/7] Preparing supervised training matrix...")
    print("Class mapping: Genuine=0, Impostor=1")
    print("Training class counts:", {"genuine": int((y_train == 0).sum()), "impostor": int((y_train == 1).sum())})
    print("Selected features:", len(features))
    print(", ".join(features))
    if removed:
        print("Constant-across-training features excluded:", ", ".join(removed))

    print("\n[3/7] Training constrained class-balanced Random Forest...")
    model = RandomForestClassifier(**RF_PARAMS)
    model.fit(X_train, y_train)
    if list(model.classes_) != [0, 1]:
        raise RuntimeError(f"Unexpected Random Forest class order: {model.classes_}")

    def impostor_probability(frame: pd.DataFrame) -> np.ndarray:
        return model.predict_proba(frame[features].astype(np.float64))[:, 1]

    print("[4/7] Calibrating threshold on genuine-owner validation only...")
    val_prob = impostor_probability(owner_val)
    threshold = float(np.percentile(val_prob, (1.0 - OWNER_REJECTION_TARGET) * 100.0))

    print("[5/7] Evaluating untouched owner holdout and new-friend sessions...")
    holdout_prob = impostor_probability(owner_holdout)
    old_train_prob = impostor_probability(old_friend)
    friend_1_prob = impostor_probability(friend_1)
    friend_2_prob = impostor_probability(friend_2)
    friend_prob = impostor_probability(friend_test)

    result_rows = [
        metric_row("owner_validation_calibration", val_prob, threshold, "GENUINE"),
        metric_row("owner_holdout", holdout_prob, threshold, "GENUINE"),
        metric_row("new_friend_session_1", friend_1_prob, threshold, "IMPOSTOR"),
        metric_row("new_friend_session_2", friend_2_prob, threshold, "IMPOSTOR"),
        metric_row("new_friend_sessions_combined", friend_prob, threshold, "IMPOSTOR"),
    ]

    y_test = np.concatenate([
        np.zeros(len(owner_holdout), dtype=np.int64),
        np.ones(len(friend_test), dtype=np.int64),
    ])
    test_prob = np.concatenate([holdout_prob, friend_prob])
    test_pred = (test_prob >= threshold).astype(np.int64)
    tn = int(((y_test == 0) & (test_pred == 0)).sum())
    fp = int(((y_test == 0) & (test_pred == 1)).sum())
    fn = int(((y_test == 1) & (test_pred == 0)).sum())
    tp = int(((y_test == 1) & (test_pred == 1)).sum())
    owner_frr = 100.0 * fp / (fp + tn) if (fp + tn) else float("nan")
    friend_far = 100.0 * fn / (fn + tp) if (fn + tp) else float("nan")
    balanced_acc = float(balanced_accuracy_score(y_test, test_pred))
    try:
        auc = float(roc_auc_score(y_test, test_prob))
    except ValueError:
        auc = None

    print("\n========== RANDOM FOREST RESULTS ==========")
    print("Impostor probability threshold:", threshold)
    for item in result_rows:
        print(
            f"{item['dataset']:34s} windows={item['windows']:4d} "
            f"predicted_impostor={item['predicted_impostor']:4d} "
            f"rate={item['predicted_impostor_rate_percent'] if item['predicted_impostor_rate_percent'] is not None else 'N/A'}%"
        )
    print("\n========== FINAL HELD-OUT EVALUATION ==========")
    print(f"TP (impostor correctly detected): {tp}")
    print(f"FN (impostor accepted as genuine): {fn}")
    print(f"FP (genuine owner rejected): {fp}")
    print(f"TN (genuine owner accepted): {tn}")
    print(f"Owner holdout false-rejection rate: {owner_frr:.2f}%")
    print(f"New-friend false-acceptance rate: {friend_far:.2f}%")
    print(f"Balanced accuracy: {balanced_acc * 100.0:.2f}%")
    print("ROC-AUC (descriptive window-level):", f"{auc:.4f}" if auc is not None else "N/A")
    print("Person-separated test:", "YES" if person_separated else "NO")
    print("NOTE: 10-second windows are correlated; treat these as pilot metrics.")

    # Compare the identical evaluation windows using the current production model.
    print("\n[6/7] Comparing same held-out windows with existing Isolation Forest...")
    baseline_path = MODEL_DIR / "lowkey_model_b_magnitude.joblib"
    if not baseline_path.exists():
        raise FileNotFoundError(f"Production baseline bundle not found: {baseline_path}")
    baseline = joblib.load(baseline_path)
    required_keys = {"model", "scaler", "feature_names", "anomaly_threshold"}
    if not isinstance(baseline, dict) or not required_keys.issubset(baseline):
        raise ValueError("Production Isolation Forest bundle has an unexpected structure")

    baseline_owner_scores = score_baseline(owner_holdout, baseline)
    baseline_friend_scores = score_baseline(friend_test, baseline)
    baseline_threshold = float(baseline["anomaly_threshold"])
    baseline_owner_frr = 100.0 * float((baseline_owner_scores < baseline_threshold).mean())
    baseline_friend_detection = 100.0 * float((baseline_friend_scores < baseline_threshold).mean())
    rf_friend_detection = 100.0 * float((friend_prob >= threshold).mean())
    print(f"Isolation Forest owner holdout FRR: {baseline_owner_frr:.2f}%")
    print(f"Isolation Forest new-friend detection: {baseline_friend_detection:.2f}%")
    print(f"Random Forest owner holdout FRR: {owner_frr:.2f}%")
    print(f"Random Forest new-friend detection: {rf_friend_detection:.2f}%")

    print("\n[7/7] Saving separate candidate artifacts (production model unchanged)...")
    score_rows = []
    score_sets = [
        ("owner_validation_calibration", owner_val, val_prob, "GENUINE"),
        ("owner_holdout", owner_holdout, holdout_prob, "GENUINE"),
        ("old_friend_training_resubstitution_NOT_EVALUATION", old_friend, old_train_prob, "IMPOSTOR_TRAINING"),
        ("new_friend_session_1", friend_1, friend_1_prob, "IMPOSTOR"),
        ("new_friend_session_2", friend_2, friend_2_prob, "IMPOSTOR"),
    ]
    for name, frame, probs, expected in score_sets:
        flags = probs >= threshold
        score_rows.append(pd.DataFrame({
            "dataset": name,
            "timestamp_ist": frame["timestamp_ist"].astype(str).to_numpy(),
            "expected_label": expected,
            "impostor_probability": probs,
            "predicted_label": np.where(flags, "IMPOSTOR", "GENUINE"),
            "predicted_impostor": flags,
            "threshold": threshold,
        }))
    scores_path = MODEL_DIR / "model_b_random_forest_candidate_scores.csv"
    pd.concat(score_rows, ignore_index=True).to_csv(scores_path, index=False)

    importance = pd.DataFrame({
        "feature": features,
        "importance": model.feature_importances_,
    }).sort_values("importance", ascending=False)
    importance_path = MODEL_DIR / "model_b_random_forest_feature_importance.csv"
    importance.to_csv(importance_path, index=False)

    candidate = {
        "model": model,
        "feature_names": features,
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "impostor_probability_threshold": threshold,
        "score_rule": "predict_proba[:, 1] >= threshold means IMPOSTOR",
        "algorithm": "Supervised Random Forest Classifier",
        "parameters": RF_PARAMS,
        "identity_check": {
            "old_friend_and_new_friend_confirmed_different_people": person_separated,
            "person_held_out_test_valid": person_separated,
        },
        "training_counts": {
            "genuine_owner_windows": int(len(owner_train)),
            "impostor_old_friend_windows": int(len(old_friend)),
        },
        "validation_counts": {"genuine_owner_windows": int(len(owner_val))},
        "test_counts": {
            "genuine_owner_holdout_windows": int(len(owner_holdout)),
            "impostor_new_friend_windows": int(len(friend_test)),
        },
        "features": features,
        "metrics": {
            "owner_holdout_false_rejection_percent": owner_frr,
            "new_friend_false_acceptance_percent": friend_far,
            "balanced_accuracy": balanced_acc,
            "roc_auc_window_level_descriptive": auc,
            "isolation_forest_owner_holdout_frr_percent": baseline_owner_frr,
            "isolation_forest_new_friend_detection_percent": baseline_friend_detection,
        },
        "limitations": [
            "Only one impostor identity is used for fitting in this pilot.",
            "Only one held-out impostor identity is tested if the identity confirmation is YES.",
            "Adjacent 10-second windows are correlated and are not independent participants.",
            "Feature importances are descriptive and do not establish causal identity signals.",
            "This is an experimental candidate and is not deployed to Android.",
        ],
    }

    candidate_path = MODEL_DIR / "model_b_random_forest_candidate.joblib"
    joblib.dump(candidate, candidate_path)

    summary = {
        "algorithm": "Supervised Random Forest Classifier",
        "parameters": RF_PARAMS,
        "features": features,
        "excluded_constant_training_features": removed,
        "owner_split_counts": split_counts,
        "training_counts": candidate["training_counts"],
        "test_counts": candidate["test_counts"],
        "person_separated_test_valid": person_separated,
        "threshold": threshold,
        "results": result_rows,
        "confusion_counts": {"TP": tp, "FN": fn, "FP": fp, "TN": tn},
        "metrics": candidate["metrics"],
        "isolation_forest_baseline": {
            "owner_holdout_frr_percent": baseline_owner_frr,
            "new_friend_detection_percent": baseline_friend_detection,
        },
        "notes": [
            "Threshold calibrated only on genuine owner validation windows.",
            "The new friend datasets were not used for fitting or threshold selection.",
            "Window metrics are exploratory because adjacent windows are correlated.",
            "A person-held-out claim is valid only if the two friend datasets represent different people.",
            "Candidate saved separately; production Isolation Forest unchanged.",
        ],
    }
    summary_path = MODEL_DIR / "model_b_random_forest_candidate_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("Candidate joblib:", candidate_path)
    print("Score CSV:", scores_path)
    print("Feature importance CSV:", importance_path)
    print("Summary JSON:", summary_path)
    print("\nProduction Isolation Forest and Android files were NOT modified.")


if __name__ == "__main__":
    main()
