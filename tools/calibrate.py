#!/usr/bin/env python3
"""Estimasi koefisien koreksi PM2.5 (pers. 1):  PMc = α·PMraw + β·RH + γ

Pakai data ko-lokasi: node di samping alat referensi / stasiun resmi selama beberapa hari–minggu.

  --node  log.csv   dari kartu SD node  (kolom: ts, pm_raw, rh)
  --ref   ref.csv   alat referensi      (kolom: ts, pm25_ref)   ts = epoch detik
  --tol   300       toleransi pencocokan waktu (detik)

Keluaran: koefisien siap tempel ke firmware/src/config.h dan server/config.yaml, serta MAE/RMSE/R²
pada blok waktu uji (30% terakhir) — sebelum dan sesudah koreksi.
"""
import argparse
import sys

import numpy as np
import pandas as pd


def metrics(y, yhat):
    e = yhat - y
    ss_res, ss_tot = float((e ** 2).sum()), float(((y - y.mean()) ** 2).sum())
    return float(np.abs(e).mean()), float(np.sqrt((e ** 2).mean())), 1 - ss_res / ss_tot if ss_tot else float("nan")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--node", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--tol", type=float, default=300)
    a = ap.parse_args()

    node = pd.read_csv(a.node)[["ts", "pm_raw", "rh"]].dropna().sort_values("ts")
    ref = pd.read_csv(a.ref)[["ts", "pm25_ref"]].dropna().sort_values("ts")
    df = pd.merge_asof(node, ref, on="ts", tolerance=a.tol, direction="nearest").dropna()
    n = len(df)
    print(f"pasangan data terpadu: {n}")
    if n < 500:
        print("PERINGATAN: < 500 pasangan; koefisien belum tepercaya. Kumpulkan beberapa hari lagi, "
              "sebaiknya mencakup RH rendah–tinggi dan konsentrasi rendah–tinggi.")
    if n < 30:
        sys.exit("Data terlalu sedikit untuk regresi.")

    cut = int(n * 0.7)                      # blok waktu: latih 70% awal, uji 30% akhir
    tr, te = df.iloc[:cut], df.iloc[cut:]
    A = np.c_[tr["pm_raw"], tr["rh"], np.ones(len(tr))]
    (al, be, ga), *_ = np.linalg.lstsq(A, tr["pm25_ref"].values, rcond=None)

    y = te["pm25_ref"].values
    corrected = np.maximum(0, al * te["pm_raw"].values + be * te["rh"].values + ga)
    for name, yhat in (("mentah (tanpa koreksi)", te["pm_raw"].values), ("terkoreksi", corrected)):
        mae, rmse, r2 = metrics(y, yhat)
        print(f"{name:<24} MAE={mae:6.2f}  RMSE={rmse:6.2f}  R²={r2:5.2f}")

    # fit ulang pada seluruh data untuk koefisien akhir
    A = np.c_[df["pm_raw"], df["rh"], np.ones(n)]
    (al, be, ga), *_ = np.linalg.lstsq(A, df["pm25_ref"].values, rcond=None)
    print("\n// firmware/src/config.h")
    print(f"#define ALPHA {al:.4f}f\n#define BETA  {be:.4f}f\n#define GAMMA {ga:.4f}f")
    print("\n# server/config.yaml  (calibration:)")
    print(f"alpha: {al:.4f}\nbeta: {be:.4f}\ngamma: {ga:.4f}")
    print("\nCatatan: model linear tunggal; periksa residu terhadap RH tinggi (>85%) dan konsentrasi "
          "tinggi, serta ulangi kalibrasi bila sensor diganti atau musim berubah.")


if __name__ == "__main__":
    main()
