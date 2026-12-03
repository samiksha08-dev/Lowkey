"""Audit LOWKEY enhanced feature datasets before model training.

This script does not train a model, alter datasets, or overwrite existing
Model B artifacts. It verifies the chronological owner split, checks feature
quality, and creates descriptive (not inferential) owner-vs-friend summaries.

Run from the LOWKEY project root:
    python audit_enhanced_features.py
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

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
    "acc_magnitude_diff_abs_mean",
    "acc_jerk_rms",
]

DATASETS = {
    "owner_all": Path("LOWKEY_PROCESSED/enhanced_features/enhanced_ml_features.csv"),
    "old_friend": Path("friend_test_2026-11-12/enhanced_features/enhanced_ml_features.csv"),
    "new_friend_session_1": Path("friend_test_new/session_1/enhanced_features/enhanced_ml_features.csv"),
    "new_friend_session_2": Path("friend_test_new/session_2/enhanced_features/enhanced_ml_features.csv"),
}

EXPECTED_SPLIT = {"train": 1159, "validation": 310, "holdout": 1127}


def robust_scale(values: pd.Series) -> float:
    x = pd.to_numeric(values, errors="coerce").to_numpy(dtype=float)
    x = x[np.isfinite(x)]
    if x.size == 0:
        return float("nan")
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med))) * 1.4826
    if mad > 1e-12:
        return mad
    sd = float(np.std(x, ddof=0))
    return sd if sd > 1e-12 else 0.0


def load_dataset(label: str, path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Missing {label} feature file: {path}")
    frame = pd.read_csv(path)
    required = {"timestamp_ist", "is_eligible", "acc_sample_count", *FEATURES}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")

    frame["timestamp_ist"] = pd.to_datetime(frame["timestamp_ist"], errors="coerce")
    if frame["timestamp_ist"].isna().any():
        raise ValueError(f"{label} has invalid timestamp_ist values")

    # Be robust to CSV readers that parse boolean columns as strings.
    if frame["is_eligible"].dtype == object:
        frame["is_eligible"] = (
            frame["is_eligible"].astype(str).str.strip().str.lower()
            .map({"true": True, "false": False, "1": True, "0": False})
        )
    if frame["is_eligible"].isna().any():
        raise ValueError(f"{label} has unrecognized is_eligible values")
    frame["is_eligible"] = frame["is_eligible"].astype(bool)

    for col in FEATURES + ["acc_sample_count"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    return frame.sort_values("timestamp_ist").reset_index(drop=True)


def quality_row(label: str, frame: pd.DataFrame) -> dict:
    eligible = frame.loc[frame["is_eligible"]].copy()
    x = eligible[FEATURES].to_numpy(dtype=float)
    finite_rows = np.isfinite(x).all(axis=1) if len(x) else np.array([], dtype=bool)
    missing_cells = int(eligible[FEATURES].isna().sum().sum())
    inf_cells = int(np.isinf(x).sum()) if x.size else 0
    return {
        "dataset": label,
        "all_windows": int(len(frame)),
        "eligible_windows": int(len(eligible)),
        "ineligible_windows": int((~frame["is_eligible"]).sum()),
        "eligible_rows_all_22_finite": int(finite_rows.sum()),
        "eligible_rows_with_nonfinite": int((~finite_rows).sum()) if len(finite_rows) else 0,
        "eligible_missing_feature_cells": missing_cells,
        "eligible_infinite_feature_cells": inf_cells,
        "eligible_acc_samples_min": float(eligible["acc_sample_count"].min()) if len(eligible) else None,
        "eligible_acc_samples_median": float(eligible["acc_sample_count"].median()) if len(eligible) else None,
        "duplicate_window_timestamps": int(frame["timestamp_ist"].duplicated().sum()),
        "start": str(frame["timestamp_ist"].min()),
        "end": str(frame["timestamp_ist"].max()),
    }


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


def main() -> None:
    root = Path.cwd()
    loaded: dict[str, pd.DataFrame] = {}
    for label, relative in DATASETS.items():
        path = root / relative
        loaded[label] = load_dataset(label, path)

    owner_train, owner_val, owner_holdout = split_owner(loaded["owner_all"])
    splits = {
        "train": owner_train,
        "validation": owner_val,
        "holdout": owner_holdout,
    }

    output_dir = root / "LOWKEY_PROCESSED/enhanced_features/audit"
    output_dir.mkdir(parents=True, exist_ok=True)

    print("\n========== ENHANCED FEATURE DATA QUALITY ==========")
    quality = []
    for label, frame in loaded.items():
        row = quality_row(label, frame)
        quality.append(row)
        print(
            f"{label:24s} all={row['all_windows']:5d} "
            f"eligible={row['eligible_windows']:4d} "
            f"nonfinite_eligible_rows={row['eligible_rows_with_nonfinite']} "
            f"acc_median={row['eligible_acc_samples_median']}"
        )

    print("\n========== OWNER CHRONOLOGICAL SPLIT CHECK ==========")
    split_counts = {name: int(len(frame)) for name, frame in splits.items()}
    for name, count in split_counts.items():
        expected = EXPECTED_SPLIT[name]
        status = "MATCH" if count == expected else "MISMATCH"
        print(f"{name:12s}: {count:4d} (expected {expected}) [{status}]")
    print("Owner eligible total:", int(sum(split_counts.values())))

    # Descriptive median shifts: calculate reference location/scale from owner
    # training only. These are diagnostics, not independent-sample statistics.
    reference = owner_train[FEATURES]
    records: list[dict] = []
    compare_sets = {
        "owner_validation": owner_val,
        "owner_holdout": owner_holdout,
        "old_friend": loaded["old_friend"].loc[loaded["old_friend"]["is_eligible"]],
        "new_friend_session_1": loaded["new_friend_session_1"].loc[loaded["new_friend_session_1"]["is_eligible"]],
        "new_friend_session_2": loaded["new_friend_session_2"].loc[loaded["new_friend_session_2"]["is_eligible"]],
    }
    new_combined = pd.concat(
        [compare_sets["new_friend_session_1"], compare_sets["new_friend_session_2"]],
        ignore_index=True,
    )
    compare_sets["new_friend_sessions_combined"] = new_combined

    print("\n========== DESCRIPTIVE FEATURE SHIFT ==========")
    print("Owner training is the reference. Friend windows are exploratory and correlated.")
    for dataset_name, frame in compare_sets.items():
        for feature in FEATURES:
            train_values = pd.to_numeric(reference[feature], errors="coerce")
            other_values = pd.to_numeric(frame[feature], errors="coerce")
            train_values = train_values[np.isfinite(train_values)]
            other_values = other_values[np.isfinite(other_values)]
            train_median = float(train_values.median()) if len(train_values) else np.nan
            other_median = float(other_values.median()) if len(other_values) else np.nan
            scale = robust_scale(train_values)
            shift = (
                (other_median - train_median) / scale
                if np.isfinite(scale) and scale > 1e-12 and np.isfinite(other_median)
                else np.nan
            )
            records.append({
                "dataset": dataset_name,
                "feature": feature,
                "n_windows": int(len(frame)),
                "owner_train_median": train_median,
                "owner_train_robust_scale": scale,
                "dataset_median": other_median,
                "median_shift_in_owner_robust_scales": shift,
                "dataset_zero_fraction": float((other_values == 0).mean()) if len(other_values) else np.nan,
                "dataset_unique_values": int(other_values.nunique()) if len(other_values) else 0,
            })

        # Display top five absolute median shifts for this comparison set.
        subset = [r for r in records if r["dataset"] == dataset_name]
        ranked = sorted(
            [r for r in subset if np.isfinite(r["median_shift_in_owner_robust_scales"])],
            key=lambda r: abs(r["median_shift_in_owner_robust_scales"]),
            reverse=True,
        )[:5]
        print(f"\n{dataset_name} (n={len(frame)}):")
        for item in ranked:
            print(
                f"  {item['feature']:34s} "
                f"owner_med={item['owner_train_median']:.5g} "
                f"set_med={item['dataset_median']:.5g} "
                f"shift={item['median_shift_in_owner_robust_scales']:+.2f} robust-scales"
            )

    quality_df = pd.DataFrame(quality)
    shift_df = pd.DataFrame(records)
    quality_path = output_dir / "enhanced_data_quality.csv"
    shift_path = output_dir / "enhanced_feature_median_shifts.csv"
    summary_path = output_dir / "enhanced_audit_summary.json"
    quality_df.to_csv(quality_path, index=False)
    shift_df.to_csv(shift_path, index=False)

    summary = {
        "feature_count": len(FEATURES),
        "features": FEATURES,
        "owner_split_counts": split_counts,
        "expected_owner_split_counts": EXPECTED_SPLIT,
        "owner_split_matches_original_model_b": split_counts == EXPECTED_SPLIT,
        "quality": quality,
        "interpretation_warning": (
            "Median shifts are descriptive only. Friend data represent very few "
            "participants and short, temporally correlated sessions; do not treat "
            "window-level rows or shifts as independent statistical evidence."
        ),
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n========== AUDIT FILES SAVED ==========")
    print(quality_path)
    print(shift_path)
    print(summary_path)

    problems = []
    for row in quality:
        if row["eligible_rows_with_nonfinite"] > 0:
            problems.append(f"{row['dataset']} has non-finite eligible rows")
        if row["duplicate_window_timestamps"] > 0:
            problems.append(f"{row['dataset']} has duplicate window timestamps")
    if split_counts != EXPECTED_SPLIT:
        problems.append("Owner split counts do not match the original Model B split")

    print("\n========== RESULT ==========")
    if problems:
        print("AUDIT NEEDS REVIEW:")
        for problem in problems:
            print(" -", problem)
    else:
        print("STRUCTURAL AUDIT PASSED: eligible rows are finite, timestamps unique, and owner split matches.")
        print("Feature shifts remain exploratory; they do not establish impostor-detection performance.")


if __name__ == "__main__":
    main()
