"""LOWKEY multimodal score-level fusion pilot (touch RF + motion RF).

Trains two independent, constrained RandomForest classifiers:
  * touch branch: tap/scroll dynamics
  * motion branch: accelerometer dynamics

Each branch's impostor probability is calibrated against the genuine-owner
validation distribution using an empirical percentile transform. The two
percentile scores are fused with equal, predeclared weights. The final fused
threshold is calibrated on the owner validation split only (95th percentile).

No production model or Android asset is changed.

Run from the LOWKEY project root:
    python train_model_b_multimodal_fusion.py

This is an exploratory pilot. It assumes the Nov 12 friend (training impostor)
and Nov 19-20 friend (held-out impostor) are different people. A person-held-out
claim is valid only if this is true. Adjacent 10-second windows are correlated.
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import rankdata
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

# Keep modalities separate. acc_magnitude_diff_abs_mean is excluded because
# the earlier audit showed it can be affected by different sampling rates.
TOUCH_FEATURES = [
    "tap_count",
    "tap_intertap_mean_ms",
    "tap_intertap_cv",
    "tap_duration_mean_ms",
    "tap_spatial_dispersion_px",
    "scroll_count",
    "scroll_duration_mean_ms",
    "scroll_displacement_mean_px",
    "scroll_displacement_std_px",
    "scroll_speed_mean_px_s",
    "scroll_vertical_ratio_mean",
]
MOTION_FEATURES = [
    "magnitude_mean",
    "magnitude_std",
    "magnitude_min",
    "magnitude_max",
    "magnitude_rms",
    "x_std",
    "y_std",
    "z_std",
    "dynamic_accel_rms",
    "acc_jerk_rms",
]
ALL_REQUIRED = list(dict.fromkeys(TOUCH_FEATURES + MOTION_FEATURES))
EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
MIN_ACCEL_SAMPLES = 30
OWNER_REJECTION_TARGET = 0.05
RANDOM_STATE = 42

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


def parse_bool(series: pd.Series, label: str) -> pd.Series:
    if series.dtype == bool:
        return series
    values = series.astype(str).str.strip().str.lower().map(
        {"true": True, "false": False, "1": True, "0": False}
    )
    if values.isna().any():
        raise ValueError(f"{label}: unrecognized is_eligible values")
    return values.astype(bool)


def load_frame(label: str, path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing {label} dataset: {path}")
    frame = pd.read_csv(path)
    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *ALL_REQUIRED}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} missing columns: {missing}")
    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} has invalid timestamps")
    frame["is_eligible"] = parse_bool(frame["is_eligible"], label)
    for col in ALL_REQUIRED + ["acc_sample_count"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.sort_values("timestamp_ist").reset_index(drop=True)
    if frame["timestamp_ist"].duplicated().any():
        raise ValueError(f"{label} contains duplicate window timestamps")
    eligible = frame.loc[frame["is_eligible"]]
    if len(eligible):
        vals = eligible[ALL_REQUIRED].to_numpy(dtype=float)
        if not np.isfinite(vals).all():
            raise ValueError(f"{label}: eligible rows contain non-finite feature values")
        if (eligible["acc_sample_count"] < MIN_ACCEL_SAMPLES).any():
            raise ValueError(f"{label}: eligible rows below accelerometer minimum")
    return frame


def split_owner(owner: pd.DataFrame):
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


def choose_nonconstant_features(train_x: pd.DataFrame, candidates: list[str], branch: str) -> list[str]:
    selected = [c for c in candidates if train_x[c].nunique(dropna=False) > 1]
    removed = [c for c in candidates if c not in selected]
    if len(selected) < 2:
        raise ValueError(f"{branch}: fewer than two varying training features remain")
    print(f"{branch} features ({len(selected)}): {', '.join(selected)}")
    if removed:
        print(f"{branch} constant features excluded: {', '.join(removed)}")
    return selected


def fit_branch(name: str, features: list[str], owner_train: pd.DataFrame, impostor_train: pd.DataFrame):
    x_genuine = owner_train[features].astype(float)
    x_impostor = impostor_train[features].astype(float)
    X = pd.concat([x_genuine, x_impostor], ignore_index=True)
    y = np.concatenate([np.zeros(len(x_genuine), dtype=np.int64), np.ones(len(x_impostor), dtype=np.int64)])
    if not np.isfinite(X.to_numpy()).all():
        raise ValueError(f"{name}: non-finite training matrix")
    model = RandomForestClassifier(**RF_PARAMS)
    model.fit(X, y)
    if list(model.classes_) != [0, 1]:
        raise RuntimeError(f"{name}: unexpected class order {model.classes_}")
    return model


def raw_impostor_probability(model, frame: pd.DataFrame, features: list[str]) -> np.ndarray:
    return model.predict_proba(frame[features].astype(float))[:, 1]


def empirical_percentile(reference: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Map larger raw impostor scores to larger genuine-reference percentiles."""
    sorted_ref = np.sort(np.asarray(reference, dtype=float))
    vals = np.asarray(values, dtype=float)
    return np.searchsorted(sorted_ref, vals, side="right") / max(1, len(sorted_ref))


def validation_self_percentile(values: np.ndarray) -> np.ndarray:
    """Use average ranks to avoid each calibration row trivially ranking itself last."""
    values = np.asarray(values, dtype=float)
    return (rankdata(values, method="average") - 0.5) / len(values)


def metric(name: str, expected: str, score: np.ndarray, threshold: float) -> dict:
    flags = score >= threshold
    total = len(score)
    positives = int(flags.sum())
    result = {
        "dataset": name,
        "expected_class": expected,
        "windows": int(total),
        "predicted_impostor": positives,
        "predicted_genuine": int(total - positives),
        "predicted_impostor_percent": round(100.0 * positives / total, 4) if total else None,
    }
    if expected == "GENUINE":
        result["genuine_false_rejection_percent"] = result["predicted_impostor_percent"]
    elif expected == "IMPOSTOR":
        result["impostor_detection_percent"] = result["predicted_impostor_percent"]
        result["impostor_false_acceptance_percent"] = round(100.0 * (total - positives) / total, 4) if total else None
    return result


def main() -> None:
    print("[1/7] Loading enhanced feature datasets...")
    frames = {name: load_frame(name, path) for name, path in DATASETS.items()}
    owner_train, owner_val, owner_holdout = split_owner(frames["owner_all"])
    split_counts = {"train": len(owner_train), "validation": len(owner_val), "holdout": len(owner_holdout)}
    print("Owner chronological split:", split_counts)
    if split_counts != EXPECTED_SPLIT:
        raise ValueError(f"Owner split mismatch: expected {EXPECTED_SPLIT}, found {split_counts}")

    old_friend = frames["old_friend_train"].loc[frames["old_friend_train"]["is_eligible"]].copy()
    friend_1 = frames["new_friend_session_1"].loc[frames["new_friend_session_1"]["is_eligible"]].copy()
    friend_2 = frames["new_friend_session_2"].loc[frames["new_friend_session_2"]["is_eligible"]].copy()
    friend_test = pd.concat([friend_1, friend_2], ignore_index=True)
    if len(old_friend) < 10 or len(friend_test) == 0:
        raise ValueError("Insufficient friend windows for this pilot")

    print("Owner training:", len(owner_train))
    print("Old-friend training:", len(old_friend))
    print("Owner validation:", len(owner_val))
    print("Owner holdout:", len(owner_holdout))
    print("New-friend test:", len(friend_test))
    answer = input("Are the Nov 12 and Nov 19-20 friends DIFFERENT people? Type YES or NO: ").strip().upper()
    if answer not in {"YES", "NO"}:
        raise ValueError("Answer must be YES or NO")
    person_separated = answer == "YES"
    print("Person-separated held-out identity:", "YES" if person_separated else "NO")

    print("\n[2/7] Selecting separate touch and motion feature groups...")
    touch_features = choose_nonconstant_features(
        pd.concat([owner_train[TOUCH_FEATURES], old_friend[TOUCH_FEATURES]], ignore_index=True),
        TOUCH_FEATURES,
        "TOUCH",
    )
    motion_features = choose_nonconstant_features(
        pd.concat([owner_train[MOTION_FEATURES], old_friend[MOTION_FEATURES]], ignore_index=True),
        MOTION_FEATURES,
        "MOTION",
    )

    print("\n[3/7] Training separate class-balanced Random Forest branches...")
    touch_model = fit_branch("touch", touch_features, owner_train, old_friend)
    motion_model = fit_branch("motion", motion_features, owner_train, old_friend)

    print("\n[4/7] Calibrating modality score distributions on genuine validation...")
    touch_val_raw = raw_impostor_probability(touch_model, owner_val, touch_features)
    motion_val_raw = raw_impostor_probability(motion_model, owner_val, motion_features)
    touch_val_pct = validation_self_percentile(touch_val_raw)
    motion_val_pct = validation_self_percentile(motion_val_raw)
    fused_val = 0.5 * touch_val_pct + 0.5 * motion_val_pct
    fused_threshold = float(np.percentile(fused_val, 95.0))
    touch_threshold = float(np.percentile(touch_val_raw, 95.0))
    motion_threshold = float(np.percentile(motion_val_raw, 95.0))

    def score(frame: pd.DataFrame):
        t_raw = raw_impostor_probability(touch_model, frame, touch_features)
        m_raw = raw_impostor_probability(motion_model, frame, motion_features)
        t_pct = empirical_percentile(touch_val_raw, t_raw)
        m_pct = empirical_percentile(motion_val_raw, m_raw)
        fused = 0.5 * t_pct + 0.5 * m_pct
        return {"touch_raw": t_raw, "motion_raw": m_raw, "touch_pct": t_pct, "motion_pct": m_pct, "fused": fused}

    print("\n[5/7] Scoring genuine holdout and unseen friend sessions...")
    scored = {
        "owner_validation_calibration": {
            "frame": owner_val,
            "scores": {"touch_raw": touch_val_raw, "motion_raw": motion_val_raw,
                      "touch_pct": touch_val_pct, "motion_pct": motion_val_pct, "fused": fused_val},
            "expected": "GENUINE",
        },
        "owner_holdout": {"frame": owner_holdout, "scores": score(owner_holdout), "expected": "GENUINE"},
        "old_friend_training_resubstitution_NOT_EVALUATION": {"frame": old_friend, "scores": score(old_friend), "expected": "IMPOSTOR_TRAINING"},
        "new_friend_session_1": {"frame": friend_1, "scores": score(friend_1), "expected": "IMPOSTOR"},
        "new_friend_session_2": {"frame": friend_2, "scores": score(friend_2), "expected": "IMPOSTOR"},
    }

    print("\n========== TOUCH / MOTION / FUSION RESULTS ==========")
    print(f"Thresholds: touch raw={touch_threshold:.6f}, motion raw={motion_threshold:.6f}, fused percentile={fused_threshold:.6f}")
    summaries = []
    for dataset, item in scored.items():
        frame, s, expected = item["frame"], item["scores"], item["expected"]
        if expected == "IMPOSTOR_TRAINING":
            continue
        rows = [
            metric(dataset + "/touch", expected, s["touch_raw"], touch_threshold),
            metric(dataset + "/motion", expected, s["motion_raw"], motion_threshold),
            metric(dataset + "/fusion", expected, s["fused"], fused_threshold),
        ]
        summaries.extend(rows)
        for row in rows:
            print(f"{row['dataset']:43s} n={row['windows']:4d} flagged={row['predicted_impostor']:4d} rate={row['predicted_impostor_percent']}%")

    hold = scored["owner_holdout"]["scores"]["fused"]
    friend_combined = np.concatenate([
        scored["new_friend_session_1"]["scores"]["fused"],
        scored["new_friend_session_2"]["scores"]["fused"],
    ])
    y_true = np.concatenate([np.zeros(len(hold), dtype=int), np.ones(len(friend_combined), dtype=int)])
    all_fused = np.concatenate([hold, friend_combined])
    y_pred = (all_fused >= fused_threshold).astype(int)
    tn = int(((y_true == 0) & (y_pred == 0)).sum())
    fp = int(((y_true == 0) & (y_pred == 1)).sum())
    fn = int(((y_true == 1) & (y_pred == 0)).sum())
    tp = int(((y_true == 1) & (y_pred == 1)).sum())
    try:
        auc_touch = float(roc_auc_score(y_true, np.concatenate([
            scored["owner_holdout"]["scores"]["touch_pct"],
            np.concatenate([scored["new_friend_session_1"]["scores"]["touch_pct"], scored["new_friend_session_2"]["scores"]["touch_pct"]])
        ])))
        auc_motion = float(roc_auc_score(y_true, np.concatenate([
            scored["owner_holdout"]["scores"]["motion_pct"],
            np.concatenate([scored["new_friend_session_1"]["scores"]["motion_pct"], scored["new_friend_session_2"]["scores"]["motion_pct"]])
        ])))
        auc_fused = float(roc_auc_score(y_true, all_fused))
    except ValueError:
        auc_touch = auc_motion = auc_fused = None
    frr = 100.0 * fp / (fp + tn) if fp + tn else float("nan")
    far = 100.0 * fn / (fn + tp) if fn + tp else float("nan")
    bal_acc = float(balanced_accuracy_score(y_true, y_pred))

    print("\n========== FUSED HELD-OUT SUMMARY ==========")
    print(f"TP impostor detected: {tp}")
    print(f"FN impostor accepted: {fn}")
    print(f"FP owner rejected:    {fp}")
    print(f"TN owner accepted:    {tn}")
    print(f"Owner holdout FRR:    {frr:.2f}%")
    print(f"New-friend FAR:       {far:.2f}%")
    print(f"Balanced accuracy:    {bal_acc * 100.0:.2f}%")
    print("ROC-AUC touch/motion/fused:", auc_touch, auc_motion, auc_fused)
    print("Person-separated held-out test:", "YES" if person_separated else "NO")
    print("NOTE: Windows are temporally correlated; treat results as exploratory.")

    print("\n[6/7] Saving per-window score audit...")
    score_frames = []
    for dataset, item in scored.items():
        frame, s, expected = item["frame"], item["scores"], item["expected"]
        score_frames.append(pd.DataFrame({
            "dataset": dataset,
            "timestamp_ist": frame["timestamp_ist"].astype(str).to_numpy(),
            "expected_label": expected,
            "touch_impostor_probability": s["touch_raw"],
            "motion_impostor_probability": s["motion_raw"],
            "touch_genuine_reference_percentile": s["touch_pct"],
            "motion_genuine_reference_percentile": s["motion_pct"],
            "fused_score": s["fused"],
            "touch_threshold": touch_threshold,
            "motion_threshold": motion_threshold,
            "fused_threshold": fused_threshold,
            "touch_predicted_impostor": s["touch_raw"] >= touch_threshold,
            "motion_predicted_impostor": s["motion_raw"] >= motion_threshold,
            "fusion_predicted_impostor": s["fused"] >= fused_threshold,
        }))
    scores_path = MODEL_DIR / "model_b_multimodal_fusion_candidate_scores.csv"
    pd.concat(score_frames, ignore_index=True).to_csv(scores_path, index=False)

    print("[7/7] Saving separate candidate artifacts...")
    candidate = {
        "algorithm": "Multimodal score-level fusion: two supervised Random Forest branches",
        "touch_model": touch_model,
        "motion_model": motion_model,
        "touch_features": touch_features,
        "motion_features": motion_features,
        "touch_validation_reference_probabilities": touch_val_raw,
        "motion_validation_reference_probabilities": motion_val_raw,
        "fusion_weights": {"touch": 0.5, "motion": 0.5},
        "thresholds": {
            "touch_probability": touch_threshold,
            "motion_probability": motion_threshold,
            "fused_percentile_score": fused_threshold,
        },
        "score_rule": "Each branch probability is mapped to its empirical genuine-validation percentile; fused score is equal-weight average; fused >= threshold means IMPOSTOR.",
        "parameters": RF_PARAMS,
        "metrics": {
            "owner_holdout_frr_percent": frr,
            "new_friend_far_percent": far,
            "balanced_accuracy": bal_acc,
            "roc_auc_touch": auc_touch,
            "roc_auc_motion": auc_motion,
            "roc_auc_fused": auc_fused,
            "confusion_counts": {"TP": tp, "FN": fn, "FP": fp, "TN": tn},
        },
        "person_separated_test_confirmed": person_separated,
        "training_counts": {"owner_genuine": len(owner_train), "old_friend_impostor": len(old_friend)},
        "test_counts": {"owner_holdout": len(owner_holdout), "new_friend": len(friend_test)},
        "limitations": [
            "Only one impostor identity is used for fitting in this pilot.",
            "Only one held-out impostor identity is tested if the identity confirmation is YES.",
            "Adjacent 10-second windows are correlated.",
            "Equal fusion weights are fixed in advance; no weights were tuned on test data.",
            "This candidate is not integrated into Android.",
        ],
    }
    model_path = MODEL_DIR / "model_b_multimodal_fusion_candidate.joblib"
    joblib.dump(candidate, model_path)

    summary = {
        "algorithm": candidate["algorithm"],
        "touch_features": touch_features,
        "motion_features": motion_features,
        "thresholds": candidate["thresholds"],
        "person_separated_test_confirmed": person_separated,
        "training_counts": candidate["training_counts"],
        "test_counts": candidate["test_counts"],
        "metrics": candidate["metrics"],
        "per_dataset_results": summaries,
        "notes": candidate["limitations"],
    }
    summary_path = MODEL_DIR / "model_b_multimodal_fusion_candidate_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("Candidate joblib:", model_path)
    print("Scores CSV:", scores_path)
    print("Summary JSON:", summary_path)
    print("Production Isolation Forest and Android assets were NOT modified.")


if __name__ == "__main__":
    main()
