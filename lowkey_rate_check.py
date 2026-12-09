"""
LOWKEY - is the sensor sampling rate distorting the results?

Run from your project folder:
    python lowkey_rate_check.py
Check the script with fake data:
    python lowkey_rate_check.py --demo

It runs the leave-one-day-out test three ways and prints them side by side:
  A) all windows, all features            (what you already ran)
  B) only windows with 50-80 accel samples (the range your friends/live app have)
  C) B, and without the two rate-sensitive features
"""
import sys
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

# ---------------------------- SETTINGS ----------------------------
OWNER_CSV = "LOWKEY_PROCESSED/enhanced_features/enhanced_ml_features.csv"
OLD_FRIEND_CSV = "friend_test_2026-11-12/enhanced_features/enhanced_ml_features.csv"
NEW_FRIEND_CSVS = [
    "friend_test_new/session_1/enhanced_features/enhanced_ml_features.csv",
    "friend_test_new/session_2/enhanced_features/enhanced_ml_features.csv",
]
NON_FEATURES = ["timestamp_ist", "is_eligible", "acc_sample_count"]
RATE_DEPENDENT = ["acc_jerk_rms", "acc_magnitude_diff_abs_mean"]
LOW_RATE_RANGE = (50, 80)          # accelerometer samples per 10 s window
MAX_GAP_SECONDS = 30
SEGMENT_LENGTHS = [6, 12]
FALSE_ALARM_TARGETS = [0.02, 0.05]
WINDOW_SECONDS = 10

CONFIGS = [
    ("A: all windows, all features", None, []),
    ("B: only windows with 50-80 accel samples", LOW_RATE_RANGE, []),
    ("C: B, without rate-sensitive features", LOW_RATE_RANGE, RATE_DEPENDENT),
]
# ------------------------------------------------------------------


def load_eligible(path):
    df = pd.read_csv(path)
    df["ts"] = pd.to_datetime(df["timestamp_ist"], utc=True)
    df = df[df["is_eligible"].astype(str).str.lower() == "true"]
    return df.sort_values("ts").reset_index(drop=True)


def add_groups(df):
    gap = df["ts"].diff().dt.total_seconds()
    df["grp"] = ((gap.isna()) | (gap > MAX_GAP_SECONDS)).cumsum()
    return df


def segment_means(scores, groups, L):
    scores, groups = np.asarray(scores), np.asarray(groups)
    out = []
    for g in pd.unique(groups):
        s = scores[groups == g]
        if len(s) >= L:
            out.extend(np.convolve(s, np.ones(L) / L, mode="valid"))
    return np.array(out)


def keep_range(df, rng):
    if rng is None:
        return df.copy().reset_index(drop=True)
    lo, hi = rng
    return df[(df["acc_sample_count"] >= lo) &
              (df["acc_sample_count"] <= hi)].reset_index(drop=True)


def demo_frames():
    r = np.random.default_rng(0)
    def make(n, shift, start, counts):
        X = r.normal(0, 1, (n, 10)) + shift
        df = pd.DataFrame(X, columns=[f"f{i}" for i in range(10)])
        df["acc_jerk_rms"] = r.normal(0, 1, n)
        df["acc_magnitude_diff_abs_mean"] = r.normal(0, 1, n)
        df["acc_sample_count"] = r.choice(counts, n)
        df["ts"] = pd.Timestamp(start, tz="UTC") + pd.to_timedelta(np.arange(n) * 10, unit="s")
        return df
    owner = pd.concat([make(900, 0, "2026-10-28 06:00", [63, 63, 167]),
                       make(900, 0.1, "2026-10-29 06:00", [63, 90, 300]),
                       make(796, 0, "2026-10-30 06:00", [63, 63, 120])]).reset_index(drop=True)
    return owner, make(41, 0.5, "2026-11-12", [62, 63]), make(46, 0.5, "2026-11-19", [62, 63])


def run(name, owner_all, old_all, new_all, rng, drop):
    print("=" * 74)
    print(name)
    print("=" * 74)
    owner, old, new = keep_range(owner_all, rng), keep_range(old_all, rng), keep_range(new_all, rng)
    owner["day"] = owner["ts"].dt.tz_convert("Asia/Kolkata").dt.date
    new = add_groups(new)

    feats = [c for c in owner.columns
             if c not in NON_FEATURES + ["ts", "grp", "day"] + drop
             and pd.api.types.is_numeric_dtype(owner[c])]
    days = [d for d in sorted(owner["day"].unique()) if (owner["day"] == d).sum() >= 24]
    print(f"Windows kept: owner={len(owner)} old friend={len(old)} new friend={len(new)}  "
          f"features={len(feats)}")
    print("Owner windows per day:", {str(d): int((owner['day'] == d).sum()) for d in days})
    if len(old) < 5 or len(new) < 12 or len(days) < 2:
        print("Not enough windows left after filtering to evaluate this setting.\n")
        return

    oof, friend_scores = {}, []
    for d in days:
        test = add_groups(owner[owner["day"] == d].reset_index(drop=True))
        train = owner[owner["day"] != d]
        X = np.vstack([train[feats].values, old[feats].values])
        y = np.r_[np.zeros(len(train)), np.ones(len(old))]
        m = RandomForestClassifier(n_estimators=300, class_weight="balanced",
                                   min_samples_leaf=3, random_state=42, n_jobs=-1).fit(X, y)
        oof[d] = (m.predict_proba(test[feats].values)[:, 1], test["grp"].values)
        friend_scores.append(m.predict_proba(new[feats].values)[:, 1])
    s_nw = np.mean(friend_scores, axis=0)

    print("Median owner score per unseen day: " +
          "  ".join(f"{str(d)[5:]}={np.median(oof[d][0]):.3f}" for d in days))
    for L in SEGMENT_LENGTHS:
        per_day = {d: segment_means(oof[d][0], oof[d][1], L) for d in days}
        pooled = np.concatenate([v for v in per_day.values() if len(v)] or [np.array([])])
        m_nw = segment_means(s_nw, new["grp"], L)
        if len(pooled) == 0 or len(m_nw) == 0:
            print(f"--- {L*WINDOW_SECONDS}s: not enough consecutive windows ---")
            continue
        auc = roc_auc_score(np.r_[np.zeros(len(pooled)), np.ones(len(m_nw))],
                            np.r_[pooled, m_nw])
        print(f"--- {L*WINDOW_SECONDS}s groups   separation AUC={auc:.2f}   "
              f"(owner segments {len(pooled)}, friend segments {len(m_nw)}) ---")
        for t in FALSE_ALARM_TARGETS:
            thr = np.quantile(pooled, 1 - t)
            fa = "  ".join(f"{str(d)[5:]}: {(v > thr).mean()*100:4.1f}%"
                           for d, v in per_day.items() if len(v))
            print(f"   target {int(t*100)}%  friend caught {(m_nw > thr).mean()*100:5.1f}%  | owner false alarms {fa}")
    print()


def main():
    if "--demo" in sys.argv:
        owner, old, new = demo_frames()
    else:
        owner = load_eligible(OWNER_CSV)
        old = load_eligible(OLD_FRIEND_CSV)
        new = pd.concat([load_eligible(p) for p in NEW_FRIEND_CSVS]).sort_values("ts").reset_index(drop=True)

    owner["day"] = owner["ts"].dt.tz_convert("Asia/Kolkata").dt.date
    print("Accelerometer samples per window, by owner day (median / 90th percentile):")
    for d, g in owner.groupby("day"):
        print(f"  {d}: median={g['acc_sample_count'].median():.0f}  "
              f"p90={g['acc_sample_count'].quantile(.9):.0f}  windows={len(g)}  "
              f"in 50-80 range={((g['acc_sample_count']>=50)&(g['acc_sample_count']<=80)).mean()*100:.0f}%")
    print()
    for name, rng, drop in CONFIGS:
        run(name, owner, old, new, rng, drop)

    print("How to read: if B and C give much lower separation AUC than A, part of the")
    print("earlier result came from sensor rate, not behaviour. If B/C stay similar, the")
    print("rate was not the problem. Friend rows are still from ONE impostor.")


if __name__ == "__main__":
    main()
