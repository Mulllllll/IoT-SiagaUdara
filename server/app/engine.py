"""Mesin SIAGA UDARA: simpan data -> snapshot node -> IDW -> R(t) per penerima -> peringatan."""
import threading
import time
from datetime import datetime, timedelta, timezone

from . import core

WIB = timezone(timedelta(hours=7))
MIN_SAMPLES = 6  # minimal sampel (~30 menit) sebelum rata-rata jendela ISPU dipakai


def _f(v):
    try:
        x = float(v)
        return x if x == x else None  # buang NaN
    except (TypeError, ValueError):
        return None


class Engine:
    def __init__(self, cfg, db, notifier):
        self.cfg, self.db, self.notifier = cfg, db, notifier
        self.nodes = {n["id"]: n for n in cfg.get("nodes", [])}
        self.recs = cfg.get("recipients", [])
        self.snap, self.rec_status = {}, {}
        self.latest_ts = 0.0  # "jam data": dipakai bila demo_mode (replay data lama)
        self.last_eval = 0.0
        self.lock = threading.RLock()
        for nid in self.nodes:  # pulihkan keadaan dari DB saat server dinyalakan
            r = self.db.latest_reading(nid)
            if r:
                self.latest_ts = max(self.latest_ts, r["ts"])
                self.snap[nid] = self.compute_snapshot(nid)

    # ------------------------------------------------------------------ waktu
    def clock(self):
        return self.latest_ts if self.cfg.get("demo_mode") else time.time()

    # ---------------------------------------------------------------- ingest
    def handle_reading(self, p):
        nid = str(p.get("id") or p.get("node_id") or "")
        if nid not in self.nodes:
            raise ValueError(f"node tidak dikenal: '{nid}' (daftarkan di config.yaml)")
        now = time.time()
        ts, q = _f(p.get("ts")) or 0.0, int(p.get("q") or 0)
        if ts < 1.7e9 or ts > now + 600:  # waktu node tidak valid -> pakai waktu server
            ts, q = now, q | core.Q_NO_TIME
        pm_raw, rh, pm_c = _f(p.get("pm_raw")), _f(p.get("rh")), _f(p.get("pm_c"))
        cal = self.cfg.get("calibration", {})
        if cal.get("server_recalibrate") and pm_raw is not None and rh is not None:
            # "Server mengoreksi ulang bila perlu": koefisien baru tanpa flash ulang node
            pm_c = max(0.0, cal["alpha"] * pm_raw + cal["beta"] * rh + cal["gamma"])
        row = dict(node_id=nid, ts=ts, pm_raw=pm_raw, pm_c=pm_c, t=_f(p.get("t")), rh=rh,
                   p=_f(p.get("p")), vbat=_f(p.get("vbat")), p_up=_f(p.get("p_up")),
                   q=q, recv_ts=now)
        with self.lock:
            self.db.insert_reading(row)
            self.latest_ts = max(self.latest_ts, ts)
            self.snap[nid] = self.compute_snapshot(nid)
            self.maybe_evaluate()
        return row

    # -------------------------------------------------------- snapshot node
    def compute_snapshot(self, nid):
        node, rc = self.nodes[nid], self.cfg["risk"]
        r = self.db.latest_reading(nid, valid_only=True)
        if not r:
            return None
        win_h = max(rc["ispu_window_h"], rc["risk_window_h"])
        rows = self.db.readings_between(nid, r["ts"] - win_h * 3600, r["ts"])

        def wmean(hours):
            v = [x["pm_c"] for x in rows if x["ts"] > r["ts"] - hours * 3600
                 and x["pm_c"] is not None and not x["q"] & core.BAD_MASK]
            return sum(v) / len(v) if len(v) >= MIN_SAMPLES else None

        pm_win, pm_risk = wmean(rc["ispu_window_h"]), wmean(rc["risk_window_h"])
        ispu, ispu_risk = core.ispu_pm25(pm_win), core.ispu_pm25(pm_risk)
        dpm30 = self._smoothed_delta(nid, r["ts"])
        recent = [x["p_up"] for x in rows if x["ts"] > r["ts"] - 900 and x["p_up"] is not None]
        p_up = sum(recent) / len(recent) if recent else (r["p_up"] or 0.0)  # haluskan p_naik (15 mnt)
        d_h = self._update_duration(nid, r["ts"], ispu_risk)
        R, comp = core.risk_index(ispu_risk, dpm30, d_h, p_up, rc["weights"],
                                  rc["d_ref_pm30"], rc["d_ref_hours"])
        return {
            "node_id": nid, "name": node["name"], "role": node.get("role"),
            "lat": node["lat"], "lon": node["lon"], "ts": r["ts"],
            "pm_raw": r["pm_raw"], "pm_c": round(r["pm_c"], 1),
            "pm_win": None if pm_win is None else round(pm_win, 1),
            "pm_risk": None if pm_risk is None else round(pm_risk, 1),
            "ispu": None if ispu is None else round(ispu, 1),
            "cat": core.category_index(ispu),
            "cat_name": None if ispu is None else core.CATEGORIES[core.category_index(ispu)],
            "dpm30": round(dpm30, 1), "d_hours": round(d_h, 2),
            "p_up": round(p_up, 3), "R": round(R, 3), "R_parts": comp,
            "t": r["t"], "rh": r["rh"], "p": r["p"], "vbat": r["vbat"],
            "q": r["q"], "flags": core.flag_names(r["q"]),
        }

    def _smoothed_delta(self, nid, ts):
        """ΔPM30 yang dihaluskan: rata-rata (ts-10 mnt, ts] dikurangi rata-rata (ts-40 mnt, ts-30 mnt]
        — pusat kedua jendela berjarak 30 menit, tetapi tidak bergantung pada satu pembacaan berisik."""
        def mean(t0, t1):
            v = [x["pm_c"] for x in self.db.readings_between(nid, t0, t1)
                 if x["pm_c"] is not None and not x["q"] & core.BAD_MASK]
            return sum(v) / len(v) if v else None
        now_avg, ref_avg = mean(ts - 600, ts), mean(ts - 2400, ts - 1800)
        return now_avg - ref_avg if now_avg is not None and ref_avg is not None else 0.0

    def _update_duration(self, nid, ts, ispu):
        """D(t): lama berturut-turut ISPU > 100 (batas atas 'Sedang'), dalam jam."""
        st = self.db.get_node_state(nid)
        above = st["above_since"]
        if ts > st["last_ts"]:  # hanya maju bila ada pembacaan yang lebih baru
            if ispu is not None and ispu > 100:
                above = above if above is not None else ts
            else:
                above = None
            self.db.set_node_state(nid, above, ts)
        return (ts - above) / 3600.0 if above is not None else 0.0

    # ------------------------------------------------------------ evaluasi
    def maybe_evaluate(self, force=False):
        now = self.clock()
        if force or now - self.last_eval >= self.cfg["alert"]["eval_interval_s"]:
            self.last_eval = now
            self.evaluate(now)

    def _live(self, now):
        stale = self.cfg["idw"]["stale_min"] * 60
        return [s for s in self.snap.values() if s and now - s["ts"] <= stale]

    def _idw(self, live, lat, lon, key):
        ic = self.cfg["idw"]
        pts = [(s["lat"], s["lon"], s[key]) for s in live if s.get(key) is not None]
        return core.idw(pts, lat, lon, ic["power"], ic["max_radius_km"])

    def evaluate(self, now):
        ac = self.cfg["alert"]
        names, live = ac["level_names"], self._live(now)
        for rec in self.recs:
            v = {k: self._idw(live, rec["lat"], rec["lon"], k)
                 for k in ("R", "pm_win", "pm_risk", "pm_c", "dpm30", "p_up")}
            if v["R"] is None:  # tidak ada node hidup dalam radius
                self.rec_status[rec["id"]] = {"level": 0, "level_name": "tanpa data",
                                              "R": None, "updated": now}
                continue
            st = self.db.get_alert_state(rec["id"])
            lvl, up, down, changed = core.step_level(
                st["level"], st["up"], st["down"], v["R"], ac["theta"],
                rec.get("delta", 0.0), ac["m"], ac["n"], ac["h"])
            cats = [core.category_index(core.ispu_pm25(v[k])) for k in ("pm_win", "pm_risk")]
            cats = [c for c in cats if c is not None]
            if not cats:  # belum ada rata-rata jendela -> pakai nilai terkini
                cats = [core.category_index(core.ispu_pm25(v["pm_c"]))]
            cat = max(cats)  # sikap hati-hati: kategori yang lebih berat dipakai untuk rekomendasi
            sent_ts, kind = st["last_sent"], None
            if changed and lvl > st["level"]:
                kind = "naik"
            elif changed and lvl == 0:
                kind = "pulih"
            elif changed:
                kind = "turun"  # turun sebagian: dicatat, tidak dikirim
            elif lvl >= 2 and now - sent_ts >= ac["renotify_min"] * 60:
                kind = "ingat"
            if kind:
                mcat = cat
                if kind == "pulih":  # pesan "membaik": rujuk kondisi jendela pendek, bukan rata-rata 24 jam
                    mcat = core.category_index(core.ispu_pm25(
                        v["pm_risk"] if v["pm_risk"] is not None else v["pm_c"]))
                msg = self._message(rec, kind, lvl, v, mcat, now)
                ok, ch = (True, "-") if kind == "turun" else self.notifier.send(rec, msg)
                if kind != "turun" and ok:
                    sent_ts = now
                self.db.add_alert(
                    ts=now, rec_id=rec["id"], rec_name=rec["name"], level=lvl,
                    level_name=names[lvl], category=None if cat is None else core.CATEGORIES[cat],
                    pm=v["pm_risk"] if v["pm_risk"] is not None else v["pm_c"], r=round(v["R"], 3),
                    kind=kind, message=msg, sent=int(kind != "turun" and ok), channel=ch)
            self.db.set_alert_state(rec["id"], lvl, up, down, sent_ts)
            self.rec_status[rec["id"]] = {
                "level": lvl, "level_name": names[lvl], "R": round(v["R"], 3),
                "pm": None if v["pm_risk"] is None else round(v["pm_risk"], 1),
                "pm_24h": None if v["pm_win"] is None else round(v["pm_win"], 1),
                "pm_now": None if v["pm_c"] is None else round(v["pm_c"], 1),
                "dpm30": None if v["dpm30"] is None else round(v["dpm30"], 1),
                "cat": cat, "cat_name": None if cat is None else core.CATEGORIES[cat],
                "updated": now, "nodes_used": len(live)}

    def _message(self, rec, kind, lvl, v, cat, now):
        ac = self.cfg["alert"]
        head = {"naik": f"PERINGATAN {ac['level_names'][lvl].upper()}",
                "ingat": f"PENGINGAT {ac['level_names'][lvl].upper()}",
                "pulih": "KONDISI MEMBAIK", "turun": "TURUN"}[kind]
        rw = self.cfg["risk"]["risk_window_h"]
        pm = v["pm_risk"] if v["pm_risk"] is not None else v["pm_c"]
        dpm = v["dpm30"] or 0.0
        trend = "naik" if dpm > 2 else "turun" if dpm < -2 else "stabil"
        when = datetime.fromtimestamp(now, WIB).strftime("%d-%m-%Y %H:%M WIB")
        cat_name = core.CATEGORIES[cat] if cat is not None else "belum tersedia"
        rekom = self.cfg["recommendations"][cat] if cat is not None else "-"
        return (
            f"SIAGA UDARA - {head}\n"
            f"Lokasi: {rec['name']}\n"
            f"Kategori ISPU: {cat_name}\n"
            f"PM2.5 taksiran (rata-rata {rw} jam): {pm:.1f} ug/m3 | tren 30 menit: {trend} ({dpm:+.1f})\n"
            f"Indeks risiko ISPA lokal R: {v['R']:.2f}\n"
            f"Waktu: {when}\n"
            f"Rekomendasi: {rekom}\n"
            "Catatan: data sensor murah bersifat indikatif dan bukan pengganti informasi resmi; "
            "keputusan akhir ada pada otoritas kesehatan/pendidikan setempat."
        )

    # ------------------------------------------------------- keluaran API
    def state(self):
        now = self.clock()
        stale = self.cfg["idw"]["stale_min"] * 60
        nodes = []
        for nid, n in self.nodes.items():
            item = dict(self.snap.get(nid) or {"node_id": nid, "name": n["name"],
                                               "role": n.get("role"), "lat": n["lat"], "lon": n["lon"]})
            last = self.db.latest_reading(nid)
            item["last_seen"] = last["ts"] if last else None
            item["online"] = bool(last and now - last["ts"] <= stale)
            nodes.append(item)
        recs = [{"id": r["id"], "name": r["name"], "type": r.get("type"), "lat": r["lat"],
                 "lon": r["lon"], "delta": r.get("delta", 0.0), **self.rec_status.get(r["id"], {})}
                for r in self.recs]
        ac = self.cfg["alert"]
        return {"clock": now, "demo": bool(self.cfg.get("demo_mode")),
                "level_names": ac["level_names"], "thetas": ac["theta"],
                "ispu_window_h": self.cfg["risk"]["ispu_window_h"],
                "nodes": nodes, "recipients": recs}

    def history(self, nid, hours=48):
        r = self.db.latest_reading(nid)
        return self.db.history(nid, r["ts"] - hours * 3600) if r else []

    def grid(self, field="pm_win", n=24):
        """Peta IDW (baseline). field: pm_win (rata-rata ISPU), pm_c (terkini), R (indeks risiko)."""
        live = [s for s in self._live(self.clock()) if s.get(field) is not None]
        if not live:
            return {"field": field, "cells": []}
        lats, lons = [s["lat"] for s in live], [s["lon"] for s in live]
        padlat = max(0.01, 0.3 * (max(lats) - min(lats)))
        padlon = max(0.01, 0.3 * (max(lons) - min(lons)))
        la0, la1, lo0, lo1 = min(lats) - padlat, max(lats) + padlat, min(lons) - padlon, max(lons) + padlon
        dlat, dlon = (la1 - la0) / n, (lo1 - lo0) / n
        thetas, cells = self.cfg["alert"]["theta"], []
        for i in range(n):
            for j in range(n):
                lat, lon = la0 + (i + 0.5) * dlat, lo0 + (j + 0.5) * dlon
                val = self._idw(live, lat, lon, field)
                if val is None:
                    continue
                cat = (sum(1 for t in thetas if val >= t) if field == "R"
                       else core.category_index(core.ispu_pm25(val)))
                cells.append({"lat": lat, "lon": lon, "v": round(val, 3 if field == "R" else 1), "cat": cat})
        return {"field": field, "scale": "risk" if field == "R" else "ispu",
                "dlat": dlat, "dlon": dlon, "cells": cells}
