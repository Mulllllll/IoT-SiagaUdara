#!/usr/bin/env python3
"""Simulator node SIAGA UDARA — menguji server & dashboard tanpa hardware.

Menghasilkan data sintetis 3 node (permukiman, dekat sumber, latar) dengan satu episode asap,
lalu mengirimnya lewat MQTT atau HTTP (/api/ingest). Waktu bersifat "virtual": data dibuat
mundur `--hours` jam dengan jarak 5 menit, sehingga dapat dikirim cepat (replay).
p_naik di sini hanya heuristik (bukan model TinyML sungguhan).

Contoh:
  python tools/simulator.py --http http://localhost:8000 --rate 0.02
  python tools/simulator.py --mqtt localhost:1883 --rate 0.05
Server perlu `demo_mode: true` bila data dikirim sebagai replay (waktu data lampau).
"""
import argparse
import json
import math
import random
import time
import urllib.request
from collections import deque

ALPHA, BETA, GAMMA = 0.524, -0.0862, 5.75
NODES = {  # id: (PM dasar µg/m³, pengaruh episode 0..1, tunda episode (jam))
    "node-A": (18, 0.55, 1.5),
    "node-B": (30, 1.00, 0.0),
    "node-C": (11, 0.18, 3.0),
}


def envelope(h, start, ramp=5.0, hold=12.0, decay=6.0):
    if h < start:
        return 0.0
    if h < start + ramp:
        return (h - start) / ramp
    if h < start + ramp + hold:
        return 1.0
    return max(0.0, 1.0 - (h - start - ramp - hold) / decay)


def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def generate(hours=48, seed=1, episode_start=20.0, peak=230.0, now=None):
    """Yield payload dict (format sama dengan yang dikirim firmware)."""
    rnd = random.Random(seed)
    now = now or time.time()
    t0 = int(now // 300 * 300 - hours * 3600)
    hist = {n: deque(maxlen=13) for n in NODES}
    for i in range(int(hours * 12) + 1):
        ts, h = t0 + i * 300, i / 12.0
        hour = ((ts + 7 * 3600) % 86400) / 3600.0
        diur = 0.5 * (math.exp(-(((hour - 7.5) / 2) ** 2)) + math.exp(-(((hour - 17.5) / 2.5) ** 2)))
        rh_base = 75 + 15 * math.cos(2 * math.pi * (hour - 5) / 24)
        temp = 28 - 4 * math.cos(2 * math.pi * (hour - 5) / 24)
        for nid, (base, gain, delay) in NODES.items():
            smoke = gain * peak * envelope(h - delay, episode_start)
            pm = base * (1 + 0.5 * diur) + smoke
            pm = max(1.0, pm + rnd.gauss(0, 1.5 + 0.05 * pm))
            rh = min(98.0, max(35.0, rh_base + rnd.gauss(0, 2)))
            raw = max(0.0, (pm - BETA * rh - GAMMA) / ALPHA)
            pm_c = max(0.0, ALPHA * raw + BETA * rh + GAMMA)
            hist[nid].append(pm_c)
            d60 = pm_c - hist[nid][0] if len(hist[nid]) == 13 else 0.0
            yield {
                "id": nid, "ts": ts, "pm_raw": round(raw, 1), "pm_c": round(pm_c, 1),
                "t": round(temp + rnd.gauss(0, 0.3), 1), "rh": round(rh, 1),
                "p": round(1010 + 1.5 * math.sin(2 * math.pi * hour / 12), 1),
                "vbat": round(3.95 + 0.25 * math.sin(2 * math.pi * hour / 24 - math.pi / 2), 2),
                "p_up": round(sigmoid((d60 - 20) / 10), 3),
                "q": 1 if rh > 85 else 0,
            }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--http", help="URL server, mis. http://localhost:8000")
    ap.add_argument("--mqtt", help="host:port broker, mis. localhost:1883")
    ap.add_argument("--hours", type=float, default=48)
    ap.add_argument("--episode-start", type=float, default=20, help="jam ke-N episode asap dimulai")
    ap.add_argument("--rate", type=float, default=0.02, help="jeda detik antar langkah 5-menit")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if bool(a.http) == bool(a.mqtt):
        ap.error("pilih tepat satu: --http atau --mqtt")

    if a.mqtt:
        import paho.mqtt.client as mqtt
        host, port = a.mqtt.split(":")
        try:
            cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        except AttributeError:
            cl = mqtt.Client()
        cl.connect(host, int(port), 60)
        cl.loop_start()

        def send(p):
            cl.publish(f"siaga/{p['id']}/data", json.dumps(p))
    else:
        def send(p):
            req = urllib.request.Request(
                a.http.rstrip("/") + "/api/ingest", data=json.dumps(p).encode(),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()

    last, n = None, 0
    for p in generate(a.hours, a.seed, a.episode_start):
        if last is not None and p["ts"] != last and a.rate > 0:
            time.sleep(a.rate)
        send(p)
        last, n = p["ts"], n + 1
    print(f"selesai: {n} pembacaan terkirim")


if __name__ == "__main__":
    main()
