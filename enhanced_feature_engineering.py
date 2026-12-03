"""Enhanced 10-second behavioural features for LOWKEY Model B.

Reads the existing raw TAP/SCROLL and accelerometer CSV files, applies the
project's existing data_cleaning.py functions, and writes a separate enhanced
feature dataset. It does NOT modify the original data or Model B artifacts.

Example:
python enhanced_feature_engineering.py \
  --tap-scroll path/to/tap_scroll_events.csv \
  --accelerometer path/to/accelerometer_data.csv \
  --output-dir LOWKEY_PROCESSED/enhanced_features
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from data_cleaning import clean_tap_scroll, clean_accelerometer

WINDOW_SECONDS = 10
MIN_ACCEL_SAMPLES = 30

# Keep the original Model B features and add a compact set of behavioural
# dynamics. Absolute touch coordinates are deliberately not model inputs:
# they are often dependent on the app/screen content rather than identity.
MODEL_FEATURES = [
    # Original Model B features
    "tap_count",
    "scroll_count",
    "magnitude_mean",
    "magnitude_std",
    "magnitude_min",
    "magnitude_max",
    "magnitude_rms",
    # Tap dynamics
    "tap_intertap_mean_ms",
    "tap_intertap_cv",
    "tap_duration_mean_ms",
    "tap_spatial_dispersion_px",
    # Scroll dynamics
    "scroll_duration_mean_ms",
    "scroll_displacement_mean_px",
    "scroll_displacement_std_px",
    "scroll_speed_mean_px_s",
    "scroll_vertical_ratio_mean",
    # Motion dynamics
    "x_std",
    "y_std",
    "z_std",
    "dynamic_accel_rms",
    "acc_magnitude_diff_abs_mean",
    "acc_jerk_rms",
]

TAP_FEATURES = [
    "tap_count",
    "tap_intertap_mean_ms",
    "tap_intertap_cv",
    "tap_duration_mean_ms",
    "tap_spatial_dispersion_px",
]
SCROLL_FEATURES = [
    "scroll_count",
    "scroll_duration_mean_ms",
    "scroll_displacement_mean_px",
    "scroll_displacement_std_px",
    "scroll_speed_mean_px_s",
    "scroll_vertical_ratio_mean",
]
ACC_FEATURES = [
    "magnitude_mean",
    "magnitude_std",
    "magnitude_min",
    "magnitude_max",
    "magnitude_rms",
    "x_std",
    "y_std",
    "z_std",
    "dynamic_accel_rms",
    "acc_magnitude_diff_abs_mean",
    "acc_jerk_rms",
]


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def _rms(values: pd.Series | Iterable[float]) -> float:
    array = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    array = array[np.isfinite(array)]
    if array.size == 0:
        return float("nan")
    return float(np.sqrt(np.mean(np.square(array))))


def _empty_indexed(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=columns, index=pd.DatetimeIndex([], name="timestamp_ist"))


def build_tap_features(events: pd.DataFrame, window_seconds: int) -> pd.DataFrame:
    events = events.copy()
    events["event_type"] = events["event_type"].astype("string").str.strip().str.upper()
    events["window_start"] = events["timestamp_ist"].dt.floor(f"{window_seconds}s")

    taps = events.loc[events["event_type"].eq("TAP")].copy()
    if taps.empty:
        return _empty_indexed(TAP_FEATURES)

    taps["duration_num"] = _numeric(taps, "duration_ms")
    taps["x_num"] = _numeric(taps, "x_position")
    taps["y_num"] = _numeric(taps, "y_position")

    # A within-window standard deviation for X and Y describes the spread of
    # tap locations without using absolute screen positions.
    tap_summary = taps.groupby("window_start").agg(
        tap_count=("event_type", "size"),
        tap_duration_mean_ms=("duration_num", "mean"),
        tap_x_std_px=("x_num", lambda s: s.std(ddof=0)),
        tap_y_std_px=("y_num", lambda s: s.std(ddof=0)),
    )
    tap_summary["tap_spatial_dispersion_px"] = np.sqrt(
        np.square(tap_summary["tap_x_std_px"].fillna(0.0))
        + np.square(tap_summary["tap_y_std_px"].fillna(0.0))
    )

    # Inter-tap interval is calculated from the preceding tap only (causal).
    # Intervals over one window are excluded so long idle gaps do not dominate
    # a feature intended to describe active tapping cadence.
    taps = taps.sort_values("timestamp")
    intervals = taps["timestamp"].diff().astype("float64")
    intervals = intervals.where((intervals > 0) & (intervals <= window_seconds * 1000))
    taps["intertap_interval_ms"] = intervals
    interval_summary = taps.groupby("window_start")["intertap_interval_ms"].agg(
        tap_intertap_mean_ms="mean",
        tap_intertap_std_ms="std",
    )
    tap_summary = tap_summary.join(interval_summary, how="left")
    tap_summary["tap_intertap_cv"] = (
        tap_summary["tap_intertap_std_ms"]
        / tap_summary["tap_intertap_mean_ms"].replace(0, np.nan)
    )

    result = tap_summary[[
        "tap_count",
        "tap_intertap_mean_ms",
        "tap_intertap_cv",
        "tap_duration_mean_ms",
        "tap_spatial_dispersion_px",
    ]].copy()
    result.index.name = "timestamp_ist"
    return result


def build_scroll_features(events: pd.DataFrame, window_seconds: int) -> pd.DataFrame:
    events = events.copy()
    events["event_type"] = events["event_type"].astype("string").str.strip().str.upper()
    events["window_start"] = events["timestamp_ist"].dt.floor(f"{window_seconds}s")

    scrolls = events.loc[events["event_type"].eq("SCROLL")].copy()
    if scrolls.empty:
        return _empty_indexed(SCROLL_FEATURES)

    scrolls["duration_num"] = _numeric(scrolls, "duration_ms")
    scrolls["dx_num"] = _numeric(scrolls, "scroll_delta_x")
    scrolls["dy_num"] = _numeric(scrolls, "scroll_delta_y")
    scrolls["displacement_px"] = np.hypot(scrolls["dx_num"], scrolls["dy_num"])

    duration_seconds = scrolls["duration_num"] / 1000.0
    scrolls["speed_px_s"] = scrolls["displacement_px"] / duration_seconds.where(duration_seconds > 0)

    direction_total = scrolls["dx_num"].abs() + scrolls["dy_num"].abs()
    scrolls["vertical_ratio"] = (
        scrolls["dy_num"].abs() / direction_total.where(direction_total > 0)
    )

    result = scrolls.groupby("window_start").agg(
        scroll_count=("event_type", "size"),
        scroll_duration_mean_ms=("duration_num", "mean"),
        scroll_displacement_mean_px=("displacement_px", "mean"),
        scroll_displacement_std_px=("displacement_px", lambda s: s.std(ddof=0)),
        scroll_speed_mean_px_s=("speed_px_s", "mean"),
        scroll_vertical_ratio_mean=("vertical_ratio", "mean"),
    )
    result.index.name = "timestamp_ist"
    return result


def build_accelerometer_features(acc: pd.DataFrame, window_seconds: int) -> pd.DataFrame:
    acc = acc.copy()
    for axis in ("x", "y", "z"):
        acc[axis] = _numeric(acc, axis)
    acc = acc.dropna(subset=["x", "y", "z", "timestamp_ist"]).copy()
    if acc.empty:
        raise ValueError("No valid accelerometer rows remain after cleaning.")

    acc["window_start"] = acc["timestamp_ist"].dt.floor(f"{window_seconds}s")
    acc["magnitude"] = np.sqrt(
        np.square(acc["x"]) + np.square(acc["y"]) + np.square(acc["z"])
    )

    grouped = acc.groupby("window_start", sort=True)
    mean_axes = grouped[["x", "y", "z"]].transform("mean")
    acc["dynamic_magnitude"] = np.sqrt(
        np.square(acc[["x", "y", "z"]].to_numpy() - mean_axes.to_numpy()).sum(axis=1)
    )

    # Magnitude change and jerk are calculated only between adjacent samples
    # within the same 10-second window. Invalid/large time gaps are ignored.
    acc["magnitude_diff_abs"] = grouped["magnitude"].diff().abs()
    dt_seconds = grouped["timestamp"].diff().astype("float64") / 1000.0
    dx = grouped["x"].diff()
    dy = grouped["y"].diff()
    dz = grouped["z"].diff()
    jerk = np.sqrt(np.square(dx) + np.square(dy) + np.square(dz)) / dt_seconds.where(
        (dt_seconds >= 0.005) & (dt_seconds <= 1.0)
    )
    acc["jerk_magnitude"] = jerk.replace([np.inf, -np.inf], np.nan)

    grouped = acc.groupby("window_start", sort=True)
    result = grouped.agg(
        acc_sample_count=("x", "size"),
        x_std=("x", "std"),
        y_std=("y", "std"),
        z_std=("z", "std"),
        magnitude_mean=("magnitude", "mean"),
        magnitude_std=("magnitude", "std"),
        magnitude_min=("magnitude", "min"),
        magnitude_max=("magnitude", "max"),
        magnitude_rms=("magnitude", _rms),
        dynamic_accel_rms=("dynamic_magnitude", _rms),
        acc_magnitude_diff_abs_mean=("magnitude_diff_abs", "mean"),
        acc_jerk_rms=("jerk_magnitude", _rms),
    )
    result.index.name = "timestamp_ist"
    return result


def build_enhanced_features(
    tap_raw: pd.DataFrame,
    acc_raw: pd.DataFrame,
    window_seconds: int = WINDOW_SECONDS,
    minimum_accelerometer_samples: int = MIN_ACCEL_SAMPLES,
) -> tuple[pd.DataFrame, dict]:
    required_touch = {"timestamp", "event_type"}
    required_acc = {"timestamp", "x", "y", "z"}
    missing_touch = sorted(required_touch - set(tap_raw.columns))
    missing_acc = sorted(required_acc - set(acc_raw.columns))
    if missing_touch:
        raise ValueError(f"TAP/SCROLL file is missing columns: {missing_touch}")
    if missing_acc:
        raise ValueError(f"Accelerometer file is missing columns: {missing_acc}")

    # Reuse the exact project's timestamp, sorting and duplicate-cleaning logic.
    touch = clean_tap_scroll(tap_raw)
    acc = clean_accelerometer(acc_raw)

    tap_features = build_tap_features(touch, window_seconds)
    scroll_features = build_scroll_features(touch, window_seconds)
    touch_features = tap_features.join(scroll_features, how="outer")
    acc_features = build_accelerometer_features(acc, window_seconds)

    all_windows = touch_features.index.union(acc_features.index).sort_values()
    if len(all_windows) == 0:
        raise ValueError("No 10-second windows found in the input files.")

    # Create a continuous 10-second timeline, matching the original pipeline's
    # fixed-window approach. This also preserves inactive windows for auditing.
    full_index = pd.date_range(
        start=all_windows.min(),
        end=all_windows.max(),
        freq=f"{window_seconds}s",
        tz=all_windows.tz,
        name="timestamp_ist",
    )
    result = pd.concat(
        [touch_features.reindex(full_index), acc_features.reindex(full_index)],
        axis=1,
    )

    # No TAP/SCROLL event in a window means count/summary features are zero.
    # Missing accelerometer statistics remain NaN and fail eligibility checks.
    for column in TAP_FEATURES + SCROLL_FEATURES:
        result[column] = pd.to_numeric(result[column], errors="coerce").fillna(0.0)
    result["tap_count"] = result["tap_count"].astype("int64")
    result["scroll_count"] = result["scroll_count"].astype("int64")
    result["acc_sample_count"] = pd.to_numeric(
        result["acc_sample_count"], errors="coerce"
    ).fillna(0).astype("int64")

    finite_features = np.isfinite(
        result[MODEL_FEATURES].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    ).all(axis=1)
    has_touch = (result["tap_count"] > 0) | (result["scroll_count"] > 0)
    enough_acc = result["acc_sample_count"] >= minimum_accelerometer_samples
    result["is_eligible"] = has_touch & enough_acc & finite_features

    result = result.reset_index()
    report = {
        "window_seconds": int(window_seconds),
        "minimum_accelerometer_samples": int(minimum_accelerometer_samples),
        "raw_touch_rows": int(len(tap_raw)),
        "clean_touch_rows": int(len(touch)),
        "tap_events": int(touch["event_type"].astype("string").str.upper().eq("TAP").sum()),
        "scroll_events": int(touch["event_type"].astype("string").str.upper().eq("SCROLL").sum()),
        "raw_accelerometer_rows": int(len(acc_raw)),
        "clean_accelerometer_rows": int(len(acc)),
        "windows": int(len(result)),
        "touch_active_windows": int(has_touch.sum()),
        "eligible_windows": int(result["is_eligible"].sum()),
        "model_feature_count": int(len(MODEL_FEATURES)),
        "model_features": MODEL_FEATURES,
    }
    return result, report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build enhanced 10-second LOWKEY touch and motion features."
    )
    parser.add_argument("--tap-scroll", required=True, help="Raw TAP/SCROLL event CSV")
    parser.add_argument("--accelerometer", required=True, help="Raw accelerometer CSV")
    parser.add_argument("--output-dir", required=True, help="Separate output folder")
    parser.add_argument("--window-seconds", type=int, default=WINDOW_SECONDS)
    parser.add_argument(
        "--minimum-accelerometer-samples",
        type=int,
        default=MIN_ACCEL_SAMPLES,
    )
    args = parser.parse_args()

    if args.window_seconds <= 0:
        raise ValueError("--window-seconds must be positive")
    if args.minimum_accelerometer_samples < 1:
        raise ValueError("--minimum-accelerometer-samples must be at least 1")

    tap_path = Path(args.tap_scroll)
    acc_path = Path(args.accelerometer)
    output_dir = Path(args.output_dir)
    if not tap_path.exists():
        raise FileNotFoundError(f"TAP/SCROLL file not found: {tap_path}")
    if not acc_path.exists():
        raise FileNotFoundError(f"Accelerometer file not found: {acc_path}")
    output_dir.mkdir(parents=True, exist_ok=True)

    print("[1/3] Reading raw event and sensor files...")
    tap_raw = pd.read_csv(tap_path)
    acc_raw = pd.read_csv(acc_path)

    print("[2/3] Cleaning and calculating enhanced features...")
    features, report = build_enhanced_features(
        tap_raw,
        acc_raw,
        window_seconds=args.window_seconds,
        minimum_accelerometer_samples=args.minimum_accelerometer_samples,
    )

    features_path = output_dir / "enhanced_ml_features.csv"
    report_path = output_dir / "enhanced_feature_report.json"
    dictionary_path = output_dir / "enhanced_feature_columns.json"

    print("[3/3] Saving separate enhanced outputs...")
    features.to_csv(features_path, index=False)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    dictionary = {
        "window_seconds": args.window_seconds,
        "model_features": MODEL_FEATURES,
        "feature_groups": {
            "tap": [name for name in MODEL_FEATURES if name.startswith("tap_")],
            "scroll": [name for name in MODEL_FEATURES if name.startswith("scroll_")],
            "accelerometer": [name for name in MODEL_FEATURES if name not in ("tap_count", "scroll_count") and not name.startswith("tap_") and not name.startswith("scroll_")],
        },
        "eligibility": (
            "At least one TAP or SCROLL event, at least the configured minimum "
            "accelerometer samples, and finite values for all model features."
        ),
        "notes": [
            "Touch coordinates are represented by within-window spread, not absolute means.",
            "Inter-tap intervals use the preceding tap and exclude gaps longer than one window.",
            "Scroll speed is displacement magnitude divided by positive event duration.",
            "Dynamic acceleration is calculated after subtracting each window's axis means.",
            "Jerk uses adjacent sensor samples within the same window and ignores gaps outside 5 ms to 1 s.",
            "This script does not train a model or alter existing Model B artifacts.",
        ],
    }
    dictionary_path.write_text(json.dumps(dictionary, indent=2), encoding="utf-8")

    print("\n===== ENHANCED FEATURE SUMMARY =====")
    for key, value in report.items():
        if key != "model_features":
            print(f"{key}: {value}")
    print("Model features:", ", ".join(MODEL_FEATURES))
    print("\nSaved:")
    print(" -", features_path)
    print(" -", report_path)
    print(" -", dictionary_path)
    print("\nOriginal datasets and Model B model files were not modified.")


if __name__ == "__main__":
    main()
