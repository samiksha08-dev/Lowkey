"""LOWKEY DTW touch-event sequence matching experiment.

Purpose
-------
Test whether event-level touch rhythm and gesture sequences distinguish the
owner from previously unseen impostors better than aggregate 10-second models.

Method
------
* Use the established owner chronological split: 1,159 train / 310 validation /
  1,127 holdout eligible 10-second windows.
* Use ONLY owner training events to fit a RobustScaler and build owner reference
  sequences. No impostor data is used to fit the DTW reference gallery.
* Build fixed-length sequences from raw TAP/SCROLL events inside each split's
  eligible windows. Gaps > 30 seconds start a new sequence/session segment.
* Score each query sequence by its nearest DTW distance to the owner gallery.
* Calibrate the anomaly threshold at the 95th percentile of owner validation
  distances. Larger distance means less owner-like.
* Evaluate the owner holdout and each friend dataset separately.

This is a touch-event DTW experiment, not a deployment model. It does not change
any production model or Android asset. Friend datasets are evaluation-only.

Run from the LOWKEY project root:
    python train_model_b_dtw.py
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import joblib
import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler
from sklearn.metrics import balanced_accuracy_score, roc_auc_score

BASE = Path(__file__).resolve().parent
MODEL_DIR = BASE / "LOWKEY_PROCESSED" / "model"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

OWNER_FEATURES = BASE / "LOWKEY_PROCESSED" / "enhanced_features" / "enhanced_ml_features.csv"
DATASETS = {
    "owner": {
        "features": OWNER_FEATURES,
        "events": Path.home() / "LOWKEY_current_collection" / "processed" / "tap_scroll_events.csv",
    },
    "old_friend": {
        "features": BASE / "friend_test_2026-11-12" / "enhanced_features" / "enhanced_ml_features.csv",
        "events": BASE / "friend_test_2026-11-12" / "friend_tap_scroll.csv",
    },
    "new_friend_session_1": {
        "features": BASE / "friend_test_new" / "session_1" / "enhanced_features" / "enhanced_ml_features.csv",
        "events": BASE / "friend_test_new" / "session_1" / "raw" / "tap_scroll_events.csv",
    },
    "new_friend_session_2": {
        "features": BASE / "friend_test_new" / "session_2" / "enhanced_features" / "enhanced_ml_features.csv",
        "events": BASE / "friend_test_new" / "session_2" / "raw" / "tap_scroll_events.csv",
    },
}

EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}
WINDOW_SECONDS = 10
SEQUENCE_LENGTH = 12
SEQUENCE_STRIDE = 6
SESSION_GAP_MS = 30_000
DTW_BAND = 3
MAX_TEMPLATES = 400
RANDOM_STATE = 42
VALIDATION_QUANTILE = 95.0
MIN_VALIDATION_SEQUENCES = 5

# Event-level features. Tap coordinates are only populated for TAP events;
# scroll displacement is only populated for SCROLL events. The type indicators
# keep these two feature families distinguishable after scaling.
EVENT_FEATURES = [
    "is_tap",
    "is_scroll",
    "inter_event_gap_log_ms",
    "duration_log_ms",
    "tap_x",
    "tap_y",
    "scroll_dx",
    "scroll_dy",
]


def parse_bool(series: pd.Series, label: str) -> pd.Series:
    if series.dtype == bool:
        return series
    out = series.astype(str).str.strip().str.lower().map(
        {"true": True, "false": False, "1": True, "0": False}
    )
    if out.isna().any():
        raise ValueError(f"{label}: invalid is_eligible values")
    return out.astype(bool)


def load_feature_file(path: Path, label: str) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing {label} feature file: {path}")
    df = pd.read_csv(path)
    required = {"timestamp_ist", "is_eligible"}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"{label}: feature file missing columns {missing}")
    df["timestamp_ist"] = pd.to_datetime(df["timestamp_ist"], errors="coerce")
    if df["timestamp_ist"].isna().any():
        raise ValueError(f"{label}: invalid timestamp_ist values")
    df["is_eligible"] = parse_bool(df["is_eligible"], label)
    df = df.sort_values("timestamp_ist").reset_index(drop=True)
    if df["timestamp_ist"].duplicated().any():
        raise ValueError(f"{label}: duplicate 10-second window timestamps")
    return df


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


def to_window_start(timestamp_ms: pd.Series) -> pd.Series:
    utc = pd.to_datetime(timestamp_ms, unit="ms", errors="coerce", utc=True)
    return utc.dt.tz_convert("Asia/Kolkata").dt.floor(f"{WINDOW_SECONDS}s")


def build_event_frame(events_path: Path, allowed_windows: Iterable[pd.Timestamp], label: str) -> pd.DataFrame:
    if not events_path.exists():
        raise FileNotFoundError(f"Missing {label} raw touch events: {events_path}")
    raw = pd.read_csv(events_path)
    required = {"timestamp", "event_type"}
    missing = sorted(required - set(raw.columns))
    if missing:
        raise ValueError(f"{label}: raw event file missing columns {missing}")

    raw["timestamp"] = pd.to_numeric(raw["timestamp"], errors="coerce")
    raw = raw.dropna(subset=["timestamp"]).copy()
    raw["timestamp"] = raw["timestamp"].astype("int64")
    raw["timestamp_ist"] = to_window_start(raw["timestamp"])
    raw["window_start"] = raw["timestamp_ist"]
    allowed = set(allowed_windows)
    raw = raw.loc[raw["window_start"].isin(allowed)].copy()
    raw["event_type"] = raw["event_type"].astype(str).str.strip().str.upper()
    raw = raw.loc[raw["event_type"].isin(["TAP", "SCROLL"])].copy()
    raw = raw.sort_values("timestamp").reset_index(drop=True)

    if raw.empty:
        return pd.DataFrame(columns=["timestamp", *EVENT_FEATURES])

    # Safe numeric reads; missing modality-specific fields remain zero after
    # explicit type gating, rather than being mistaken for measured values.
    for col in ["duration_ms", "x_position", "y_position", "scroll_delta_x", "scroll_delta_y"]:
        if col not in raw.columns:
            raw[col] = np.nan
        raw[col] = pd.to_numeric(raw[col], errors="coerce")

    is_tap = raw["event_type"].eq("TAP")
    is_scroll = raw["event_type"].eq("SCROLL")
    ts = raw["timestamp"].to_numpy(dtype=np.int64)
    gap = np.zeros(len(raw), dtype=np.float64)
    if len(raw) > 1:
        delta = np.diff(ts).astype(np.float64)
        # Only within-session gaps are used; a >30 sec gap starts a new segment.
        delta[(delta <= 0) | (delta > SESSION_GAP_MS)] = 0.0
        gap[1:] = delta

    duration = raw["duration_ms"].fillna(0).clip(lower=0).to_numpy(dtype=float)
    frame = pd.DataFrame({
        "timestamp": ts,
        "is_tap": is_tap.astype(float).to_numpy(),
        "is_scroll": is_scroll.astype(float).to_numpy(),
        "inter_event_gap_log_ms": np.log1p(gap),
        "duration_log_ms": np.log1p(duration),
        "tap_x": np.where(is_tap, raw["x_position"].fillna(0).to_numpy(dtype=float), 0.0),
        "tap_y": np.where(is_tap, raw["y_position"].fillna(0).to_numpy(dtype=float), 0.0),
        "scroll_dx": np.where(is_scroll, raw["scroll_delta_x"].fillna(0).to_numpy(dtype=float), 0.0),
        "scroll_dy": np.where(is_scroll, raw["scroll_delta_y"].fillna(0).to_numpy(dtype=float), 0.0),
    })
    return frame


def make_sequences(frame: pd.DataFrame, label: str) -> list[np.ndarray]:
    if frame.empty:
        return []
    times = frame["timestamp"].to_numpy(dtype=np.int64)
    starts = [0]
    for i in range(1, len(times)):
        gap = times[i] - times[i - 1]
        if gap <= 0 or gap > SESSION_GAP_MS:
            starts.append(i)
    starts.append(len(frame))

    sequences: list[np.ndarray] = []
    for left, right in zip(starts[:-1], starts[1:]):
        segment = frame.iloc[left:right]
        if len(segment) < SEQUENCE_LENGTH:
            continue
        values = segment[EVENT_FEATURES].to_numpy(dtype=np.float64)
        for offset in range(0, len(values) - SEQUENCE_LENGTH + 1, SEQUENCE_STRIDE):
            sequences.append(values[offset:offset + SEQUENCE_LENGTH].copy())
    return sequences


def dtw_distance(a: np.ndarray, b: np.ndarray, band: int = DTW_BAND) -> float:
    """Banded multivariate DTW; both sequences have the same fixed length."""
    n, m = len(a), len(b)
    if abs(n - m) > band:
        return float("inf")
    local = np.sum((a[:, None, :] - b[None, :, :]) ** 2, axis=2)
    cost = np.full((n + 1, m + 1), np.inf, dtype=np.float64)
    path_len = np.zeros((n + 1, m + 1), dtype=np.int32)
    cost[0, 0] = 0.0
    for i in range(1, n + 1):
        j_start = max(1, i - band)
        j_end = min(m, i + band)
        for j in range(j_start, j_end + 1):
            candidates = (cost[i - 1, j - 1], cost[i - 1, j], cost[i, j - 1])
            step = int(np.argmin(candidates))
            if step == 0:
                pi, pj = i - 1, j - 1
            elif step == 1:
                pi, pj = i - 1, j
            else:
                pi, pj = i, j - 1
            cost[i, j] = local[i - 1, j - 1] + cost[pi, pj]
            path_len[i, j] = path_len[pi, pj] + 1
    if not np.isfinite(cost[n, m]) or path_len[n, m] == 0:
        return float("inf")
    return float(np.sqrt(cost[n, m] / path_len[n, m]))


def nearest_template_scores(queries: list[np.ndarray], templates: list[np.ndarray]) -> np.ndarray:
    if not queries:
        return np.array([], dtype=np.float64)
    if not templates:
        raise ValueError("No owner training templates were created for DTW.")
    scores = np.empty(len(queries), dtype=np.float64)
    for qi, query in enumerate(queries):
        best = float("inf")
        for template in templates:
            d = dtw_distance(query, template)
            if d < best:
                best = d
        scores[qi] = best
    return scores


def summarize(name: str, scores: np.ndarray, threshold: float) -> dict:
    flags = scores > threshold
    n = len(scores)
    return {
        "dataset": name,
        "sequences": int(n),
        "predicted_impostor": int(flags.sum()),
        "predicted_genuine": int(n - flags.sum()),
        "predicted_impostor_rate_percent": float(100.0 * flags.mean()) if n else None,
        "median_owner_distance": float(np.median(scores)) if n else None,
        "p95_owner_distance": float(np.percentile(scores, 95)) if n else None,
    }


def main() -> None:
    print("[1/7] Loading enhanced 10-second feature indexes...")
    frames = {name: load_feature_file(cfg["features"], name) for name, cfg in DATASETS.items()}
    owner_train, owner_val, owner_holdout = split_owner(frames["owner"])
    split_counts = {"train": len(owner_train), "validation": len(owner_val), "holdout": len(owner_holdout)}
    print("Owner chronological split:", split_counts)
    if split_counts != EXPECTED_SPLIT:
        raise ValueError(f"Owner split mismatch. Expected {EXPECTED_SPLIT}, found {split_counts}")

    owner_train_windows = owner_train["timestamp_ist"].tolist()
    owner_val_windows = owner_val["timestamp_ist"].tolist()
    owner_holdout_windows = owner_holdout["timestamp_ist"].tolist()
    friend_windows = {
        name: frame.loc[frame["is_eligible"], "timestamp_ist"].tolist()
        for name, frame in frames.items() if name != "owner"
    }

    print("\n[2/7] Building raw touch-event sequences...")
    raw_events = {}
    raw_events["owner_train"] = build_event_frame(
        DATASETS["owner"]["events"], owner_train_windows, "owner training"
    )
    raw_events["owner_validation"] = build_event_frame(
        DATASETS["owner"]["events"], owner_val_windows, "owner validation"
    )
    raw_events["owner_holdout"] = build_event_frame(
        DATASETS["owner"]["events"], owner_holdout_windows, "owner holdout"
    )
    for name in ("old_friend", "new_friend_session_1", "new_friend_session_2"):
        raw_events[name] = build_event_frame(
            DATASETS[name]["events"], friend_windows[name], name
        )

    for name, event_frame in raw_events.items():
        print(f"{name:24s} events={len(event_frame):6d}", end=" ")
        seqs = make_sequences(event_frame, name)
        raw_events[name] = (event_frame, seqs)
        print(f"sequences={len(seqs):5d}")

    owner_train_event_frame = raw_events["owner_train"][0]
    if len(owner_train_event_frame) < SEQUENCE_LENGTH:
        raise ValueError("Too few owner training events for DTW sequence templates.")

    print("\n[3/7] Fitting RobustScaler on owner training events only...")
    scaler = RobustScaler(quantile_range=(10.0, 90.0))
    scaler.fit(owner_train_event_frame[EVENT_FEATURES].to_numpy(dtype=np.float64))

    scaled_sequences: dict[str, list[np.ndarray]] = {}
    for name, (event_frame, sequences) in raw_events.items():
        scaled_sequences[name] = [
            scaler.transform(seq).astype(np.float32) for seq in sequences
        ]

    owner_templates_all = scaled_sequences["owner_train"]
    if len(owner_templates_all) > MAX_TEMPLATES:
        indices = np.linspace(0, len(owner_templates_all) - 1, MAX_TEMPLATES, dtype=int)
        owner_templates = [owner_templates_all[i] for i in indices]
    else:
        owner_templates = owner_templates_all
    print(f"Owner training templates retained: {len(owner_templates)} / {len(owner_templates_all)}")

    print("\n[4/7] Scoring validation sequences and calibrating threshold...")
    val_scores = nearest_template_scores(scaled_sequences["owner_validation"], owner_templates)
    if len(val_scores) < MIN_VALIDATION_SEQUENCES:
        raise ValueError(
            f"Only {len(val_scores)} owner validation sequences were formed; need at least "
            f"{MIN_VALIDATION_SEQUENCES}. The data cannot support reliable DTW threshold calibration."
        )
    threshold = float(np.percentile(val_scores, VALIDATION_QUANTILE))
    val_frr = float(np.mean(val_scores > threshold))
    print(f"Owner validation sequences: {len(val_scores)}")
    print(f"DTW anomaly threshold (validation P{VALIDATION_QUANTILE:.0f}): {threshold:.8f}")
    print(f"Validation sequence rejection: {100.0 * val_frr:.2f}%")

    print("\n[5/7] Evaluating held-out owner and friend sequences...")
    test_score_map = {
        "owner_holdout": nearest_template_scores(scaled_sequences["owner_holdout"], owner_templates),
        "old_friend": nearest_template_scores(scaled_sequences["old_friend"], owner_templates),
        "new_friend_session_1": nearest_template_scores(scaled_sequences["new_friend_session_1"], owner_templates),
        "new_friend_session_2": nearest_template_scores(scaled_sequences["new_friend_session_2"], owner_templates),
    }
    summaries = [summarize("owner_validation", val_scores, threshold)]
    summaries.extend(summarize(name, scores, threshold) for name, scores in test_score_map.items())
    print("\n========== DTW SEQUENCE MATCHING RESULTS ==========")
    for item in summaries:
        print(
            f"{item['dataset']:26s} sequences={item['sequences']:5d} "
            f"flagged={item['predicted_impostor']:5d} "
            f"rate={item['predicted_impostor_rate_percent'] if item['predicted_impostor_rate_percent'] is not None else float('nan'):7.2f}%"
        )

    owner_scores = test_score_map["owner_holdout"]
    friend_scores = np.concatenate([
        test_score_map["old_friend"],
        test_score_map["new_friend_session_1"],
        test_score_map["new_friend_session_2"],
    ])
    if len(owner_scores) and len(friend_scores):
        y_true = np.concatenate([np.zeros(len(owner_scores), dtype=np.int64), np.ones(len(friend_scores), dtype=np.int64)])
        all_scores = np.concatenate([owner_scores, friend_scores])
        auc = float(roc_auc_score(y_true, all_scores)) if len(np.unique(y_true)) == 2 else None
        pred = (all_scores > threshold).astype(np.int64)
        bal_acc = float(balanced_accuracy_score(y_true, pred))
        tp = int(np.sum(friend_scores > threshold))
        fn = int(len(friend_scores) - tp)
        fp = int(np.sum(owner_scores > threshold))
        tn = int(len(owner_scores) - fp)
    else:
        auc = None
        bal_acc = None
        tp = fn = fp = tn = 0

    owner_frr = 100.0 * fp / max(1, fp + tn)
    friend_far = 100.0 * fn / max(1, tp + fn)
    print("\n========== HELD-OUT SUMMARY ==========")
    print(f"TP (friend sequences flagged): {tp}")
    print(f"FN (friend sequences accepted): {fn}")
    print(f"FP (owner sequences flagged): {fp}")
    print(f"TN (owner sequences accepted): {tn}")
    print(f"Owner holdout sequence FRR: {owner_frr:.2f}%")
    print(f"Combined friend sequence FAR: {friend_far:.2f}%")
    print(f"Balanced accuracy: {bal_acc:.4f}" if bal_acc is not None else "Balanced accuracy: unavailable")
    print(f"ROC-AUC: {auc:.4f}" if auc is not None else "ROC-AUC: unavailable")
    print("NOTE: DTW scores are per overlapping event sequence, not independent participants or windows.")

    # Build detailed score audit.
    score_rows = []
    for name, scores in [("owner_validation", val_scores), *test_score_map.items()]:
        for idx, score in enumerate(scores):
            score_rows.append({
                "dataset": name,
                "sequence_index": idx,
                "dtw_distance": float(score),
                "predicted_impostor": bool(score > threshold),
                "threshold": threshold,
            })
    score_df = pd.DataFrame(score_rows)

    summary = {
        "algorithm": "Owner-template multivariate Dynamic Time Warping (DTW)",
        "modality": "event-level TAP/SCROLL sequence",
        "owner_split": split_counts,
        "sequence_length_events": SEQUENCE_LENGTH,
        "sequence_stride_events": SEQUENCE_STRIDE,
        "session_gap_ms": SESSION_GAP_MS,
        "dtw_band": DTW_BAND,
        "owner_reference_templates": len(owner_templates),
        "threshold_calibration": f"{VALIDATION_QUANTILE}th percentile of genuine owner validation sequence distances",
        "threshold": threshold,
        "validation_sequence_frr_percent": 100.0 * val_frr,
        "heldout_owner_sequence_frr_percent": owner_frr,
        "combined_friend_sequence_far_percent": friend_far,
        "tp_friend_sequences": tp,
        "fn_friend_sequences": fn,
        "fp_owner_sequences": fp,
        "tn_owner_sequences": tn,
        "balanced_accuracy": bal_acc,
        "roc_auc_descriptive_sequence_level": auc,
        "dataset_summaries": summaries,
        "caveat": "Exploratory only. Sequences overlap, sample size is limited, and friend sessions are only two identities if they are distinct. Not for Android deployment without further validation.",
    }

    print("\n[6/7] Saving DTW experiment artifacts...")
    joblib_path = MODEL_DIR / "model_b_dtw_candidate.joblib"
    score_path = MODEL_DIR / "model_b_dtw_candidate_scores.csv"
    summary_path = MODEL_DIR / "model_b_dtw_candidate_summary.json"
    bundle = {
        "algorithm": "Owner-template multivariate DTW",
        "scaler": scaler,
        "feature_names": EVENT_FEATURES,
        "owner_templates": owner_templates,
        "sequence_length_events": SEQUENCE_LENGTH,
        "sequence_stride_events": SEQUENCE_STRIDE,
        "session_gap_ms": SESSION_GAP_MS,
        "dtw_band": DTW_BAND,
        "anomaly_threshold": threshold,
        "score_rule": "distance > threshold means anomalous",
    }
    joblib.dump(bundle, joblib_path)
    score_df.to_csv(score_path, index=False)
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("[7/7] Done. Production Isolation Forest and Android assets were NOT modified.")
    print("Candidate joblib:", joblib_path)
    print("Score CSV:", score_path)
    print("Summary JSON:", summary_path)


if __name__ == "__main__":
    main()
