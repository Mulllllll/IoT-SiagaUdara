"""Penyimpanan SQLite (cukup untuk prototipe; ganti TimescaleDB/InfluxDB bila skala membesar)."""
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings(
  node_id TEXT NOT NULL, ts REAL NOT NULL,
  pm_raw REAL, pm_c REAL, t REAL, rh REAL, p REAL, vbat REAL, p_up REAL,
  q INTEGER DEFAULT 0, recv_ts REAL,
  PRIMARY KEY(node_id, ts));
CREATE TABLE IF NOT EXISTS node_state(
  node_id TEXT PRIMARY KEY, above_since REAL, last_ts REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS alert_state(
  rec_id TEXT PRIMARY KEY, level INTEGER DEFAULT 0, up INTEGER DEFAULT 0,
  down INTEGER DEFAULT 0, last_sent REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, rec_id TEXT, rec_name TEXT,
  level INTEGER, level_name TEXT, category TEXT, pm REAL, r REAL,
  kind TEXT, message TEXT, sent INTEGER, channel TEXT);
"""

_COLS = ("node_id", "ts", "pm_raw", "pm_c", "t", "rh", "p", "vbat", "p_up", "q", "recv_ts")


class DB:
    def __init__(self, path):
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.con.executescript(SCHEMA)
            self.con.commit()

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def _run(self, sql, args=()):
        with self.lock:
            self.con.execute(sql, args)
            self.con.commit()

    # --- pembacaan ---
    def insert_reading(self, r):
        self._run(
            f"INSERT OR REPLACE INTO readings({','.join(_COLS)}) VALUES({','.join('?' * len(_COLS))})",
            [r.get(c) for c in _COLS],
        )

    def latest_reading(self, node_id, valid_only=False):
        cond = " AND pm_c IS NOT NULL" if valid_only else ""
        rows = self._all(
            f"SELECT * FROM readings WHERE node_id=?{cond} ORDER BY ts DESC LIMIT 1", (node_id,)
        )
        return rows[0] if rows else None

    def readings_between(self, node_id, t0, t1):
        return self._all(
            "SELECT ts, pm_c, p_up, q FROM readings WHERE node_id=? AND ts>? AND ts<=? ORDER BY ts",
            (node_id, t0, t1),
        )

    def nearest(self, node_id, ts, tol):
        rows = self._all(
            "SELECT * FROM readings WHERE node_id=? AND pm_c IS NOT NULL AND ts BETWEEN ? AND ? "
            "ORDER BY ABS(ts-?) LIMIT 1",
            (node_id, ts - tol, ts + tol, ts),
        )
        return rows[0] if rows else None

    def history(self, node_id, since):
        return self._all(
            "SELECT ts, pm_raw, pm_c, rh, p_up FROM readings WHERE node_id=? AND ts>=? ORDER BY ts",
            (node_id, since),
        )

    # --- status node (durasi paparan D) ---
    def get_node_state(self, node_id):
        rows = self._all("SELECT * FROM node_state WHERE node_id=?", (node_id,))
        return rows[0] if rows else {"node_id": node_id, "above_since": None, "last_ts": 0}

    def set_node_state(self, node_id, above_since, last_ts):
        self._run(
            "INSERT OR REPLACE INTO node_state(node_id, above_since, last_ts) VALUES(?,?,?)",
            (node_id, above_since, last_ts),
        )

    # --- status & riwayat peringatan ---
    def get_alert_state(self, rec_id):
        rows = self._all("SELECT * FROM alert_state WHERE rec_id=?", (rec_id,))
        return rows[0] if rows else {"rec_id": rec_id, "level": 0, "up": 0, "down": 0, "last_sent": 0}

    def set_alert_state(self, rec_id, level, up, down, last_sent):
        self._run(
            "INSERT OR REPLACE INTO alert_state(rec_id, level, up, down, last_sent) VALUES(?,?,?,?,?)",
            (rec_id, level, up, down, last_sent),
        )

    def add_alert(self, **a):
        cols = ("ts", "rec_id", "rec_name", "level", "level_name", "category", "pm", "r",
                "kind", "message", "sent", "channel")
        self._run(
            f"INSERT INTO alerts({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
            [a.get(c) for c in cols],
        )

    def recent_alerts(self, limit=30):
        return self._all("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
