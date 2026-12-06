"""Logika murni SIAGA UDARA (tanpa I/O) agar mudah diuji.

Pers. (2) subindeks ISPU  ·  Pers. (3) indeks risiko R(t)
Pers. (4) IDW             ·  Pers. (6) aturan peringatan + histeresis
"""
import math

# --- Penanda kualitas data: HARUS sama dengan firmware/src/main.cpp ---------
Q_RH_HIGH, Q_RANGE, Q_STUCK, Q_SENSOR_FAIL = 1, 2, 4, 8
Q_BME_FAIL, Q_LOW_BAT, Q_NO_TIME, Q_WARMUP = 16, 32, 64, 128
BAD_MASK = Q_STUCK | Q_SENSOR_FAIL  # data bertanda ini tidak ikut rata-rata ISPU
FLAG_TEXT = {
    Q_RH_HIGH: "RH tinggi",
    Q_RANGE: "di atas rentang sensor",
    Q_STUCK: "pembacaan macet",
    Q_SENSOR_FAIL: "sensor PM gagal",
    Q_BME_FAIL: "BME280 gagal",
    Q_LOW_BAT: "baterai lemah",
    Q_NO_TIME: "waktu node tidak valid",
    Q_WARMUP: "riwayat belum cukup",
}


def flag_names(q):
    return [txt for bit, txt in FLAG_TEXT.items() if int(q or 0) & bit]


# --- ISPU PM2.5 (rata-rata 24 jam), segmen (Xb, Xa, Ib, Ia) -----------------
# VERIFIKASI ulang terhadap lampiran Permen LHK P.14/MENLHK/IKLIM/2020.
ISPU_SEGMENTS = [
    (0.0, 15.5, 0, 50),
    (15.5, 55.4, 50, 100),
    (55.4, 150.4, 100, 200),
    (150.4, 250.4, 200, 300),
    (250.4, 500.0, 300, 500),
]
CATEGORIES = ["Baik", "Sedang", "Tidak Sehat", "Sangat Tidak Sehat", "Berbahaya"]
_CAT_UPPER = (50, 100, 200, 300)  # batas atas subindeks tiap kategori


def ispu_pm25(x):
    """Pers. (2): interpolasi linear per segmen. None -> None."""
    if x is None:
        return None
    x = max(0.0, float(x))
    for xb, xa, ib, ia in ISPU_SEGMENTS:
        if x <= xa:
            return (ia - ib) / (xa - xb) * (x - xb) + ib
    return 500.0


def category_index(ispu):
    if ispu is None:
        return None
    for k, ub in enumerate(_CAT_UPPER):
        if ispu <= ub:
            return k
    return 4


# --- Indeks Risiko ISPA lokal, pers. (3) ------------------------------------
def risk_index(ispu, dpm30, d_hours, p_up, weights, d_ref_pm30, d_ref_hours):
    """R = w1*Pn + w2*Tn + w3*Dn + w4*p_naik, semuanya dinormalkan ke [0, 1]."""
    s = sum(weights) or 1.0
    w = [x / s for x in weights]
    pn = min(1.0, max(0.0, (ispu or 0.0) / 300.0))
    tn = min(1.0, max(0.0, dpm30 / d_ref_pm30)) if d_ref_pm30 > 0 else 0.0
    dn = min(1.0, max(0.0, d_hours / d_ref_hours)) if d_ref_hours > 0 else 0.0
    pu = min(1.0, max(0.0, p_up or 0.0))
    r = w[0] * pn + w[1] * tn + w[2] * dn + w[3] * pu
    return r, {"Pn": pn, "Tn": tn, "Dn": dn, "p_up": pu}


# --- IDW, pers. (4) ----------------------------------------------------------
def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def idw(points, lat, lon, power=2.0, max_km=15.0, eps_km=0.02):
    """points: [(lat, lon, nilai)]. Titik tanpa sensor dalam radius max_km
    ditaksir; di luar radius -> None. Baseline: tidak memodelkan arah angin."""
    num = den = 0.0
    for la, lo, v in points:
        d = haversine_km(lat, lon, la, lo)
        if d <= eps_km:
            return v
        if d > max_km:
            continue
        w = d ** -power
        num += w * v
        den += w
    return num / den if den > 0 else None


# --- Aturan peringatan + histeresis, pers. (6) -------------------------------
def step_level(level, up, down, r, thetas, delta, m, n, h):
    """Satu langkah evaluasi untuk satu penerima.

    thetas : ambang naik [θ1, θ2, θ3] (θ_k = θ − δ_k untuk penerima peka)
    naik   : r >= ambang level lebih tinggi selama m evaluasi berturut-turut
    turun  : r <= ambang level sekarang − h selama n evaluasi berturut-turut
    Return : (level, up, down, berubah)
    """
    th = [t - delta for t in thetas]
    cand = sum(1 for t in th if r >= t)  # level tertinggi yang ambangnya terpenuhi
    if cand > level:
        up += 1
        if up >= m:
            return cand, 0, 0, True
        return level, up, 0, False
    up = 0
    if level > 0 and r <= th[level - 1] - h:
        down += 1
        if down >= n:
            return cand, 0, 0, True
        return level, 0, down, False
    return level, 0, 0, False
