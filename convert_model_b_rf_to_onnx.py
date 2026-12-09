"""Convert the frozen LOWKEY multi-participant Random Forest candidate into ONNX.

- Reads:
    LOWKEY_PROCESSED/model/multi_participant_candidate/lowkey_model_b_rf_multi_participant.joblib
    LOWKEY_PROCESSED/model/multi_participant_candidate/frozen_threshold_and_features.json
    LOWKEY_PROCESSED/model/multi_participant_candidate/lowkey_model_b_rf_metadata.json
- Exports SEPARATE candidate ONNX artifacts (never touching Isolation Forest):
    LOWKEY_PROCESSED/model/multi_participant_candidate/lowkey_model_b_rf_multi_participant.onnx
    LOWKEY_PROCESSED/model/multi_participant_candidate/lowkey_model_b_rf_onnx_metadata.json
    app/src/main/assets/lowkey_model_b_rf_multi_participant.onnx
    app/src/main/assets/lowkey_model_b_rf_onnx_metadata.json
- Also exports non-P06 parity test vectors to:
    app/src/androidTest/assets/rf_onnx_parity_vectors.json
  for end-to-end verification inside onnxruntime-android on the Samsung device.

Run from the LOWKEY project root:
    python convert_model_b_rf_to_onnx.py
"""
from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from enhanced_feature_engineering import MODEL_FEATURES, build_enhanced_features
from train_model_b_multi_participant import (
    EXPECTED_OWNER_SPLIT,
    IMPOSTOR_SOURCES,
    OWNER_PATH,
    load_and_validate,
    split_owner_chronological,
)

BASE = Path(__file__).resolve().parent
CANDIDATE_DIR = BASE / "LOWKEY_PROCESSED" / "model" / "multi_participant_candidate"
ASSETS_DIR = BASE / "app" / "src" / "main" / "assets"
TEST_ASSETS_DIR = BASE / "app" / "src" / "androidTest" / "assets"

JOBLIB_PATH = CANDIDATE_DIR / "lowkey_model_b_rf_multi_participant.joblib"
FROZEN_PATH = CANDIDATE_DIR / "frozen_threshold_and_features.json"
META_IN_PATH = CANDIDATE_DIR / "lowkey_model_b_rf_metadata.json"

ONNX_OUT_PATH = CANDIDATE_DIR / "lowkey_model_b_rf_multi_participant.onnx"
ONNX_META_OUT_PATH = CANDIDATE_DIR / "lowkey_model_b_rf_onnx_metadata.json"

ASSET_ONNX_PATH = ASSETS_DIR / "lowkey_model_b_rf_multi_participant.onnx"
ASSET_META_PATH = ASSETS_DIR / "lowkey_model_b_rf_onnx_metadata.json"
PARITY_TEST_PATH = TEST_ASSETS_DIR / "rf_onnx_parity_vectors.json"

EXPECTED_FROZEN_THRESHOLD = 0.7421402995903369
INPUT_NAME = "features"
OUTPUT_NAME = "impostor_probability"


# ---------------------------------------------------------------------------
# Minimal spec-exact ONNX protobuf serializer & independent parser/evaluator
# (Matches lowkey_model_b_compact.onnx: IR v13, opset ""=17, ai.onnx.ml=3)
# ---------------------------------------------------------------------------
def _encode_varint(val: int) -> bytes:
    if val < 0:
        val &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _field_varint(field_num: int, val: int) -> bytes:
    return _encode_varint((field_num << 3) | 0) + _encode_varint(val)


def _field_bytes(field_num: int, data: bytes) -> bytes:
    return _encode_varint((field_num << 3) | 2) + _encode_varint(len(data)) + data


def _field_str(field_num: int, text: str) -> bytes:
    return _field_bytes(field_num, text.encode("utf-8"))


def _pack_varints(values: list[int]) -> bytes:
    return b"".join(_encode_varint(v) for v in values)


def _make_tensor_proto_double(name: str, values: np.ndarray) -> bytes:
    arr = np.asarray(values, dtype="<f8")
    parts = [
        _field_varint(1, arr.size),          # dims: [N]
        _field_varint(2, 11),                # data_type: DOUBLE (11)
        _field_str(8, name),                 # name
        _field_bytes(9, arr.tobytes()),      # raw_data
    ]
    return b"".join(parts)


def _make_attr_int(name: str, val: int) -> bytes:
    return b"".join([
        _field_str(1, name),
        _field_varint(3, val),               # i
        _field_varint(20, 2),                # type = INT (2)
    ])


def _make_attr_str(name: str, val: str) -> bytes:
    return b"".join([
        _field_str(1, name),
        _field_str(4, val),                  # s
        _field_varint(20, 3),                # type = STRING (3)
    ])


def _make_attr_tensor(name: str, tensor_bytes: bytes) -> bytes:
    return b"".join([
        _field_str(1, name),
        _field_bytes(5, tensor_bytes),       # t
        _field_varint(20, 4),                # type = TENSOR (4)
    ])


def _make_attr_ints(name: str, values: list[int]) -> bytes:
    return b"".join([
        _field_str(1, name),
        _field_bytes(8, _pack_varints(values)),  # packed repeated int64 ints
        _field_varint(20, 7),                    # type = INTS (7)
    ])


def _make_attr_strings(name: str, values: list[str]) -> bytes:
    parts = [_field_str(1, name)]
    for s in values:
        parts.append(_field_str(9, s))       # repeated bytes strings
    parts.append(_field_varint(20, 8))       # type = STRINGS (8)
    return b"".join(parts)


def _make_value_info_float_2d(name: str, second_dim: int) -> bytes:
    # TensorShapeProto: dim=[{}, {dim_value=second_dim}]
    dim0 = b""
    dim1 = _field_varint(1, second_dim)
    shape = _field_bytes(1, dim0) + _field_bytes(1, dim1)
    # TypeProto.Tensor: elem_type=1 (FLOAT), shape=...
    tensor_type = _field_varint(1, 1) + _field_bytes(2, shape)
    type_proto = _field_bytes(1, tensor_type)
    return _field_str(1, name) + _field_bytes(2, type_proto)


def _make_node(
    op_type: str,
    inputs: list[str],
    outputs: list[str],
    attrs: list[bytes],
    domain: str | None = None,
) -> bytes:
    parts = []
    for inp in inputs:
        parts.append(_field_str(1, inp))
    for out in outputs:
        parts.append(_field_str(2, out))
    parts.append(_field_str(4, op_type))
    for a in attrs:
        parts.append(_field_bytes(5, a))
    if domain:
        parts.append(_field_str(7, domain))
    return b"".join(parts)


def _make_opset_id(domain: str, version: int) -> bytes:
    return _field_str(1, domain) + _field_varint(2, version)


def build_rf_onnx_bytes(rf_model, n_features: int) -> tuple[bytes, dict]:
    nodes_treeids: list[int] = []
    nodes_nodeids: list[int] = []
    nodes_featureids: list[int] = []
    nodes_modes: list[str] = []
    nodes_values: list[float] = []
    nodes_truenodeids: list[int] = []
    nodes_falsenodeids: list[int] = []
    nodes_missing_value_tracks_true: list[int] = []

    target_treeids: list[int] = []
    target_nodeids: list[int] = []
    target_ids: list[int] = []
    target_weights: list[float] = []

    total_nodes = 0
    total_leaves = 0

    for tree_id, estimator in enumerate(rf_model.estimators_):
        tree = estimator.tree_
        left_children = tree.children_left
        right_children = tree.children_right
        for node_id in range(tree.node_count):
            nodes_treeids.append(tree_id)
            nodes_nodeids.append(node_id)
            nodes_missing_value_tracks_true.append(0)

            left = int(left_children[node_id])
            right = int(right_children[node_id])
            if left != -1:
                nodes_featureids.append(int(tree.feature[node_id]))
                nodes_modes.append("BRANCH_LEQ")
                nodes_values.append(float(tree.threshold[node_id]))
                nodes_truenodeids.append(left)
                nodes_falsenodeids.append(right)
            else:
                nodes_featureids.append(0)
                nodes_modes.append("LEAF")
                nodes_values.append(0.0)
                nodes_truenodeids.append(0)
                nodes_falsenodeids.append(0)

                counts = tree.value[node_id, 0]
                denom = float(counts[0] + counts[1])
                p_impostor = float(counts[1]) / denom if denom > 0.0 else 0.0

                target_treeids.append(tree_id)
                target_nodeids.append(node_id)
                target_ids.append(0)
                target_weights.append(p_impostor)
                total_leaves += 1
        total_nodes += tree.node_count

    values_tensor = _make_tensor_proto_double(
        "tree_thresholds", np.asarray(nodes_values, dtype=np.float64)
    )
    weights_tensor = _make_tensor_proto_double(
        "leaf_impostor_probabilities", np.asarray(target_weights, dtype=np.float64)
    )

    cast_node = _make_node(
        "Cast",
        [INPUT_NAME],
        ["features_double"],
        [_make_attr_int("to", 11)],  # TensorProto.DOUBLE
    )
    tree_node = _make_node(
        "TreeEnsembleRegressor",
        ["features_double"],
        [OUTPUT_NAME],
        [
            _make_attr_str("aggregate_function", "AVERAGE"),
            _make_attr_int("n_targets", 1),
            _make_attr_ints("nodes_falsenodeids", nodes_falsenodeids),
            _make_attr_ints("nodes_featureids", nodes_featureids),
            _make_attr_ints("nodes_missing_value_tracks_true", nodes_missing_value_tracks_true),
            _make_attr_strings("nodes_modes", nodes_modes),
            _make_attr_ints("nodes_nodeids", nodes_nodeids),
            _make_attr_ints("nodes_treeids", nodes_treeids),
            _make_attr_ints("nodes_truenodeids", nodes_truenodeids),
            _make_attr_tensor("nodes_values_as_tensor", values_tensor),
            _make_attr_str("post_transform", "NONE"),
            _make_attr_ints("target_ids", target_ids),
            _make_attr_ints("target_nodeids", target_nodeids),
            _make_attr_ints("target_treeids", target_treeids),
            _make_attr_tensor("target_weights_as_tensor", weights_tensor),
        ],
        domain="ai.onnx.ml",
    )

    graph_proto = b"".join([
        _field_bytes(1, cast_node),
        _field_bytes(1, tree_node),
        _field_str(2, "LOWKEY_MultiParticipant_RandomForest"),
        _field_bytes(11, _make_value_info_float_2d(INPUT_NAME, n_features)),
        _field_bytes(12, _make_value_info_float_2d(OUTPUT_NAME, 1)),
    ])

    model_proto = b"".join([
        _field_varint(1, 13),  # IR version 13 (matching lowkey_model_b_compact.onnx)
        _field_str(2, "LOWKEY"),
        _field_str(3, "1.0"),
        _field_bytes(7, graph_proto),
        _field_bytes(8, _make_opset_id("", 17)),
        _field_bytes(8, _make_opset_id("ai.onnx.ml", 3)),
    ])

    stats = {
        "trees": len(rf_model.estimators_),
        "total_nodes": total_nodes,
        "total_leaves": total_leaves,
        "onnx_bytes": len(model_proto),
    }
    return model_proto, stats


# ---------------------------------------------------------------------------
# Independent protobuf read-back evaluator for verification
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
            raise ValueError(f"Unsupported wire type {wt}")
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


def _eval_serialized_onnx(onnx_bytes: bytes, x_float32: np.ndarray) -> np.ndarray:
    m = _parse_pb_msg(onnx_bytes)
    assert m[1][0][1] == 13
    g = _parse_pb_msg(bytes(m[7][0][1]))
    assert len(g[1]) == 2

    tree_node = _parse_pb_msg(bytes(g[1][1][1]))
    assert bytes(tree_node[4][0][1]).decode("utf-8") == "TreeEnsembleRegressor"
    attrs: dict[str, object] = {}
    for _, ab in tree_node[5]:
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
            tm = _parse_pb_msg(bytes(am[5][0][1]))
            attrs[aname] = np.frombuffer(bytes(tm[9][0][1]), dtype="<f8").copy()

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

    trees: dict[int, dict[int, tuple[bool, int, float, int, int]]] = {}
    for i in range(len(tree_ids)):
        trees.setdefault(int(tree_ids[i]), {})[int(node_ids[i])] = (
            modes[i] == "LEAF",
            int(feat_ids[i]),
            float(vals[i]),
            int(trues[i]),
            int(falses[i]),
        )
    weights = {(int(t_tree[i]), int(t_node[i])): float(t_w[i]) for i in range(len(t_w))}

    x_double = np.asarray(x_float32, dtype=np.float32).astype(np.float64)
    n = x_double.shape[0]
    prob_sum = np.zeros(n, dtype=np.float64)
    for tid, nodes in trees.items():
        cur = np.zeros(n, dtype=np.int64)
        active = np.ones(n, dtype=bool)
        while active.any():
            for idx in np.flatnonzero(active):
                nid = int(cur[idx])
                is_leaf, fidx, thr, tr, fa = nodes[nid]
                if is_leaf:
                    prob_sum[idx] += weights[(tid, nid)]
                    active[idx] = False
                else:
                    cur[idx] = tr if x_double[idx, fidx] <= thr else fa
    return (prob_sum / len(trees)).astype(np.float32).astype(np.float64)


def main() -> None:
    print("[1/5] Loading frozen Random Forest candidate and specifications...")
    bundle = joblib.load(JOBLIB_PATH)
    frozen_spec = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    rf_meta = json.loads(META_IN_PATH.read_text(encoding="utf-8"))

    rf_model = bundle["model"]
    features = list(frozen_spec["features"])
    threshold = float(frozen_spec["frozen_threshold"])

    assert features == list(MODEL_FEATURES), "Feature list mismatch vs enhanced_feature_engineering.py"
    assert abs(threshold - EXPECTED_FROZEN_THRESHOLD) < 1e-15, f"Unexpected threshold {threshold}"
    assert abs(float(rf_meta["impostor_probability_threshold"]) - threshold) < 1e-15

    print(f"Trees: {len(rf_model.estimators_)}, Features: {len(features)}, Threshold: {threshold}")

    print("[2/5] Serializing Random Forest to compact ONNX graph...")
    onnx_bytes, stats = build_rf_onnx_bytes(rf_model, len(features))
    print(f"Built ONNX graph: {stats}")

    print("[3/5] Verifying Python vs ONNX parity on Owner Val + Holdout + Dev Impostors (P06 NOT used)...")
    owner_raw = load_and_validate("OWNER", OWNER_PATH)
    owner_train, owner_val, owner_holdout = split_owner_chronological(owner_raw)
    assert {
        "train": len(owner_train),
        "validation": len(owner_val),
        "holdout": len(owner_holdout),
    } == EXPECTED_OWNER_SPLIT

    dev_frames = []
    for src in IMPOSTOR_SOURCES:
        assert src["participant"] != "P06"
        df = load_and_validate(f"{src['participant']}_{src['session']}", src["path"], expected_columns=list(owner_raw.columns))
        elig = df.loc[df["is_eligible"]].copy()
        elig["participant"] = src["participant"]
        dev_frames.append(elig)
    dev_impostors = pd.concat(dev_frames, ignore_index=True)

    eval_df = pd.concat([owner_val, owner_holdout, dev_impostors], ignore_index=True)
    X_f32 = np.ascontiguousarray(eval_df[features].to_numpy(dtype=np.float32))
    py_probs = rf_model.predict_proba(eval_df[features])[:, 1]
    onnx_probs = _eval_serialized_onnx(onnx_bytes, X_f32)

    abs_err = np.abs(py_probs - onnx_probs)
    max_err = float(abs_err.max())
    mean_err = float(abs_err.mean())
    py_flags = py_probs >= threshold
    onnx_flags = onnx_probs >= threshold
    mismatches = int(np.count_nonzero(py_flags != onnx_flags))

    print(f"Evaluated rows: {len(eval_df)} (Val={len(owner_val)}, Holdout={len(owner_holdout)}, DevImp={len(dev_impostors)})")
    print(f"Python prob range: [{py_probs.min():.6f}, {py_probs.max():.6f}]")
    print(f"ONNX   prob range: [{onnx_probs.min():.6f}, {onnx_probs.max():.6f}]")
    print(f"Max abs error: {max_err:.3e}, Mean abs error: {mean_err:.3e}, Threshold mismatches: {mismatches}")

    if max_err > 1e-6 or mismatches != 0:
        raise RuntimeError(f"Parity check failed: max_err={max_err}, mismatches={mismatches}")

    print("[4/5] Saving separate ONNX model and metadata (preserving existing Isolation Forest)...")
    ONNX_OUT_PATH.write_bytes(onnx_bytes)

    onnx_metadata = {
        "model_name": "LOWKEY Model B Multi-Participant RF Candidate",
        "algorithm": "RandomForestClassifier",
        "trees": stats["trees"],
        "total_nodes": stats["total_nodes"],
        "total_leaves": stats["total_leaves"],
        "features": features,
        "feature_count": len(features),
        "input_name": INPUT_NAME,
        "output_name": OUTPUT_NAME,
        "input_contract": "Twenty-two raw FLOAT32 features from enhanced_feature_engineering.py (no StandardScaler)",
        "minimum_accelerometer_samples": 30,
        "window_seconds": 10,
        "impostor_probability_threshold": threshold,
        "decision_rule": "impostor_probability >= impostor_probability_threshold means SUSPICIOUS",
        "class_mapping": {"0": "GENUINE", "1": "IMPOSTOR"},
        "python_onnx_parity_rows": int(len(eval_df)),
        "maximum_python_onnx_probability_error": max_err,
        "mean_python_onnx_probability_error": mean_err,
        "threshold_mismatches": mismatches,
    }
    ONNX_META_OUT_PATH.write_text(json.dumps(onnx_metadata, indent=2), encoding="utf-8")

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ONNX_OUT_PATH, ASSET_ONNX_PATH)
    shutil.copy2(ONNX_META_OUT_PATH, ASSET_META_PATH)

    print("[5/5] Exporting parity test vectors (for onnxruntime-android device verification)...")
    # Pick 25 lowest/highest probability windows from Owner Holdout and 25 from Dev Impostors
    # including boundary windows near 0.7421402995903369
    holdout_probs = rf_model.predict_proba(owner_holdout[features])[:, 1]
    dev_probs = rf_model.predict_proba(dev_impostors[features])[:, 1]

    holdout_idx = np.unique(np.concatenate([
        np.argsort(holdout_probs)[:10],
        np.argsort(np.abs(holdout_probs - threshold))[:10],
        np.argsort(-holdout_probs)[:5],
    ]))
    dev_idx = np.unique(np.concatenate([
        np.argsort(dev_probs)[:5],
        np.argsort(np.abs(dev_probs - threshold))[:10],
        np.argsort(-dev_probs)[:10],
    ]))

    vectors = []
    for label, frame, probs, idxs in [
        ("owner_holdout", owner_holdout, holdout_probs, holdout_idx),
        ("dev_impostor", dev_impostors, dev_probs, dev_idx),
    ]:
        for i in idxs:
            row = frame.iloc[int(i)]
            p = float(probs[int(i)])
            vectors.append({
                "source": label,
                "features": [float(row[f]) for f in features],
                "accelerometer_sample_count": int(row["acc_sample_count"]),
                "python_impostor_probability": p,
                "expected_suspicious": bool(p >= threshold),
            })

    # Also build one raw event window from P05 processed CSVs (dev set, non-P06)
    # to test end-to-end Kotlin 22-feature calculation parity vs enhanced_feature_engineering.py.
    p05_tap_df = pd.read_csv(BASE / "imposter_data" / "P05" / "session_1" / "processed" / "tap_scroll_events.csv")
    p05_acc_df = pd.read_csv(BASE / "imposter_data" / "P05" / "session_1" / "processed" / "accelerometer_data.csv")
    p05_feat_df, _ = build_enhanced_features(p05_tap_df, p05_acc_df)
    p05_elig = p05_feat_df.loc[p05_feat_df["is_eligible"]].copy()
    p05_probs = rf_model.predict_proba(p05_elig[features])[:, 1]
    best_pos = int(np.argmax(p05_probs))
    target_row = p05_elig.iloc[best_pos]
    target_start_ms = int(pd.Timestamp(target_row["timestamp_ist"]).timestamp() * 1000)
    target_end_ms = target_start_ms + 10_000

    # Prior tap timestamp for causal intertap check
    all_taps = p05_tap_df.loc[p05_tap_df["event_type"].astype(str).str.upper() == "TAP"]
    prev_taps = all_taps.loc[all_taps["timestamp"] < target_start_ms, "timestamp"]
    prev_tap_ms = int(prev_taps.max()) if not prev_taps.empty else None

    win_touch = p05_tap_df.loc[
        (p05_tap_df["timestamp"] >= target_start_ms) & (p05_tap_df["timestamp"] < target_end_ms)
    ].sort_values("timestamp")
    win_acc = p05_acc_df.loc[
        (p05_acc_df["timestamp"] >= target_start_ms) & (p05_acc_df["timestamp"] < target_end_ms)
    ].sort_values("timestamp")

    raw_window_fixture = {
        "source": "P05_session_1_max_prob_window",
        "window_start_ms": target_start_ms,
        "window_end_ms": target_end_ms,
        "previous_tap_timestamp_ms": prev_tap_ms,
        "touch_events": [
            {
                "timestamp": int(r["timestamp"]),
                "event_type": str(r["event_type"]),
                "x_position": None if pd.isna(r["x_position"]) else float(r["x_position"]),
                "y_position": None if pd.isna(r["y_position"]) else float(r["y_position"]),
                "duration_ms": None if pd.isna(r["duration_ms"]) else int(r["duration_ms"]),
                "scroll_delta_x": None if pd.isna(r["scroll_delta_x"]) else int(r["scroll_delta_x"]),
                "scroll_delta_y": None if pd.isna(r["scroll_delta_y"]) else int(r["scroll_delta_y"]),
            }
            for _, r in win_touch.iterrows()
        ],
        "accelerometer_records": [
            {
                "timestamp": int(r["timestamp"]),
                "x": float(r["x"]),
                "y": float(r["y"]),
                "z": float(r["z"]),
                "accuracy": int(r["accuracy"]),
            }
            for _, r in win_acc.iterrows()
        ],
        "expected_features": {f: float(target_row[f]) for f in features},
        "expected_python_probability": float(p05_probs[best_pos]),
        "expected_suspicious": bool(float(p05_probs[best_pos]) >= threshold),
    }

    TEST_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    PARITY_TEST_PATH.write_text(
        json.dumps(
            {
                "threshold": threshold,
                "features": features,
                "vectors": vectors,
                "raw_window_fixture": raw_window_fixture,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print("Saved:")
    print(" -", ONNX_OUT_PATH)
    print(" -", ONNX_META_OUT_PATH)
    print(" -", ASSET_ONNX_PATH)
    print(" -", ASSET_META_PATH)
    print(" -", PARITY_TEST_PATH)


if __name__ == "__main__":
    main()
