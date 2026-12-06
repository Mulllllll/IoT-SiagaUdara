#!/usr/bin/env python3
"""Latih model TinyML "kategori ISPU naik dalam 1–3 jam" dan ekspor ke firmware.

Model = pohon keputusan kecil (laporan 3.2) yang diekspor menjadi if-else C: tanpa pustaka
inferensi, muat di ESP32-S3, dan tidak perlu kuantisasi. Keluaran daun = peluang p_naik.

Data masuk (pilih salah satu):
  --csv log.csv      log.csv dari kartu SD node (kolom: ts,pm_raw,pm_c,t,rh,p,...), idealnya berbulan-bulan
                     dan memuat episode asap/puncak emisi, dikalibrasi terhadap alat referensi.
  --synthetic        data sintetis HANYA untuk menguji alur — hasilnya bukan bukti kinerja.

Contoh:
  python tools/train_tinyml.py --synthetic --days 120 --out firmware/src/tinyml_model.h
  python tools/train_tinyml.py --csv log.csv --out firmware/src/tinyml_model.h

Urutan & definisi fitur HARUS sama dengan buildFeatures() di firmware/src/main.cpp.
"""
import argparse
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import confusion_matrix, fbeta_score, f1_score, precision_score, recall_score
from sklearn.tree import DecisionTreeClassifier

STEP_MIN = 5                      # = CYCLE_S/60 di firmware
WIN24 = 288                       # 24 jam / 5 menit
H_LO, H_HI = 12, 36               # horizon label: 1–3 jam = 12..36 langkah
FEATURES = ["pm_c", "d10", "d30", "d60", "pm24", "temp", "rh", "pres", "dp3h", "hour_sin", "hour_cos"]
ISPU_X = [0, 15.5, 55.4, 150.4, 250.4, 500]      # verifikasi dengan Permen LHK P.14/2020
ISPU_I = [0, 50, 100, 200, 300, 500]
CAT_UB = [50, 100, 200, 300]


def category(pm):
    """Kategori ISPU 0..4 dari konsentrasi PM2.5 (NaN tetap NaN)."""
    pm = np.asarray(pm, dtype=float)
    cat = np.digitize(np.interp(pm, ISPU_X, ISPU_I), CAT_UB, right=True).astype(float)
    cat[np.isnan(pm)] = np.nan
    return cat


# --------------------------------------------------------------------- data
def load_csv(path):
    df = pd.read_csv(path)
    need = {"ts", "pm_c", "t", "rh", "p"}
    if not need <= set(df.columns):
        sys.exit(f"CSV harus memuat kolom {sorted(need)}; ditemukan {list(df.columns)}")
    df["time"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert("Asia/Jakarta")
    df = df.set_index("time").sort_index()[["pm_c", "t", "rh", "p"]]
    df = df.resample(f"{STEP_MIN}min").mean().interpolate(limit=3)  # tambal celah ≤ 15 menit
    return df.rename(columns={"t": "temp", "p": "pres"})


def synthetic(days, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=days * 288, freq=f"{STEP_MIN}min", tz="Asia/Jakarta")
    n, hour = len(idx), idx.hour.values + idx.minute.values / 60
    base = 14 + 6 * (np.exp(-((hour - 7.5) / 2) ** 2) + np.exp(-((hour - 17.5) / 2.5) ** 2))
    noise, e = np.zeros(n), rng.normal(0, 1.2, n)
    for i in range(1, n):
        noise[i] = 0.97 * noise[i - 1] + e[i]
    smoke, k = np.zeros(n), 0
    while True:                    # rata-rata satu episode asap per ~10 hari
        k += int(rng.exponential(10 * 288))
        if k >= n:
            break
        prof = np.concatenate([np.linspace(0, 1, int(rng.integers(24, 96))), np.ones(int(rng.integers(36, 288))),
                               np.linspace(1, 0, int(rng.integers(36, 144)))])
        end = min(n, k + len(prof))
        smoke[k:end] += rng.uniform(70, 300) * prof[: end - k] * (1 + 0.1 * rng.standard_normal(end - k))
        k = end
    pm = np.clip(base + noise + smoke, 1, 600)
    return pd.DataFrame({
        "pm_c": pm,
        "temp": 28 - 4 * np.cos(2 * np.pi * (hour - 5) / 24) + rng.normal(0, .3, n),
        "rh": np.clip(75 + 15 * np.cos(2 * np.pi * (hour - 5) / 24) + rng.normal(0, 2, n), 30, 98),
        "pres": 1010 + np.sin(2 * np.pi * hour / 12) + np.cumsum(rng.normal(0, .05, n)) * .3,
    }, index=idx)


# ------------------------------------------------------------ fitur & label
def make_features(df):
    pm, f = df["pm_c"], pd.DataFrame(index=df.index)
    f["pm_c"] = pm
    for name, k in (("d10", 2), ("d30", 6), ("d60", 12)):
        f[name] = pm - pm.shift(k)
    f["pm24"] = pm.rolling(WIN24, min_periods=12).mean()
    f["temp"], f["rh"], f["pres"] = df["temp"], df["rh"], df["pres"]
    f["dp3h"] = df["pres"] - df["pres"].shift(36)
    h = df.index.hour + df.index.minute / 60
    f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * h / 24), np.cos(2 * np.pi * h / 24)
    return f[FEATURES]


def make_labels(pm24):
    """y=1 bila kategori ISPU (rata-rata 24 jam) pada t+1..t+3 jam lebih tinggi dari kategori sekarang."""
    cat = pd.Series(category(pm24.values), index=pm24.index)
    fut = cat.rolling(H_HI - H_LO + 1).max().shift(-H_HI)   # maks kategori di [t+12, t+36]
    return (fut > cat).astype(float).where(fut.notna() & cat.notna()), cat


# ------------------------------------------------------------------ evaluasi
def evaluate(name, y, pred, cat):
    p = precision_score(y, pred, zero_division=0)
    r = recall_score(y, pred, zero_division=0)
    f1 = f1_score(y, pred, zero_division=0)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    d = np.diff(np.concatenate([[0], pred, [0]]))
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
    false_runs = sum(1 for s, e in zip(starts, ends) if y[s:e].sum() == 0)
    days = len(y) * STEP_MIN / 1440
    rises = np.where(cat[1:] > cat[:-1])[0] + 1             # saat kategori benar-benar naik
    leads = []
    for tau in rises:
        lo, hi = max(0, tau - H_HI), tau - H_LO + 1
        hit = np.where(pred[lo:hi] == 1)[0] if hi > lo else []
        if len(hit):
            leads.append((tau - (lo + hit[0])) * STEP_MIN)
    print(f"{name:<22} P={p:.2f} R={r:.2f} F1={f1:.2f} | TP={tp} FP={fp} FN={fn} TN={tn} | "
          f"peringatan/hari={len(starts) / days:.2f} palsu/hari={false_runs / days:.2f} | "
          f"kejadian terdeteksi={len(leads)}/{len(rises)} lead rata-rata="
          f"{(np.mean(leads) if leads else float('nan')):.0f} mnt")
    return dict(precision=p, recall=r, f1=f1)


# -------------------------------------------------------------------- ekspor
def export_header(clf, thr, path, summary):
    t, out = clf.tree_, []

    def rec(node, depth):
        pad = "  " * depth
        if t.children_left[node] == -1:
            v = t.value[node][0]
            out.append(f"{pad}return {v[1] / v.sum():.4f}f;")
            return
        out.append(f"{pad}if (f[{t.feature[node]}] <= {np.float32(t.threshold[node]):.6f}f) {{")
        rec(t.children_left[node], depth + 1)
        out.append(f"{pad}}} else {{")
        rec(t.children_right[node], depth + 1)
        out.append(f"{pad}}}")

    rec(0, 1)
    head = f"""// DIBUAT OTOMATIS oleh tools/train_tinyml.py — jangan diedit manual.
// {summary}
// Fitur (urutan tetap): {", ".join(f"[{i}] {n}" for i, n in enumerate(FEATURES))}
#pragma once
#define SIAGA_N_FEATURES {len(FEATURES)}
#define SIAGA_P_THRESHOLD {thr:.2f}f   // ambang peluang untuk "prakiraan kenaikan" lokal

// Peluang kategori ISPU naik dalam 1–3 jam (0..1).
static inline float siaga_tinyml_predict(const float *f) {{
"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(head + "\n".join(out) + "\n}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--csv")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--out", default="firmware/src/tinyml_model.h")
    a = ap.parse_args()
    if bool(a.csv) == a.synthetic:
        ap.error("pilih tepat satu: --csv atau --synthetic")

    df = synthetic(a.days) if a.synthetic else load_csv(a.csv)
    X = make_features(df)
    y, cat = make_labels(X["pm24"])
    ok = X.notna().all(axis=1) & y.notna()
    X, y, cat, pm_now = X[ok], y[ok].astype(int).values, cat[ok].values, df.loc[ok, "pm_c"].values
    n = len(X)
    if n < 2000:
        sys.exit(f"Data terlalu sedikit ({n} baris berguna). Kumpulkan lebih banyak data.")

    # Pemisahan BLOK WAKTU + jeda 3 jam (purge) agar label masa depan tidak bocor antar-blok.
    i1, i2, gap = int(.6 * n), int(.8 * n), H_HI
    tr, va, te = slice(0, i1 - gap), slice(i1, i2 - gap), slice(i2, n)
    print(f"baris: latih={len(y[tr])} validasi={len(y[va])} uji={len(y[te])} | "
          f"proporsi kelas positif: latih={y[tr].mean():.3f} uji={y[te].mean():.3f}")
    if y[tr].sum() == 0 or y[va].sum() == 0:
        sys.exit("Tidak ada kenaikan kategori pada blok latih/validasi: data belum memuat episode berbahaya.")

    # Pilih kedalaman & ambang lewat F2 pada validasi (recall episode berbahaya diprioritaskan).
    best = None
    for depth in (3, 4, 5, 6, 8):
        clf = DecisionTreeClassifier(max_depth=depth, min_samples_leaf=40, random_state=0).fit(X.iloc[tr], y[tr])
        pv = clf.predict_proba(X.iloc[va])[:, 1]
        for thr in np.linspace(.10, .90, 33):
            f2 = fbeta_score(y[va], pv >= thr, beta=2, zero_division=0)
            if best is None or f2 > best[0]:
                best = (f2, depth, float(thr), clf)
    f2, depth, thr, clf = best
    print(f"terpilih: kedalaman={depth}, ambang={thr:.2f}, F2 validasi={f2:.2f}, daun={clf.get_n_leaves()}\n")

    yt, ct = y[te], cat[te]
    print("=== Uji (blok waktu terakhir) ===")
    evaluate("Persistensi (tak naik)", yt, np.zeros_like(yt), ct)
    naive = (category(pm_now[te]) > ct).astype(int)         # kategori dari nilai terkini > kategori 24 jam
    evaluate("Ambang tunggal (kini)", yt, naive, ct)
    m = evaluate("TinyML pohon keputusan", yt, (clf.predict_proba(X.iloc[te])[:, 1] >= thr).astype(int), ct)

    summary = f"kedalaman={depth}, ambang={thr:.2f}, F1 uji={m['f1']:.2f}, data={'sintetis' if a.synthetic else a.csv}"
    export_header(clf, thr, a.out, summary)
    print(f"\nModel diekspor ke {a.out}")
    if a.synthetic:
        print("PERINGATAN: model dilatih pada data SINTETIS — hanya untuk menguji alur. Latih ulang dengan data nyata.")


if __name__ == "__main__":
    main()
