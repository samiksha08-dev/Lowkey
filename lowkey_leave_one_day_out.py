"""
LOWKEY - threshold that survives day-to-day drift (leave-one-day-out).

Run from your project folder:
    python lowkey_leave_one_day_out.py
Check the script with fake data:
    python lowkey_leave_one_day_out.py --demo

For each owner day, the model is trained WITHOUT that day (owner data of the
other days + old friend) and then scores that day. Pooling those scores shows
how the owner looks on a day the model has never seen, which is what the
threshold has to cope with in real life.
Note: this is a new development protocol, it does not reuse your
train/validation/holdout split.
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
MAX_GAP_SECONDS = 30
SEGMENT_LENGTHS = [3, 6, 12]          # windows of 10 s
OWNER_FALSE_ALARM_TARGETS = [0.01, 0.02, 0.05]
WINDOW_SECONDS = 10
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


def demo_frames():
    rng = np.random.default_rng(0)
    def make(n, shift, start):
        X = rng.normal(0, 1, (n, 10)) + shift
        df = pd.DataFrame(X, columns=[f"f{i}" for i in range(10)])
        df["ts"] = pd.Timestamp(start, tz="UTC") + pd.to_timedelta(np.arange(n) * 10, unit="s")
        return df
    owner = pd.concat([make(900, 0, "2026-10-28 06:00"),
                       make(900, 0.1, "2026-10-29 06:00"),
                       make(796, 0, "2026-10-30 06:00")]).reset_index(drop=True)
    return owner, make(41, 0.5, "2026-11-12"), make(46, 0.5, "2026-11-19")


def main():
    if "--demo" in sys.argv:
        owner, old, new = demo_frames()
    else:
        owner = load_eligible(OWNER_CSV)
        old = load_eligible(OLD_FRIEND_CSV)
        new = pd.concat([load_eligible(p) for p in NEW_FRIEND_CSVS]).sort_values("ts").reset_index(drop=True)

    owner["day"] = owner["ts"].dt.tz_convert("Asia/Kolkata").dt.date
    new = add_groups(new)
    feats = [c for c in owner.columns
             if c not in NON_FEATURES + ["ts", "grp", "day"]
             and pd.api.types.is_numeric_dtype(owner[c])]

    days = sorted(owner["day"].unique())
    print("Owner windows per day:", {str(d): int((owner['day'] == d).sum()) for d in days})
    print(f"Features used: {len(feats)}\n")

    oof = {}                       # day -> (scores, groups)
    friend_scores = []             # friend scored by every fold model
    for d in days:
        test = add_groups(owner[owner["day"] == d].reset_index(drop=True))
        train = owner[owner["day"] != d]
        X = np.vstack([train[feats].values, old[feats].values])
        y = np.r_[np.zeros(len(train)), np.ones(len(old))]
        rf = RandomForestClassifier(n_estimators=300, class_weight="balanced",
                                    min_samples_leaf=3, random_state=42, n_jobs=-1).fit(X, y)
        oof[d] = (rf.predict_proba(test[feats].values)[:, 1], test["grp"].values)
        friend_scores.append(rf.predict_proba(new[feats].values)[:, 1])
        print(f"  held out {d}: model trained on the other days, scored {len(test)} owner windows")
    s_nw = np.mean(friend_scores, axis=0)
    print()

    print("Median owner score per unseen day (a big difference = day-to-day drift):")
    for d in days:
        print(f"  {d}: median={np.median(oof[d][0]):.3f}  "
              f"95th pct={np.quantile(oof[d][0], .95):.3f}")
    print()

    for L in SEGMENT_LENGTHS:
        per_day = {d: segment_means(oof[d][0], oof[d][1], L) for d in days}
        pooled = np.concatenate([v for v in per_day.values() if len(v)])
        m_nw = segment_means(s_nw, new["grp"], L)
        if len(pooled) == 0 or len(m_nw) == 0:
            print(f"--- {L} windows ({L*WINDOW_SECONDS}s): not enough consecutive windows ---\n")
            continue
        auc = roc_auc_score(np.r_[np.zeros(len(pooled)), np.ones(len(m_nw))],
                            np.r_[pooled, m_nw])
        print(f"--- Look at {L} windows together ({L*WINDOW_SECONDS}s)   "
              f"AUC owner-vs-friend = {auc:.2f} ---")
        header = f"{'target FA':>9} {'threshold':>9} | {'friend caught':>13} | owner false alarms per unseen day"
        print(header)
        for target in OWNER_FALSE_ALARM_TARGETS:
            thr = np.quantile(pooled, 1 - target)
            per_day_fa = "  ".join(
                f"{str(d)[5:]}: {(v > thr).mean()*100:4.1f}%" for d, v in per_day.items() if len(v))
            print(f"{int(target*100):>8}% {thr:>9.3f} | {(m_nw > thr).mean()*100:>12.1f}% | {per_day_fa}")
        print(f"   (segments: owner {len(pooled)}, friend {len(m_nw)})\n")

    print("How to read: the threshold is picked from owner scores on days the model")
    print("never saw. If 'owner false alarms per unseen day' differ a lot between days,")
    print("a fixed threshold is not safe and the system needs per-day adaptation or more owner days.")
    print("Caveat: friend rows still come from ONE impostor (3 stretches).")


if __name__ == "__main__":
    main()
