"""
LOWKEY - does combining many windows catch impostors?

Run from your project folder (the one that contains LOWKEY_PROCESSED):
    python lowkey_aggregation_test.py
Check the script itself with fake data:
    python lowkey_aggregation_test.py --demo

Needs: pandas, numpy, scikit-learn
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

# Your original chronological split of the ELIGIBLE owner windows
N_TRAIN, N_VAL, N_HOLD = 1159, 310, 1127

# Columns that are not behaviour features.
# acc_sample_count is left out on purpose: it depends on how often the phone
# delivered sensor readings (it was 259 for the friend vs 45 in one owner row),
# so it can identify the recording session instead of the person.
NON_FEATURES = ["timestamp_ist", "is_eligible", "acc_sample_count"]

# Windows count as "one stretch of use" if neighbours are at most this many
# seconds apart. Segments never jump across a bigger gap. Use None to ignore.
MAX_GAP_SECONDS = 30

SEGMENT_LENGTHS = [1, 3, 6, 12]     # in windows (1 window = 10 s)
OWNER_FALSE_ALARM_TARGETS = [0.05, 0.10]
WINDOW_SECONDS = 10
# ------------------------------------------------------------------


def load_eligible(path):
    df = pd.read_csv(path)
    df["ts"] = pd.to_datetime(df["timestamp_ist"], utc=True)
    df = df[df["is_eligible"].astype(str).str.lower() == "true"]
    return df.sort_values("ts").reset_index(drop=True)


def add_groups(df):
    """Label each window with a 'stretch id' so segments stay inside a stretch."""
    if MAX_GAP_SECONDS is None:
        df["grp"] = 0
    else:
        gap = df["ts"].diff().dt.total_seconds()
        df["grp"] = ((gap.isna()) | (gap > MAX_GAP_SECONDS)).cumsum()
    return df


def segment_means(scores, groups, L):
    """Average score over every run of L consecutive windows in one stretch."""
    scores, groups = np.asarray(scores), np.asarray(groups)
    out = []
    for g in pd.unique(groups):
        s = scores[groups == g]
        if len(s) >= L:
            out.extend(np.convolve(s, np.ones(L) / L, mode="valid"))
    return np.array(out)


def describe(name, df):
    sizes = df.groupby("grp").size()
    print(f"  {name:<22} windows={len(df):>5}  stretches={len(sizes):>4}  "
          f"longest={sizes.max():>4}  stretches>=12 windows={(sizes >= 12).sum()}")


def demo_frames():
    rng = np.random.default_rng(0)
    def make(n, shift, start):
        X = rng.normal(0, 1, (n, 10)) + shift
        df = pd.DataFrame(X, columns=[f"f{i}" for i in range(10)])
        df["ts"] = pd.Timestamp(start, tz="UTC") + pd.to_timedelta(np.arange(n) * 10, unit="s")
        return df
    owner = make(2596, 0, "2026-10-28")
    friend_old = make(41, 0.5, "2026-11-12")
    friend_new = make(46, 0.5, "2026-11-19")
    return owner, friend_old, friend_new


def main():
    if "--demo" in sys.argv:
        owner, old, new = demo_frames()
    else:
        owner = load_eligible(OWNER_CSV)
        old = load_eligible(OLD_FRIEND_CSV)
        new = pd.concat([load_eligible(p) for p in NEW_FRIEND_CSVS]).sort_values("ts").reset_index(drop=True)

    print(f"Eligible windows found: owner={len(owner)} (expected {N_TRAIN+N_VAL+N_HOLD}), "
          f"old friend={len(old)} (expected 41), new friend={len(new)} (expected 46)")
    if len(owner) != N_TRAIN + N_VAL + N_HOLD:
        print("  WARNING: owner count differs from your split sizes, so the split below "
              "may not match your earlier experiments.")

    owner = owner.sort_values("ts").reset_index(drop=True)
    tr = owner.iloc[:N_TRAIN]
    va = owner.iloc[N_TRAIN:N_TRAIN + N_VAL].copy()
    ho = owner.iloc[N_TRAIN + N_VAL:N_TRAIN + N_VAL + N_HOLD].copy()
    va, ho, new = add_groups(va.reset_index(drop=True)), add_groups(ho.reset_index(drop=True)), add_groups(new)

    feats = [c for c in owner.columns
             if c not in NON_FEATURES + ["ts", "grp"] and pd.api.types.is_numeric_dtype(owner[c])]
    print(f"\nUsing {len(feats)} features: {feats}\n")

    print("Stretches of consecutive windows:")
    describe("owner validation", va)
    describe("owner holdout", ho)
    describe("new friend (test)", new)
    print()

    X = np.vstack([tr[feats].values, old[feats].values])
    y = np.r_[np.zeros(len(tr)), np.ones(len(old))]
    rf = RandomForestClassifier(n_estimators=300, class_weight="balanced",
                                min_samples_leaf=3, random_state=42, n_jobs=-1).fit(X, y)

    s_va = rf.predict_proba(va[feats].values)[:, 1]
    s_ho = rf.predict_proba(ho[feats].values)[:, 1]
    s_nw = rf.predict_proba(new[feats].values)[:, 1]

    for target in OWNER_FALSE_ALARM_TARGETS:
        print(f"=== Threshold chosen on owner VALIDATION so the owner is falsely "
              f"flagged ~{int(target*100)}% of the time ===")
        print(f"{'windows':>8} {'time':>6} | {'owner false alarms':>19} | "
              f"{'new friend caught':>18} | {'AUC':>5} | segments (owner/friend)")
        for L in SEGMENT_LENGTHS:
            m_va = segment_means(s_va, va["grp"], L)
            m_ho = segment_means(s_ho, ho["grp"], L)
            m_nw = segment_means(s_nw, new["grp"], L)
            if min(len(m_va), len(m_ho), len(m_nw)) == 0:
                print(f"{L:>8} {L*WINDOW_SECONDS:>5}s |  not enough consecutive windows")
                continue
            thr = np.quantile(m_va, 1 - target)
            fa = (m_ho > thr).mean() * 100
            caught = (m_nw > thr).mean() * 100
            auc = roc_auc_score(np.r_[np.zeros(len(m_ho)), np.ones(len(m_nw))],
                                np.r_[m_ho, m_nw])
            print(f"{L:>8} {L*WINDOW_SECONDS:>5}s | {fa:>17.1f}% | {caught:>16.1f}% | "
                  f"{auc:>5.2f} | {len(m_ho)}/{len(m_nw)}")
        print()

    # ---------- DIAGNOSTIC (optimistic, only to see the potential) ----------
    print("=== DIAGNOSTIC: threshold taken from the owner HOLDOUT itself "
          "(optimistic, not a fair test) ===")
    print(f"{'windows':>8} {'time':>6} | {'owner FA target':>15} | "
          f"{'new friend caught':>18}")
    for target in OWNER_FALSE_ALARM_TARGETS:
        for L in SEGMENT_LENGTHS:
            m_ho = segment_means(s_ho, ho["grp"], L)
            m_nw = segment_means(s_nw, new["grp"], L)
            if len(m_ho) == 0 or len(m_nw) == 0:
                continue
            thr = np.quantile(m_ho, 1 - target)
            print(f"{L:>8} {L*WINDOW_SECONDS:>5}s | {int(target*100):>14}% | "
                  f"{(m_nw > thr).mean()*100:>16.1f}%")
    print()

    print("=== Average suspicion score (0 = looks like owner, 1 = looks like impostor) ===")
    m12 = segment_means(s_ho, ho["grp"], 12)
    if len(m12):
        print(f"  Owner holdout, 12-window averages: median={np.median(m12):.3f}  "
              f"95th pct={np.quantile(m12, .95):.3f}  max={m12.max():.3f}")
    m12v = segment_means(s_va, va["grp"], 12)
    if len(m12v):
        print(f"  Owner validation, 12-window averages: median={np.median(m12v):.3f}  "
              f"95th pct={np.quantile(m12v, .95):.3f}  max={m12v.max():.3f}")
    for g in pd.unique(new["grp"]):
        s = s_nw[(new["grp"] == g).values]
        print(f"  New friend stretch {g}: {len(s)} windows, average score={s.mean():.3f}, "
              f"windows above 0.5: {(s > 0.5).sum()}")
    print()

    print("How to read: each row looks at the last N windows together.")
    print("'new friend caught' = share of friend stretches flagged suspicious.")
    print("If it rises with N while owner false alarms stay near the target, "
          "aggregation works.")
    print("Caveat: one impostor, overlapping stretches -> feasibility signal, not proof.")


if __name__ == "__main__":
    main()
