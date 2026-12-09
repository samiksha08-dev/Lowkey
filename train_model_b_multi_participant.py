"""Multi-participant Leave-One-Impostor-Participant-Out (LOIPO) evaluation
for LOWKEY Model B supervised candidates.

Compares on identical splits:
1. Supervised Random Forest
2. Supervised RBF SVM with StandardScaler

Includes:
- Independent schema, eligibility, timestamp, sample-count, and device/sampling checks
- Verification of the established chronological genuine-owner split (1,159 / 310 / 1,127)
- Full 22-feature experiment vs 21-feature ablation excluding `acc_magnitude_diff_abs_mean`
- Leave-One-Impostor-Participant-Out (LOIPO) CV across 9 development participants
  (P02 session_1 and session_2 grouped together; P06 strictly excluded)
- Threshold calibration on genuine-owner validation split only (~5% target FRR)
- Evaluation against untouched genuine-owner holdout + held-out impostor participant
- Separate output directory so production Isolation Forest, ONNX, and Android files
  remain completely untouched.

Run from the LOWKEY project root:
    python train_model_b_multi_participant.py
"""
from __future__ import annotations

import json
import warnings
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
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from enhanced_feature_engineering import MODEL_FEATURES

BASE = Path(__file__).resolve().parent
OWNER_PATH = BASE / "LOWKEY_PROCESSED" / "enhanced_features" / "enhanced_ml_features.csv"
BASELINE_BUNDLE_PATH = BASE / "LOWKEY_PROCESSED" / "model" / "lowkey_model_b_magnitude.joblib"
OUTPUT_DIR = BASE / "LOWKEY_PROCESSED" / "model" / "multi_participant_experiment"

EXPECTED_OWNER_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
EXPECTED_IMPOSTOR_WINDOWS = 545
MIN_ACCEL_SAMPLES = 30
OWNER_REJECTION_TARGET = 0.05
RANDOM_STATE = 42

# Development impostor datasets. P06 is intentionally excluded for final unseen testing.
IMPOSTOR_SOURCES = [
    {
        "participant": "P01",
        "session": "session_1",
        "path": BASE / "friend_test_2026-11-12" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": True,
    },
    {
        "participant": "P02",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P02" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": True,
    },
    {
        "participant": "P02",
        "session": "session_2",
        "path": BASE / "imposter_data" / "P02" / "session_2" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": True,
    },
    {
        "participant": "P03",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P03" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P04",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P04" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P05",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P05" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P07",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P07" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P08",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P08" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P09",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P09" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
    {
        "participant": "P10",
        "session": "session_1",
        "path": BASE / "imposter_data" / "P10" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "previously_explored": False,
    },
]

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

SVM_PARAMS = {
    "kernel": "rbf",
    "C": 1.0,
    "gamma": "scale",
    "class_weight": "balanced",
    "probability": False,
    "random_state": RANDOM_STATE,
    "cache_size": 512,
}

FEATURES_22 = list(MODEL_FEATURES)
FEATURES_21_NO_DIFF = [f for f in FEATURES_22 if f != "acc_magnitude_diff_abs_mean"]


def parse_boolean(series: pd.Series, label: str) -> pd.Series:
    if series.dtype == bool:
        return series
    parsed = (
        series.astype(str)
        .str.strip()
        .str.lower()
        .map({"true": True, "false": False, "1": True, "0": False})
    )
    if parsed.isna().any():
        raise ValueError(f"{label} contains unrecognized is_eligible values")
    return parsed.astype(bool)


def load_and_validate(label: str, path: Path, expected_columns: list[str] | None = None) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing required dataset ({label}): {path}")

    frame = pd.read_csv(path)
    if expected_columns is not None and list(frame.columns) != expected_columns:
        raise ValueError(
            f"{label} schema mismatch. Expected {expected_columns}, got {list(frame.columns)}"
        )

    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *FEATURES_22}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")

    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} contains invalid timestamp_ist values")

    frame["is_eligible"] = parse_boolean(frame["is_eligible"], label)
    for col in FEATURES_22 + ["acc_sample_count"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")

    frame = frame.sort_values("timestamp_ist").reset_index(drop=True)
    if frame["timestamp_ist"].duplicated().any():
        dup_count = int(frame["timestamp_ist"].duplicated().sum())
        raise ValueError(f"{label} contains {dup_count} duplicate window timestamps")

    eligible = frame.loc[frame["is_eligible"]]
    if len(eligible) == 0:
        raise ValueError(f"{label} has 0 eligible windows")

    values = eligible[FEATURES_22].to_numpy(dtype=np.float64)
    if not np.isfinite(values).all():
        raise ValueError(f"{label} has non-finite values in eligible feature rows")

    min_samples = int(eligible["acc_sample_count"].min())
    if min_samples < MIN_ACCEL_SAMPLES:
        raise ValueError(
            f"{label} has eligible windows with {min_samples} < {MIN_ACCEL_SAMPLES} accelerometer samples"
        )

    return frame


def split_owner_chronological(owner: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    eligible = owner.loc[owner["is_eligible"]].copy()
    eligible["_date"] = eligible["timestamp_ist"].dt.date
    day28 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-28").date()]
    day29 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-29").date()].sort_values("timestamp_ist")
    day30 = eligible.loc[eligible["_date"] == pd.Timestamp("2026-10-30").date()]
    cut = int(len(day29) * 0.70)
    train = pd.concat([day28, day29.iloc[:cut]], ignore_index=True)
    validation = day29.iloc[cut:].copy()
    holdout = day30.copy()
    return train.reset_index(drop=True), validation.reset_index(drop=True), holdout.reset_index(drop=True)


def inspect_sampling_and_devices(
    owner_splits: dict[str, pd.DataFrame],
    impostor_df: pd.DataFrame,
) -> pd.DataFrame:
    rows = []

    for split_name, frame in owner_splits.items():
        rows.append(_summarize_sampling_group(f"OWNER_{split_name.upper()}", "owner", False, frame))

    for participant, group in impostor_df.groupby("participant", sort=True):
        explored = bool(group["previously_explored"].iloc[0])
        sessions = ",".join(sorted(group["session"].unique()))
        rows.append(_summarize_sampling_group(participant, sessions, explored, group))

    return pd.DataFrame(rows)


def _summarize_sampling_group(
    name: str,
    sessions: str,
    previously_explored: bool,
    frame: pd.DataFrame,
) -> dict:
    acc = frame["acc_sample_count"]
    return {
        "group": name,
        "sessions": sessions,
        "previously_explored": previously_explored,
        "eligible_windows": int(len(frame)),
        "total_taps": int(frame["tap_count"].sum()),
        "total_scrolls": int(frame["scroll_count"].sum()),
        "acc_samples_min": int(acc.min()),
        "acc_samples_p25": float(acc.quantile(0.25)),
        "acc_samples_median": float(acc.median()),
        "acc_samples_p75": float(acc.quantile(0.75)),
        "acc_samples_max": int(acc.max()),
        "approx_window_hz_median": round(float(acc.median()) / 10.0, 2),
        "magnitude_mean_median": round(float(frame["magnitude_mean"].median()), 4),
        "dynamic_accel_rms_median": round(float(frame["dynamic_accel_rms"].median()), 4),
        "acc_magnitude_diff_abs_mean_median": round(
            float(frame["acc_magnitude_diff_abs_mean"].median()), 5
        ),
        "acc_jerk_rms_median": round(float(frame["acc_jerk_rms"].median()), 4),
        "scroll_displacement_mean_px_median": round(
            float(frame["scroll_displacement_mean_px"].median()), 2
        ),
    }


def compute_fold_metrics(
    model_name: str,
    feature_set_name: str,
    participant: str,
    previously_explored: bool,
    threshold: float,
    val_scores: np.ndarray,
    val_pred_imp: np.ndarray,
    holdout_scores: np.ndarray,
    holdout_pred_imp: np.ndarray,
    imp_scores: np.ndarray,
    imp_pred_imp: np.ndarray,
) -> dict:
    n_gen_val = int(len(val_scores))
    n_gen_hold = int(len(holdout_scores))
    n_imp = int(len(imp_scores))

    val_frr = float(val_pred_imp.mean())
    holdout_fp = int(holdout_pred_imp.sum())
    holdout_tn = n_gen_hold - holdout_fp
    holdout_frr = holdout_fp / n_gen_hold

    tp = int(imp_pred_imp.sum())
    fn = n_imp - tp
    impostor_detection_rate = tp / n_imp
    impostor_far = fn / n_imp

    y_true = np.concatenate([
        np.zeros(n_gen_hold, dtype=np.int64),
        np.ones(n_imp, dtype=np.int64),
    ])
    y_pred = np.concatenate([holdout_pred_imp.astype(np.int64), imp_pred_imp.astype(np.int64)])
    y_scores = np.concatenate([holdout_scores, imp_scores])

    precision = float(precision_score(y_true, y_pred, pos_label=1, zero_division=0))
    recall = float(recall_score(y_true, y_pred, pos_label=1, zero_division=0))
    f1 = float(f1_score(y_true, y_pred, pos_label=1, zero_division=0))
    bal_acc = float(balanced_accuracy_score(y_true, y_pred))
    roc_auc = float(roc_auc_score(y_true, y_scores))

    return {
        "model": model_name,
        "feature_set": feature_set_name,
        "held_out_participant": participant,
        "status_note": "EXPLORATORY_PREVIOUSLY_USED" if previously_explored else "NEW_DEV_PARTICIPANT",
        "previously_explored": previously_explored,
        "threshold": float(threshold),
        "owner_val_windows": n_gen_val,
        "owner_val_frr_pct": round(val_frr * 100.0, 2),
        "owner_holdout_windows": n_gen_hold,
        "impostor_windows": n_imp,
        "TP": tp,
        "FN": fn,
        "FP": holdout_fp,
        "TN": holdout_tn,
        "impostor_detection_rate_pct": round(impostor_detection_rate * 100.0, 2),
        "far_pct": round(impostor_far * 100.0, 2),
        "genuine_frr_pct": round(holdout_frr * 100.0, 2),
        "precision_pct": round(precision * 100.0, 2),
        "recall_pct": round(recall * 100.0, 2),
        "f1_pct": round(f1 * 100.0, 2),
        "roc_auc": round(roc_auc, 4),
        "balanced_accuracy_pct": round(bal_acc * 100.0, 2),
    }


def aggregate_fold_results(
    fold_rows: list[dict],
    subset_name: str,
) -> dict:
    df = pd.DataFrame(fold_rows)
    total_tp = int(df["TP"].sum())
    total_fn = int(df["FN"].sum())
    total_imp = int(df["impostor_windows"].sum())
    pooled_det = 100.0 * total_tp / total_imp if total_imp else float("nan")
    pooled_far = 100.0 * total_fn / total_imp if total_imp else float("nan")

    return {
        "subset": subset_name,
        "participants_count": int(len(df)),
        "total_impostor_windows": total_imp,
        "macro_impostor_detection_mean_pct": round(float(df["impostor_detection_rate_pct"].mean()), 2),
        "macro_impostor_detection_std_pct": round(float(df["impostor_detection_rate_pct"].std(ddof=1)), 2) if len(df) > 1 else 0.0,
        "macro_far_mean_pct": round(float(df["far_pct"].mean()), 2),
        "macro_genuine_frr_mean_pct": round(float(df["genuine_frr_pct"].mean()), 2),
        "macro_genuine_frr_std_pct": round(float(df["genuine_frr_pct"].std(ddof=1)), 2) if len(df) > 1 else 0.0,
        "macro_precision_mean_pct": round(float(df["precision_pct"].mean()), 2),
        "macro_recall_mean_pct": round(float(df["recall_pct"].mean()), 2),
        "macro_f1_mean_pct": round(float(df["f1_pct"].mean()), 2),
        "macro_roc_auc_mean": round(float(df["roc_auc"].mean()), 4),
        "macro_roc_auc_std": round(float(df["roc_auc"].std(ddof=1)), 4) if len(df) > 1 else 0.0,
        "macro_balanced_accuracy_mean_pct": round(float(df["balanced_accuracy_pct"].mean()), 2),
        "macro_balanced_accuracy_std_pct": round(float(df["balanced_accuracy_pct"].std(ddof=1)), 2) if len(df) > 1 else 0.0,
        "pooled_window_impostor_detection_pct": round(pooled_det, 2),
        "pooled_window_far_pct": round(pooled_far, 2),
    }


def run_loipo_experiment(
    feature_set_name: str,
    features: list[str],
    owner_train: pd.DataFrame,
    owner_val: pd.DataFrame,
    owner_holdout: pd.DataFrame,
    impostor_df: pd.DataFrame,
) -> tuple[list[dict], list[dict], pd.DataFrame]:
    participants = sorted(impostor_df["participant"].unique())
    fold_rows: list[dict] = []
    score_records: list[pd.DataFrame] = []

    X_owner_train = owner_train[features].astype(np.float64)
    X_owner_val = owner_val[features].astype(np.float64)
    X_owner_holdout = owner_holdout[features].astype(np.float64)

    for participant in participants:
        held_out_imp = impostor_df.loc[impostor_df["participant"] == participant].copy()
        train_imp = impostor_df.loc[impostor_df["participant"] != participant].copy()
        explored = bool(held_out_imp["previously_explored"].iloc[0])

        # Verify strict participant isolation (all sessions grouped together).
        assert participant not in set(train_imp["participant"].unique())
        assert len(train_imp) + len(held_out_imp) == len(impostor_df)

        X_train = pd.concat([X_owner_train, train_imp[features].astype(np.float64)], ignore_index=True)
        y_train = np.concatenate([
            np.zeros(len(X_owner_train), dtype=np.int64),
            np.ones(len(train_imp), dtype=np.int64),
        ])
        X_imp_test = held_out_imp[features].astype(np.float64)

        # ------------------------------------------------------------------
        # 1. Supervised Random Forest (fit on training split only)
        # ------------------------------------------------------------------
        rf = RandomForestClassifier(**RF_PARAMS)
        rf.fit(X_train, y_train)
        if list(rf.classes_) != [0, 1]:
            raise RuntimeError(f"Unexpected RF class order: {rf.classes_}")

        rf_val_prob = rf.predict_proba(X_owner_val)[:, 1]
        rf_threshold = float(np.percentile(rf_val_prob, (1.0 - OWNER_REJECTION_TARGET) * 100.0))
        rf_holdout_prob = rf.predict_proba(X_owner_holdout)[:, 1]
        rf_imp_prob = rf.predict_proba(X_imp_test)[:, 1]

        rf_row = compute_fold_metrics(
            model_name="RandomForest",
            feature_set_name=feature_set_name,
            participant=participant,
            previously_explored=explored,
            threshold=rf_threshold,
            val_scores=rf_val_prob,
            val_pred_imp=(rf_val_prob >= rf_threshold),
            holdout_scores=rf_holdout_prob,
            holdout_pred_imp=(rf_holdout_prob >= rf_threshold),
            imp_scores=rf_imp_prob,
            imp_pred_imp=(rf_imp_prob >= rf_threshold),
        )
        fold_rows.append(rf_row)

        score_records.append(pd.DataFrame({
            "feature_set": feature_set_name,
            "model": "RandomForest",
            "fold_participant": participant,
            "previously_explored": explored,
            "session": held_out_imp["session"].to_numpy(),
            "timestamp_ist": held_out_imp["timestamp_ist"].astype(str).to_numpy(),
            "expected_label": "IMPOSTOR",
            "score": rf_imp_prob,
            "threshold": rf_threshold,
            "predicted_impostor": (rf_imp_prob >= rf_threshold),
        }))

        # ------------------------------------------------------------------
        # 2. Supervised RBF SVM with StandardScaler (fit on training split only)
        # ------------------------------------------------------------------
        svm_pipe = Pipeline([
            ("scaler", StandardScaler()),
            ("classifier", SVC(**SVM_PARAMS)),
        ])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            svm_pipe.fit(X_train, y_train)

        clf = svm_pipe.named_steps["classifier"]
        if list(clf.classes_) != [0, 1]:
            raise RuntimeError(f"Unexpected SVM class order: {clf.classes_}")

        svm_val_score = svm_pipe.decision_function(X_owner_val).reshape(-1)
        svm_threshold = float(np.percentile(svm_val_score, (1.0 - OWNER_REJECTION_TARGET) * 100.0))
        svm_holdout_score = svm_pipe.decision_function(X_owner_holdout).reshape(-1)
        svm_imp_score = svm_pipe.decision_function(X_imp_test).reshape(-1)

        svm_row = compute_fold_metrics(
            model_name="RBF_SVM",
            feature_set_name=feature_set_name,
            participant=participant,
            previously_explored=explored,
            threshold=svm_threshold,
            val_scores=svm_val_score,
            val_pred_imp=(svm_val_score > svm_threshold),
            holdout_scores=svm_holdout_score,
            holdout_pred_imp=(svm_holdout_score > svm_threshold),
            imp_scores=svm_imp_score,
            imp_pred_imp=(svm_imp_score > svm_threshold),
        )
        fold_rows.append(svm_row)

        score_records.append(pd.DataFrame({
            "feature_set": feature_set_name,
            "model": "RBF_SVM",
            "fold_participant": participant,
            "previously_explored": explored,
            "session": held_out_imp["session"].to_numpy(),
            "timestamp_ist": held_out_imp["timestamp_ist"].astype(str).to_numpy(),
            "expected_label": "IMPOSTOR",
            "score": svm_imp_score,
            "threshold": svm_threshold,
            "predicted_impostor": (svm_imp_score > svm_threshold),
        }))

    # Aggregate results per model across: all 9 participants, non-exploratory (7), exploratory (2)
    agg_rows: list[dict] = []
    for model_name in ["RandomForest", "RBF_SVM"]:
        m_rows = [r for r in fold_rows if r["model"] == model_name]
        m_new = [r for r in m_rows if not r["previously_explored"]]
        m_exp = [r for r in m_rows if r["previously_explored"]]
        for label, subset in [
            ("all_9_participants", m_rows),
            ("new_7_participants_only", m_new),
            ("exploratory_P01_P02_only", m_exp),
        ]:
            agg = aggregate_fold_results(subset, label)
            agg["model"] = model_name
            agg["feature_set"] = feature_set_name
            agg_rows.append(agg)

    return fold_rows, agg_rows, pd.concat(score_records, ignore_index=True)


def evaluate_baseline_isolation_forest(
    owner_holdout: pd.DataFrame,
    impostor_df: pd.DataFrame,
) -> dict:
    if not BASELINE_BUNDLE_PATH.exists():
        return {"available": False, "reason": f"Missing {BASELINE_BUNDLE_PATH}"}

    bundle = joblib.load(BASELINE_BUNDLE_PATH)
    names = list(bundle["feature_names"])
    scaler = bundle["scaler"]
    model = bundle["model"]
    threshold = float(bundle["anomaly_threshold"])

    owner_scores = model.score_samples(scaler.transform(owner_holdout[names].astype(np.float64))).reshape(-1)
    owner_pred_imp = owner_scores < threshold
    owner_frr = 100.0 * float(owner_pred_imp.mean())

    per_participant = []
    for participant, group in impostor_df.groupby("participant", sort=True):
        explored = bool(group["previously_explored"].iloc[0])
        imp_scores = model.score_samples(scaler.transform(group[names].astype(np.float64))).reshape(-1)
        imp_pred_imp = imp_scores < threshold
        tp = int(imp_pred_imp.sum())
        n_imp = int(len(imp_scores))
        fn = n_imp - tp

        y_true = np.concatenate([np.zeros(len(owner_holdout), dtype=np.int64), np.ones(n_imp, dtype=np.int64)])
        y_pred = np.concatenate([owner_pred_imp.astype(np.int64), imp_pred_imp.astype(np.int64)])
        # Negate score_samples so larger values indicate higher impostor anomaly likelihood.
        y_scores = np.concatenate([-owner_scores, -imp_scores])

        per_participant.append({
            "participant": participant,
            "previously_explored": explored,
            "impostor_windows": n_imp,
            "impostor_detection_rate_pct": round(100.0 * tp / n_imp, 2),
            "far_pct": round(100.0 * fn / n_imp, 2),
            "genuine_frr_pct": round(owner_frr, 2),
            "roc_auc": round(float(roc_auc_score(y_true, y_scores)), 4),
            "balanced_accuracy_pct": round(float(balanced_accuracy_score(y_true, y_pred)) * 100.0, 2),
        })

    df = pd.DataFrame(per_participant)
    new_df = df[~df["previously_explored"]]
    return {
        "available": True,
        "owner_holdout_frr_pct": round(owner_frr, 2),
        "macro_detection_all_9_pct": round(float(df["impostor_detection_rate_pct"].mean()), 2),
        "macro_detection_new_7_pct": round(float(new_df["impostor_detection_rate_pct"].mean()), 2),
        "macro_roc_auc_all_9": round(float(df["roc_auc"].mean()), 4),
        "macro_roc_auc_new_7": round(float(new_df["roc_auc"].mean()), 4),
        "macro_bal_acc_all_9_pct": round(float(df["balanced_accuracy_pct"].mean()), 2),
        "macro_bal_acc_new_7_pct": round(float(new_df["balanced_accuracy_pct"].mean()), 2),
        "per_participant": per_participant,
    }


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/6] Loading and verifying genuine-owner dataset...")
    owner_raw = load_and_validate("OWNER", OWNER_PATH)
    expected_columns = list(owner_raw.columns)
    owner_train, owner_val, owner_holdout = split_owner_chronological(owner_raw)
    split_counts = {
        "train": int(len(owner_train)),
        "validation": int(len(owner_val)),
        "holdout": int(len(owner_holdout)),
    }
    print("Owner chronological split:", split_counts)
    if split_counts != EXPECTED_OWNER_SPLIT:
        raise ValueError(
            f"Owner chronological split mismatch! Expected {EXPECTED_OWNER_SPLIT}, found {split_counts}."
        )

    print("\n[2/6] Loading and validating development impostor datasets (P06 excluded)...")
    impostor_parts = []
    for src in IMPOSTOR_SOURCES:
        label = f"{src['participant']}_{src['session']}"
        frame = load_and_validate(label, src["path"], expected_columns=expected_columns)
        elig = frame.loc[frame["is_eligible"]].copy()
        elig["participant"] = src["participant"]
        elig["session"] = src["session"]
        elig["previously_explored"] = src["previously_explored"]
        impostor_parts.append(elig)
        tag = " [EXPLORATORY]" if src["previously_explored"] else ""
        print(f"  {label:14s}: {len(elig):3d} eligible windows (total={len(frame):3d}){tag}")

    impostor_df = pd.concat(impostor_parts, ignore_index=True)
    if len(impostor_df) != EXPECTED_IMPOSTOR_WINDOWS:
        raise ValueError(
            f"Impostor window count mismatch! Expected {EXPECTED_IMPOSTOR_WINDOWS}, found {len(impostor_df)}."
        )
    print(f"Total eligible development impostor windows verified: {len(impostor_df)}")

    constant_all = [f for f in FEATURES_22 if pd.concat([owner_train[f], impostor_df[f]]).nunique() <= 1]
    print(f"Exact 22 features from enhanced_feature_engineering.py verified.")
    if constant_all:
        print(f"Note: features identically constant (0) across all datasets: {', '.join(constant_all)}")

    print("\n[3/6] Inspecting device differences & accelerometer sampling behaviour...")
    sampling_df = inspect_sampling_and_devices(
        {"train": owner_train, "validation": owner_val, "holdout": owner_holdout},
        impostor_df,
    )
    sampling_path = OUTPUT_DIR / "participant_sampling_and_device_audit.csv"
    sampling_df.to_csv(sampling_path, index=False)
    for _, row in sampling_df.iterrows():
        tag = " [EXPLORATORY]" if row["previously_explored"] else ""
        print(
            f"  {row['group']:16s} | n={row['eligible_windows']:4d} | "
            f"acc_med={row['acc_samples_median']:6.1f} (~{row['approx_window_hz_median']:5.1f} Hz) | "
            f"diff_abs_med={row['acc_magnitude_diff_abs_mean_median']:.5f} | "
            f"jerk_med={row['acc_jerk_rms_median']:6.3f}{tag}"
        )

    print("\n[4/6] Running LOIPO CV — Experiment A: Full 22 features...")
    folds_22, agg_22, scores_22 = run_loipo_experiment(
        "full_22_features",
        FEATURES_22,
        owner_train,
        owner_val,
        owner_holdout,
        impostor_df,
    )

    print("[5/6] Running LOIPO CV — Experiment B: Ablation (21 features, excl. acc_magnitude_diff_abs_mean)...")
    folds_21, agg_21, scores_21 = run_loipo_experiment(
        "ablation_21_no_diff",
        FEATURES_21_NO_DIFF,
        owner_train,
        owner_val,
        owner_holdout,
        impostor_df,
    )

    print("[6/6] Evaluating production Isolation Forest reference on identical held-out sets...")
    baseline_ref = evaluate_baseline_isolation_forest(owner_holdout, impostor_df)

    all_folds_df = pd.DataFrame(folds_22 + folds_21)
    all_agg_df = pd.DataFrame(agg_22 + agg_21)
    all_scores_df = pd.concat([scores_22, scores_21], ignore_index=True)

    folds_path = OUTPUT_DIR / "loipo_per_participant_results.csv"
    agg_path = OUTPUT_DIR / "loipo_aggregated_results.csv"
    scores_path = OUTPUT_DIR / "loipo_impostor_window_scores.csv"
    summary_path = OUTPUT_DIR / "loipo_experiment_summary.json"

    all_folds_df.to_csv(folds_path, index=False)
    all_agg_df.to_csv(agg_path, index=False)
    all_scores_df.to_csv(scores_path, index=False)

    summary = {
        "experiment": "Model B Multi-Participant LOIPO Cross-Validation",
        "owner_split": split_counts,
        "development_impostor_windows": int(len(impostor_df)),
        "development_participants": sorted(impostor_df["participant"].unique().tolist()),
        "exploratory_participants": ["P01", "P02"],
        "reserved_unseen_participant_excluded": "P06",
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "threshold_calibration": "95th percentile of genuine-owner validation split (~5% target FRR)",
        "constant_zero_features_across_all_data": constant_all,
        "models": {
            "RandomForest": RF_PARAMS,
            "RBF_SVM": {"scaler": "StandardScaler", **SVM_PARAMS},
        },
        "feature_sets": {
            "full_22_features": FEATURES_22,
            "ablation_21_no_diff": FEATURES_21_NO_DIFF,
        },
        "aggregated_results": agg_22 + agg_21,
        "per_participant_results": folds_22 + folds_21,
        "isolation_forest_baseline_reference": baseline_ref,
        "notes": [
            "P02 session_1 and session_2 were always grouped together in the same fold.",
            "P01 and P02 were used in earlier pilot experiments and are marked as exploratory.",
            "P06 was completely excluded from all loading, training, feature selection, and calibration.",
            "Adjacent 10-second windows within a session are temporally correlated.",
            "Production Isolation Forest, ONNX models, metadata, and Android code were NOT modified.",
        ],
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Print clear summary tables
    print("\n================ AGGREGATED LOIPO RESULTS ================")
    for row in agg_22 + agg_21:
        print(
            f"{row['feature_set']:20s} | {row['model']:12s} | {row['subset']:24s} | "
            f"Det={row['macro_impostor_detection_mean_pct']:5.2f}±{row['macro_impostor_detection_std_pct']:5.2f}% | "
            f"FAR={row['macro_far_mean_pct']:5.2f}% | "
            f"FRR={row['macro_genuine_frr_mean_pct']:5.2f}% | "
            f"F1={row['macro_f1_mean_pct']:5.2f}% | "
            f"AUC={row['macro_roc_auc_mean']:.4f} | "
            f"BalAcc={row['macro_balanced_accuracy_mean_pct']:5.2f}%"
        )

    print("\n================ PER-PARTICIPANT RESULTS (22 FEATURES vs 21 ABLATION) ================")
    for row in folds_22 + folds_21:
        exp_flag = "*" if row["previously_explored"] else " "
        print(
            f"{row['feature_set']:20s} | {row['model']:12s} | {row['held_out_participant']}{exp_flag} (n={row['impostor_windows']:3d}) | "
            f"Det={row['impostor_detection_rate_pct']:6.2f}% FAR={row['far_pct']:6.2f}% "
            f"FRR={row['genuine_frr_pct']:5.2f}% | P={row['precision_pct']:5.2f}% R={row['recall_pct']:6.2f}% "
            f"F1={row['f1_pct']:5.2f}% AUC={row['roc_auc']:.4f} BalAcc={row['balanced_accuracy_pct']:5.2f}%"
        )
    print("* Marked participants (P01, P02) are EXPLORATORY (previously used in earlier experiments).")

    if baseline_ref.get("available"):
        print("\n================ PRODUCTION ISOLATION FOREST REFERENCE ================")
        print(
            f"Owner Holdout FRR={baseline_ref['owner_holdout_frr_pct']}% | "
            f"Macro Det (all 9)={baseline_ref['macro_detection_all_9_pct']}% | "
            f"Macro Det (new 7)={baseline_ref['macro_detection_new_7_pct']}% | "
            f"Macro AUC (all 9)={baseline_ref['macro_roc_auc_all_9']} | "
            f"Macro AUC (new 7)={baseline_ref['macro_roc_auc_new_7']}"
        )

    print("\nSaved experiment outputs to:", OUTPUT_DIR)
    print(" -", sampling_path)
    print(" -", folds_path)
    print(" -", agg_path)
    print(" -", scores_path)
    print(" -", summary_path)


if __name__ == "__main__":
    main()
